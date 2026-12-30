"""Module 5 — AI Voice Receptionist.

The voice pipeline itself (VAD → STT → LLM → TTS, SIP) runs in the LiveKit
worker in `apps/voice/`. This module is the brain it calls on every turn, and
it reuses the SAME authorised functions as the chat modules:

  * FAQ answers come from `support.answer_question` (Module 3 knowledge base,
    citations, escalation rules);
  * appointment booking comes from `leads.handle_lead_message` + the calendar
    (Module 2) — the voice channel is just another channel.

It also stores the transcript, the call outcome and the latency numbers the
prompt asks for (time to first audio, per-turn latency → p50 / p95).
"""
from __future__ import annotations

import json
import math
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from . import audit, leads as leads_service, support as support_service

BOOKING_RE = re.compile(
    r"\b(book|appointment|schedule|slot|reserve|consultation|meeting)\b", re.I
)
HUMAN_RE = re.compile(
    r"\b(human|real person|receptionist|manager|transfer me|speak to someone|talk to someone)\b", re.I
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "greeting": "Hello, thank you for calling. How can I help you today?",
    "voice": "anushka",
    "language": "en-IN",
    "recording_disclosure": "This call may be recorded for quality and training.",
    "require_consent": True,
    "transfer_number": None,
    "max_call_seconds": 600,
}


class VoiceError(Exception):
    pass


class VoiceNotFound(VoiceError):
    pass


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def get_settings(session: Session, workspace_id: str) -> dict[str, Any]:
    row = session.execute(
        text("select * from public.voice_settings where workspace_id = :ws"), {"ws": str(workspace_id)}
    ).mappings().first()
    if row:
        return dict(row)
    return {"workspace_id": str(workspace_id), **DEFAULT_SETTINGS}


def upsert_settings(session: Session, *, organization_id: str, workspace_id: str, **changes: Any) -> dict:
    current = get_settings(session, workspace_id)
    merged = {**DEFAULT_SETTINGS, **{k: v for k, v in current.items() if k in DEFAULT_SETTINGS}}
    for key, value in changes.items():
        if key in DEFAULT_SETTINGS and value is not None:
            merged[key] = value
    row = session.execute(
        text(
            "insert into public.voice_settings "
            "(workspace_id, organization_id, enabled, greeting, voice, language, recording_disclosure, "
            " require_consent, transfer_number, max_call_seconds, updated_at) "
            "values (:ws, :org, :enabled, :greeting, :voice, :language, :disclosure, :consent, :transfer, :maxsec, now()) "
            "on conflict (workspace_id) do update set enabled = excluded.enabled, greeting = excluded.greeting, "
            "  voice = excluded.voice, language = excluded.language, "
            "  recording_disclosure = excluded.recording_disclosure, require_consent = excluded.require_consent, "
            "  transfer_number = excluded.transfer_number, max_call_seconds = excluded.max_call_seconds, "
            "  updated_at = now() returning *"
        ),
        {
            "ws": str(workspace_id), "org": str(organization_id), "enabled": bool(merged["enabled"]),
            "greeting": merged["greeting"], "voice": merged["voice"], "language": merged["language"],
            "disclosure": merged["recording_disclosure"], "consent": bool(merged["require_consent"]),
            "transfer": merged["transfer_number"], "maxsec": int(merged["max_call_seconds"]),
        },
    ).mappings().one()
    return dict(row)


# ---------------------------------------------------------------------------
# Calls and transcripts
# ---------------------------------------------------------------------------


def _add_segment(session: Session, call: dict, role: str, content: str, at_ms: int | None = None) -> None:
    session.execute(
        text("insert into public.call_transcripts (call_id, organization_id, workspace_id, role, content, at_ms) "
             "values (:call, :org, :ws, :role, :content, :at)"),
        {"call": str(call["id"]), "org": str(call["organization_id"]), "ws": str(call["workspace_id"]),
         "role": role, "content": content, "at": at_ms},
    )


