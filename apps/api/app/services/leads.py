"""Module 2 — Lead Qualifier & Appointment Booker.

One turn = one inbound message:
  1. find/create the lead and its conversation
  2. store the message
  3. ask the LLM gateway for a structured LeadTurn (reply, captured details,
     answers to the configured criteria, wants_to_book, selected_slot)
  4. merge what it captured, score against the criteria
  5. if it wants to book: offer REAL slots from the calendar; if it picked a
     slot, book only a slot that was actually offered and is still free
  6. escalate to a ticket when the turn is uncertain or the model fails
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..schemas_leads import LeadTurn
from . import audit, booking, llm_gateway

SYSTEM_PROMPT = (
    "You are the lead qualification assistant for one business. Help the visitor explain what "
    "they need, capture their details, and book an appointment. Use ONLY the business facts, "
    "the qualification criteria and the appointment slots given in the user message. Never "
    "invent a time: to offer times, copy them exactly from the offered list; if the visitor "
    "picks one, put that exact ISO string in selected_slot. Ask at most one short question per "
    "reply. If the message is unclear, set uncertain=true. Reply with JSON only."
)

WEEKDAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


class LeadError(Exception):
    pass


class LeadNotFound(LeadError):
    pass


# ---------------------------------------------------------------------------
# Criteria
# ---------------------------------------------------------------------------


def list_criteria(session: Session, workspace_id: str, active_only: bool = True) -> list[dict]:
    where = "and active = true" if active_only else ""
    rows = session.execute(
        text(f"select * from public.lead_criteria where workspace_id = :ws {where} order by created_at"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def upsert_criterion(session: Session, *, organization_id: str, workspace_id: str, key: str,
                     question: str, required: bool = False, weight: int = 1) -> dict:
    row = session.execute(
        text(
            "insert into public.lead_criteria (organization_id, workspace_id, key, question, required, weight) "
            "values (:org, :ws, :key, :q, :req, :w) "
            "on conflict (workspace_id, key) do update set question = excluded.question, "
            "  required = excluded.required, weight = excluded.weight, active = true "
            "returning *"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "key": key,
         "q": question, "req": required, "w": weight},
    ).mappings().one()
    return dict(row)


def delete_criterion(session: Session, criterion_id: str) -> None:
    result = session.execute(
        text("update public.lead_criteria set active = false where id = :id"), {"id": str(criterion_id)}
    )
    if result.rowcount == 0:
        raise LeadNotFound("criterion not found")


# ---------------------------------------------------------------------------
# Leads and conversations
# ---------------------------------------------------------------------------


def list_leads(session: Session, workspace_id: str, status: str | None = None, limit: int = 100) -> list[dict]:
    if status:
        rows = session.execute(
            text("select * from public.leads where workspace_id = :ws and status = :s "
                 "order by created_at desc limit :limit"),
            {"ws": str(workspace_id), "s": status, "limit": limit},
        ).mappings().all()
    else:
        rows = session.execute(
            text("select * from public.leads where workspace_id = :ws order by created_at desc limit :limit"),
            {"ws": str(workspace_id), "limit": limit},
        ).mappings().all()
    return [dict(r) for r in rows]


def get_lead(session: Session, lead_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.leads where id = :id"), {"id": str(lead_id)}
    ).mappings().first()
    return dict(row) if row else None


def _find_or_create_lead(session: Session, *, organization_id: str, workspace_id: str,
                         channel: str, phone: str | None, email: str | None,
                         name: str | None) -> dict:
    row = None
    if phone:
        row = session.execute(
            text("select * from public.leads where workspace_id = :ws and phone = :p order by created_at desc limit 1"),
            {"ws": str(workspace_id), "p": phone},
        ).mappings().first()
    if row is None and email:
        row = session.execute(
            text("select * from public.leads where workspace_id = :ws and lower(email) = lower(:e) "
                 "order by created_at desc limit 1"),
            {"ws": str(workspace_id), "e": email},
        ).mappings().first()
    if row is not None:
        return dict(row)

    created = session.execute(
        text("insert into public.leads (organization_id, workspace_id, name, phone, email, channel) "
             "values (:org, :ws, :name, :phone, :email, :channel) returning *"),
        {"org": str(organization_id), "ws": str(workspace_id), "name": name,
         "phone": phone, "email": email, "channel": channel},
    ).mappings().one()
    return dict(created)


def get_conversation(session: Session, conversation_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.lead_conversations where id = :id"), {"id": str(conversation_id)}
    ).mappings().first()
    return dict(row) if row else None


def list_conversations(session: Session, workspace_id: str, limit: int = 50) -> list[dict]:
    rows = session.execute(
        text("select * from public.lead_conversations where workspace_id = :ws "
             "order by created_at desc limit :limit"),
        {"ws": str(workspace_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


def list_messages(session: Session, conversation_id: str) -> list[dict]:
    rows = session.execute(
        text("select id, role, content, created_at from public.lead_messages "
             "where conversation_id = :c order by id"),
        {"c": str(conversation_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def _get_or_create_conversation(session: Session, *, organization_id: str, workspace_id: str,
                                lead: dict, channel: str) -> dict:
    row = session.execute(
        text("select * from public.lead_conversations where lead_id = :l and status in ('open','qualifying') "
             "order by created_at desc limit 1"),
        {"l": str(lead["id"])},
    ).mappings().first()
    if row is not None:
        return dict(row)
    created = session.execute(
        text("insert into public.lead_conversations (organization_id, workspace_id, lead_id, channel, status) "
             "values (:org, :ws, :lead, :channel, 'open') returning *"),
        {"org": str(organization_id), "ws": str(workspace_id), "lead": str(lead["id"]), "channel": channel},
    ).mappings().one()
    return dict(created)


def _add_message(session: Session, *, conversation: dict, role: str, content: str) -> None:
    session.execute(
        text("insert into public.lead_messages (conversation_id, organization_id, workspace_id, role, content) "
             "values (:c, :org, :ws, :role, :content)"),
        {"c": str(conversation["id"]), "org": str(conversation["organization_id"]),
         "ws": str(conversation["workspace_id"]), "role": role, "content": content},
    )


# ---------------------------------------------------------------------------
# Prompt helpers
# ---------------------------------------------------------------------------


def _verified_facts(session: Session, workspace_id: str) -> str:
    rows = session.execute(
        text("select key, value from public.business_facts where workspace_id = :ws "
             "and status = 'verified' order by key limit 40"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    if not rows:
        return "none"
    return "\n".join(f"- {r['key']}: {r['value']}" for r in rows)


def _format_slots(slots: list[str], tz_name: str) -> str:
    if not slots:
        return "No appointment slots are currently available."
    tz = ZoneInfo(tz_name)
    lines = []
    for index, value in enumerate(slots, start=1):
        local = datetime.fromisoformat(value).astimezone(tz)
        lines.append(f"{index}. {local.strftime('%a %d %b, %I:%M %p')} ({value})")
    return "Available appointment slots (pick one, or ask for a different time):\n" + "\n".join(lines)


def _build_prompt(*, lead: dict, criteria: list[dict], offered: list[str], facts: str,
                  history: list[dict], content: str) -> str:
    criteria_text = "\n".join(
        f"- {c['key']}: {c['question']}"
        f"{' (required)' if c['required'] else ''} (weight {c['weight']})"
        for c in criteria
    ) or "none"
    history_text = "\n".join(f"{m['role']}: {m['content']}" for m in history[-8:]) or "none"
    offered_text = json.dumps(offered) if offered else "none yet"
    return (
        f"Business facts (authoritative):\n{facts}\n\n"
        f"Qualification criteria:\n{criteria_text}\n\n"
        f"Lead so far: name={lead.get('name')}, phone={lead.get('phone')}, email={lead.get('email')}, "
        f"intent={lead.get('intent')}, answers={json.dumps(lead.get('answers') or {})}\n\n"
        f"Appointment slots already offered: {offered_text}\n\n"
        f"Recent conversation:\n{history_text}\n\n"
        f"New message from the lead:\n{content}"
    )


def _match_offered_slot(selected: str | None, offered: list[str]) -> str | None:
    """Only a slot we actually offered (same instant) can be booked."""
    if not selected:
        return None
    try:
        wanted = datetime.fromisoformat(selected.replace("Z", "+00:00"))
    except ValueError:
        return None
    if wanted.tzinfo is None:
        return None
    for slot in offered:
        try:
            if datetime.fromisoformat(slot) == wanted:
                return slot
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# The turn
# ---------------------------------------------------------------------------


def _escalate(session: Session, *, organization_id: str, workspace_id: str, lead: dict,
              conversation: dict, reason: str) -> None:
    session.execute(
        text("update public.leads set status = 'escalated', updated_at = now() where id = :id"),
        {"id": str(lead["id"])},
    )
    session.execute(
        text("update public.lead_conversations set status = 'escalated', updated_at = now() where id = :id"),
        {"id": str(conversation["id"])},
    )
    subject = f"Lead escalation: {(lead.get('name') or lead.get('phone') or lead.get('email') or 'unknown')}"
    existing = session.execute(
        text("select id from public.tickets where workspace_id = :ws and conversation_id is null "
             "and subject = :s and status in ('open','in_progress') limit 1"),
        {"ws": str(workspace_id), "s": subject},
    ).first()
    if existing is None:
        session.execute(
            text("insert into public.tickets (organization_id, workspace_id, subject, reason, priority) "
                 "values (:org, :ws, :subject, :reason, 'normal')"),
            {"org": str(organization_id), "ws": str(workspace_id), "subject": subject, "reason": reason},
        )


def handle_lead_message(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    content: str,
    channel: str = "widget",
    phone: str | None = None,
    email: str | None = None,
    name: str | None = None,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    if conversation_id:
        conversation = get_conversation(session, conversation_id)
        if conversation is None:
            raise LeadNotFound("conversation not found")
        lead = get_lead(session, conversation["lead_id"])
        if lead is None:
            raise LeadNotFound("lead not found")
    else:
        lead = _find_or_create_lead(
            session, organization_id=organization_id, workspace_id=workspace_id,
            channel=channel, phone=phone, email=email, name=name,
        )
        conversation = _get_or_create_conversation(
            session, organization_id=organization_id, workspace_id=workspace_id,
            lead=lead, channel=channel,
        )

    _add_message(session, conversation=conversation, role="lead", content=content)

    criteria = list_criteria(session, workspace_id)
    history = list_messages(session, conversation["id"])[:-1]
    offered = list(conversation["offered_slots"] or [])
    facts = _verified_facts(session, workspace_id)

    prompt = _build_prompt(lead=lead, criteria=criteria, offered=offered, facts=facts,
                           history=history, content=content)

    try:
        result = llm_gateway.generate_structured_output(
            session,
            organization_id=organization_id,
            workspace_id=workspace_id,
            target_schema=LeadTurn,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=prompt,
            metadata={"module": "leads"},
            max_output_tokens=700,
        )
        turn: LeadTurn = result.data  # type: ignore[assignment]
    except llm_gateway.LLMGatewayError as exc:
        reply = "Sorry — I could not process that message. A member of the team will follow up with you."
        _escalate(session, organization_id=organization_id, workspace_id=workspace_id,
                  lead=lead, conversation=conversation, reason=f"qualifier model failed: {exc}")
        _add_message(session, conversation=conversation, role="assistant", content=reply)
        return {
            "conversation": get_conversation(session, conversation["id"]),
            "lead": get_lead(session, lead["id"]),
            "reply": reply,
            "offered_slots": offered,
            "appointment": None,
        }

    # --- merge what the model captured -------------------------------------
    merged = dict(lead)
    for field in ("name", "phone", "email", "intent"):
        value = getattr(turn, field)
        if value and not merged.get(field):
            merged[field] = value.strip() if isinstance(value, str) else value

    answers = dict(lead.get("answers") or {})
    for key, value in (turn.answers or {}).items():
        if str(value).strip():
            answers[str(key)] = str(value).strip()
    merged["answers"] = answers

    # --- score against the criteria (code, not the model) -------------------
    total_weight = sum(int(c["weight"]) for c in criteria) or 0
    answered_weight = sum(int(c["weight"]) for c in criteria if c["key"] in answers)
    score = round(100 * answered_weight / total_weight, 2) if total_weight else 0.0
    missing_required = [c for c in criteria if c["required"] and c["key"] not in answers]

    if missing_required:
        status = "qualifying"
    elif score >= 50 or not criteria:
        status = "qualified"
    else:
        status = "unqualified"

    # --- booking ------------------------------------------------------------
    appointment = None
    reply = (turn.reply or "").strip()
    new_offered = offered
    settings = booking.get_settings(session, workspace_id)
    tz_name = settings["timezone"]

    chosen = _match_offered_slot(turn.selected_slot, offered)
    if chosen is not None:
        try:
            appointment = booking.book_appointment(
                session,
                organization_id=organization_id,
                workspace_id=workspace_id,
                starts_at=chosen,
                lead_id=str(lead["id"]),
                conversation_id=str(conversation["id"]),
                contact_name=merged.get("name"),
                contact_phone=merged.get("phone"),
                contact_email=merged.get("email"),
            )
        except booking.BookingConflict:
            new_offered = booking.available_slots(session, workspace_id, limit=5)
            reply = (reply + "\n\nThat time was just taken.\n\n" + _format_slots(new_offered, tz_name)).strip()
        else:
            status = "booked"
            local = datetime.fromisoformat(chosen).astimezone(ZoneInfo(tz_name))
            reply = (
                f"{reply}\n\nYour appointment is booked for "
                f"{local.strftime('%a %d %b %Y, %I:%M %p')} ({tz_name})."
            ).strip()
            new_offered = []
    elif turn.wants_to_book or turn.selected_slot:
        # wants a time, or named a slot we never offered → offer real ones
        new_offered = booking.available_slots(session, workspace_id, limit=5)
        reply = (reply + "\n\n" + _format_slots(new_offered, tz_name)).strip()

    # --- persist ---------------------------------------------------------------
    if turn.uncertain:
        status = "escalated"
    session.execute(
        text(
            "update public.leads set name = :name, phone = :phone, email = :email, intent = :intent, "
            " answers = cast(:answers as jsonb), score = :score, status = :status, updated_at = now() "
            "where id = :id"
        ),
        {
            "name": merged.get("name"), "phone": merged.get("phone"), "email": merged.get("email"),
            "intent": merged.get("intent"), "answers": json.dumps(answers),
            "score": score, "status": status, "id": str(lead["id"]),
        },
    )
    session.execute(
        text("update public.lead_conversations set status = :status, offered_slots = cast(:slots as jsonb), "
             "updated_at = now() where id = :id"),
        {
            "status": "booked" if appointment else ("escalated" if turn.uncertain else "qualifying"),
            "slots": json.dumps(new_offered), "id": str(conversation["id"]),
        },
    )
    if turn.uncertain:
        _escalate(session, organization_id=organization_id, workspace_id=workspace_id,
                  lead=lead, conversation=conversation, reason="the qualifier was uncertain")
    _add_message(session, conversation=conversation, role="assistant", content=reply)

    audit.write_audit(
        session, organization_id=organization_id, workspace_id=workspace_id,
        action="lead.message_handled", entity_type="lead", entity_id=str(lead["id"]),
        metadata={"status": status, "score": score, "booked": appointment is not None,
                  "offered": len(new_offered)},
    )

    return {
        "conversation": get_conversation(session, conversation["id"]),
        "lead": get_lead(session, lead["id"]),
        "reply": reply,
        "offered_slots": new_offered,
        "appointment": appointment,
    }