def start_call(session: Session, *, organization_id: str, workspace_id: str,
               from_number: str | None = None, to_number: str | None = None,
               provider_call_id: str | None = None, provider: str = "livekit") -> dict:
    settings = get_settings(session, workspace_id)
    if not settings["enabled"]:
        raise VoiceError("the voice receptionist is not enabled for this workspace")

    consent = "pending" if settings["require_consent"] else "not_required"
    greeting = settings["greeting"].strip()
    if settings["require_consent"] and settings["recording_disclosure"]:
        greeting = f"{greeting} {settings['recording_disclosure']}".strip()

    call = session.execute(
        text(
            "insert into public.call_logs "
            "(organization_id, workspace_id, provider, provider_call_id, from_number, to_number, consent) "
            "values (:org, :ws, :provider, :pcid, :from, :to, :consent) returning *"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "provider": provider,
         "pcid": provider_call_id, "from": from_number, "to": to_number, "consent": consent},
    ).mappings().one()
    call = dict(call)
    _add_segment(session, call, "assistant", greeting, 0)
    audit.write_audit(
        session, organization_id=organization_id, workspace_id=workspace_id,
        action="voice.call_started", entity_type="call", entity_id=str(call["id"]),
        metadata={"from": from_number, "consent": consent},
    )
    return {"call": call, "greeting": greeting, "voice": settings["voice"],
            "language": settings["language"], "consent": consent}


def get_call(session: Session, call_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.call_logs where id = :id"), {"id": str(call_id)}
    ).mappings().first()
    return dict(row) if row else None


def list_calls(session: Session, workspace_id: str, limit: int = 100) -> list[dict]:
    rows = session.execute(
        text("select * from public.call_logs where workspace_id = :ws order by started_at desc limit :limit"),
        {"ws": str(workspace_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


def list_transcript(session: Session, call_id: str) -> list[dict]:
    rows = session.execute(
        text("select id, role, content, at_ms, created_at from public.call_transcripts "
             "where call_id = :c order by id"),
        {"c": str(call_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# The turn: route to the shared FAQ / booking functions
# ---------------------------------------------------------------------------


def _route_turn(session: Session, call: dict, state: dict, caller_text: str) -> tuple[str, str, dict]:
    """Returns (reply, outcome, meta). Reuses Module 3 and Module 2 functions."""
    organization_id = str(call["organization_id"])
    workspace_id = str(call["workspace_id"])

    if HUMAN_RE.search(caller_text):
        return ("Of course — I am transferring you to a member of our team now.", "handoff",
                {"handoff": True})

    if state.get("lead_conversation_id") or BOOKING_RE.search(caller_text):
        result = leads_service.handle_lead_message(
            session,
            organization_id=organization_id,
            workspace_id=workspace_id,
            content=caller_text,
            channel="voice",
            phone=call.get("from_number"),
            conversation_id=state.get("lead_conversation_id"),
        )
        conversation = result["conversation"]
        state["lead_conversation_id"] = str(conversation["id"])
        appointment = result["appointment"]
        outcome = "booked" if appointment else "answered"
        if result["lead"]["status"] == "escalated":
            outcome = "handoff"
        return result["reply"], outcome, {
            "state": state,
            "lead_conversation_id": str(conversation["id"]),
            "appointment_id": appointment["id"] if appointment else None,
            "handoff": outcome == "handoff",
        }

    result = support_service.answer_question(
        session, organization_id=organization_id, workspace_id=workspace_id, question=caller_text
    )
    if result["escalate"]:
        return result["answer"], "handoff", {"handoff": True}
    return result["answer"], "answered", {}


def voice_turn(session: Session, *, call_id: str, caller_text: str,
               ttfa_ms: int | None = None, turn_ms: int | None = None,
               consent: str | None = None) -> dict:
    """One caller utterance in, one assistant reply out."""
    call = get_call(session, call_id)
    if call is None:
        raise VoiceNotFound("call not found")
    if call["ended_at"] is not None:
        raise VoiceError(f"call already ended with outcome {call['outcome']!r}")

    if consent in ("granted", "declined") and call["consent"] == "pending":
        if consent == "declined":
            _add_segment(session, call, "system", "Caller declined recording consent; call ended.")
            session.execute(
                text("update public.call_logs set consent = 'declined', outcome = 'consent_declined', "
                     "ended_at = now(), updated_at = now() where id = :id"),
                {"id": str(call_id)},
            )
            return {"reply": "I understand. Thank you for calling.", "ended": True,
                    "outcome": "consent_declined", "handoff": False, "appointment": None}
        session.execute(
            text("update public.call_logs set consent = 'granted', updated_at = now() where id = :id"),
            {"id": str(call_id)},
        )

    _add_segment(session, call, "caller", caller_text)
    state = dict(call["state"] or {})
    reply, outcome, meta = _route_turn(session, call, state, caller_text)
    _add_segment(session, call, "assistant", reply)

    metrics = dict(call["metrics"] or {})
    ttfa_list = list(metrics.get("ttfa_ms", []))
    turn_list = list(metrics.get("turn_ms", []))
    if ttfa_ms is not None:
        ttfa_list.append(int(ttfa_ms))
    if turn_ms is not None:
        turn_list.append(int(turn_ms))
    metrics["ttfa_ms"] = ttfa_list[-200:]
    metrics["turn_ms"] = turn_list[-200:]
    metrics["turns"] = int(metrics.get("turns", 0)) + 1

    session.execute(
        text(
            "update public.call_logs set state = cast(:state as jsonb), metrics = cast(:metrics as jsonb), "
            " outcome = :outcome, handoff = :handoff, "
            " appointment_id = coalesce(:appt, appointment_id), "
            " lead_conversation_id = coalesce(:leadconv, lead_conversation_id), updated_at = now() "
            "where id = :id"
        ),
        {
            "state": json.dumps(state), "metrics": json.dumps(metrics),
            "outcome": outcome, "handoff": bool(meta.get("handoff", False)),
            "appt": meta.get("appointment_id"), "leadconv": meta.get("lead_conversation_id"),
            "id": str(call_id),
        },
    )
    return {"reply": reply, "ended": False, "outcome": outcome,
            "handoff": bool(meta.get("handoff", False)),
            "appointment_id": meta.get("appointment_id")}


def end_call(session: Session, *, call_id: str, outcome: str | None = None,
             duration_seconds: int | None = None, error: str | None = None) -> dict:
    call = get_call(session, call_id)
    if call is None:
        raise VoiceNotFound("call not found")

    if outcome is not None and outcome not in (
        "answered", "booked", "handoff", "missed", "failed", "consent_declined"
    ):
        raise VoiceError(f"unknown outcome {outcome!r}")
    final_outcome = outcome or (call["outcome"] if call["outcome"] != "in_progress" else "answered")

    row = session.execute(
        text(
            "update public.call_logs set outcome = :outcome, "
            " duration_seconds = coalesce(:dur, extract(epoch from (now() - started_at))::int), "
            " ended_at = now(), error = coalesce(:err, error), updated_at = now() "
            "where id = :id returning *"
        ),
        {"outcome": final_outcome, "dur": duration_seconds, "err": error, "id": str(call_id)},
    ).mappings().one()
    return dict(row)


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def _percentile(values: list[int], pct: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(pct / 100 * len(ordered)) - 1))
    return int(ordered[index])


def voice_metrics(session: Session, workspace_id: str, days: int = 30) -> dict:
    rows = session.execute(
        text("select outcome, handoff, metrics, started_at from public.call_logs "
             "where workspace_id = :ws and started_at >= now() - (:days || ' days')::interval"),
        {"ws": str(workspace_id), "days": int(days)},
    ).mappings().all()

    ttfa: list[int] = []
    turns: list[int] = []
    for row in rows:
        metrics = row["metrics"] or {}
        ttfa.extend(int(v) for v in metrics.get("ttfa_ms", []) if v is not None)
        turns.extend(int(v) for v in metrics.get("turn_ms", []) if v is not None)

    outcomes = [r["outcome"] for r in rows]
    calls = len(rows)
    answered = sum(1 for o in outcomes if o in ("answered", "booked", "handoff"))
    return {
        "days": days,
        "calls": calls,
        "answered": answered,
        "booked": outcomes.count("booked"),
        "handoff": outcomes.count("handoff"),
        "failed": outcomes.count("failed"),
        "missed": outcomes.count("missed"),
        "consent_declined": outcomes.count("consent_declined"),
        "booking_completion_rate": round(outcomes.count("booked") / answered, 4) if answered else 0.0,
        "ttfa_p50_ms": _percentile(ttfa, 50),
        "ttfa_p95_ms": _percentile(ttfa, 95),
        "turn_p50_ms": _percentile(turns, 50),
        "turn_p95_ms": _percentile(turns, 95),
        "turns_measured": len(ttfa),
    }
