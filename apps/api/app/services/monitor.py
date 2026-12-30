"""Module 4 — Review & Competitor Monitor.

Fetches a permitted public page (robots.txt respected, never a bypass), stores a
snapshot, compares it with the previous snapshot, asks the LLM gateway whether
the change matters, and raises an alert only when it does.

Review replies are drafted by the model, then go through the shared approval
queue: a reply is published only after a human approves it.
"""
from __future__ import annotations

import difflib
import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..schemas_monitor import ChangeAssessment, ReviewReplyDraft
from . import approvals as approvals_service
from . import audit, llm_gateway

DEFAULT_USER_AGENT = "NodeDeskMonitor/1.0"

CHANGE_SYSTEM_PROMPT = (
    "You compare two snapshots of a public web page for a business owner. Say whether the "
    "change is meaningful (a new review, a changed price, a new offer, a policy change) or "
    "noise (ads, timestamps, counters, session tokens). Summarise what changed in one or two "
    "sentences, list the concrete changes, and set importance to low, medium or high. "
    "Reply with JSON only."
)

REPLY_SYSTEM_PROMPT = (
    "You draft a short, polite, public reply to a customer review for one business. Be "
    "factual: never promise a refund, discount or outcome you cannot guarantee, and never "
    "invent policy. If the review is abusive, legal, or asks for something only a human can "
    "decide, set escalate=true and keep the reply to an acknowledgement. Reply with JSON only."
)


class MonitorError(Exception):
    pass


class MonitorNotFound(MonitorError):
    pass


class FetchBlocked(Exception):
    """The source must not be fetched (robots.txt, 401/403/429/503)."""


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------


def robots_allows(url: str) -> bool:
    """True when robots.txt permits fetching this URL for our user agent."""
    from urllib.parse import urlparse
    from urllib.robotparser import RobotFileParser

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    parser = RobotFileParser(f"{parsed.scheme}://{parsed.netloc}/robots.txt")
    try:
        parser.read()
    except Exception:
        return True  # no robots.txt reachable → allowed
    return parser.can_fetch(DEFAULT_USER_AGENT, url)


def fetch_url(url: str) -> tuple[str, int, int]:
    """Default fetcher: robots check first, then one polite GET."""
    import httpx

    if not robots_allows(url):
        raise FetchBlocked("robots.txt disallows fetching this URL")
    response = httpx.get(
        url, headers={"User-Agent": DEFAULT_USER_AGENT}, timeout=20, follow_redirects=True
    )
    if response.status_code in (401, 403, 429, 503):
        raise FetchBlocked(f"the site refused the request (HTTP {response.status_code})")
    response.raise_for_status()
    return response.text, response.status_code, len(response.content)


def get_fetcher():
    """Injectable: tests replace this with a fake fetcher."""
    return fetch_url


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------


def create_source(session: Session, *, organization_id: str, workspace_id: str, kind: str,
                  name: str, url: str, interval_minutes: int = 1440,
                  created_by: str | None = None) -> dict:
    if not url.startswith(("http://", "https://")):
        raise MonitorError("url must start with http:// or https://")
    row = session.execute(
        text(
            "insert into public.monitor_sources "
            "(organization_id, workspace_id, kind, name, url, interval_minutes, created_by) "
            "values (:org, :ws, :kind, :name, :url, :interval, :by) returning *"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "kind": kind, "name": name,
         "url": url, "interval": interval_minutes, "by": str(created_by) if created_by else None},
    ).mappings().one()
    return dict(row)


def list_sources(session: Session, workspace_id: str) -> list[dict]:
    rows = session.execute(
        text("select * from public.monitor_sources where workspace_id = :ws order by created_at desc"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def get_source(session: Session, source_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.monitor_sources where id = :id"), {"id": str(source_id)}
    ).mappings().first()
    return dict(row) if row else None


def patch_source(session: Session, source_id: str, changes: dict[str, Any]) -> dict:
    source = get_source(session, source_id)
    if source is None:
        raise MonitorNotFound("source not found")
    fields = {k: v for k, v in changes.items() if k in ("enabled", "interval_minutes", "name") and v is not None}
    if not fields:
        return source
    sets = ", ".join(f"{k} = :{k}" for k in fields)
    row = session.execute(
        text(f"update public.monitor_sources set {sets}, updated_at = now() where id = :id returning *"),
        {**fields, "id": str(source_id)},
    ).mappings().one()
    return dict(row)


def delete_source(session: Session, source_id: str) -> None:
    result = session.execute(
        text("delete from public.monitor_sources where id = :id"), {"id": str(source_id)}
    )
    if result.rowcount == 0:
        raise MonitorNotFound("source not found")


def list_snapshots(session: Session, source_id: str, limit: int = 20) -> list[dict]:
    rows = session.execute(
        text("select id, source_id, content_hash, byte_size, http_status, fetched_at "
             "from public.monitor_snapshots where source_id = :id order by fetched_at desc limit :limit"),
        {"id": str(source_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


def _latest_snapshot(session: Session, source_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.monitor_snapshots where source_id = :id "
             "order by fetched_at desc, id desc limit 1"),
        {"id": str(source_id)},
    ).mappings().first()
    return dict(row) if row else None


def _mark_source(session: Session, source_id: str, *, status: str, error: str | None = None) -> None:
    session.execute(
        text("update public.monitor_sources set last_run_at = now(), last_status = :s, "
             "last_error = :e, updated_at = now() where id = :id"),
        {"s": status, "e": error, "id": str(source_id)},
    )


# ---------------------------------------------------------------------------
# Diff and assessment
# ---------------------------------------------------------------------------


def unified_diff(old: str, new: str, max_lines: int = 200) -> str:
    lines = list(difflib.unified_diff(
        old.splitlines(), new.splitlines(), fromfile="previous", tofile="current", lineterm="", n=1
    ))
    return "\n".join(lines[:max_lines])


def _assess_change(session: Session, *, source: dict, old: str, new: str, diff: str) -> ChangeAssessment:
    prompt = (
        f"Source: {source['name']} ({source['kind']})\n\n"
        f"DIFF:\n{diff[:6000]}\n\n"
        f"PREVIOUS (truncated):\n{old[:3000]}\n\n"
        f"CURRENT (truncated):\n{new[:3000]}"
    )
    try:
        result = llm_gateway.generate_structured_output(
            session,
            organization_id=str(source["organization_id"]),
            workspace_id=str(source["workspace_id"]),
            target_schema=ChangeAssessment,
            system_prompt=CHANGE_SYSTEM_PROMPT,
            user_prompt=prompt,
            metadata={"module": "monitor"},
            max_output_tokens=500,
        )
        return result.data  # type: ignore[return-value]
    except llm_gateway.LLMGatewayError:
        # Never lose a change because the summariser failed.
        return ChangeAssessment(
            meaningful=True,
            importance="medium",
            summary="The page content changed (AI summary unavailable).",
            changes=[],
        )


# ---------------------------------------------------------------------------
# Running a source
# ---------------------------------------------------------------------------


def run_source(session: Session, source: dict, *, fetcher=None) -> dict:
    """Fetch → snapshot → diff → assess → change → alert (only if meaningful)."""
    fetcher = fetcher or get_fetcher()

    try:
        content, http_status, byte_size = fetcher(source["url"])
    except FetchBlocked as exc:
        _mark_source(session, source["id"], status="blocked", error=str(exc)[:500])
        return {"source_id": source["id"], "status": "blocked", "error": str(exc)}
    except Exception as exc:
        _mark_source(session, source["id"], status="error", error=str(exc)[:500])
        return {"source_id": source["id"], "status": "error", "error": str(exc)}

    content = content or ""
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    previous = _latest_snapshot(session, source["id"])

    if previous is not None and previous["content_hash"] == digest:
        _mark_source(session, source["id"], status="ok")
        return {"source_id": source["id"], "status": "unchanged"}

    snapshot_id = session.execute(
        text(
            "insert into public.monitor_snapshots "
            "(organization_id, workspace_id, source_id, content_hash, content, http_status, byte_size) "
            "values (:org, :ws, :src, :hash, :content, :status, :size) returning id"
        ),
        {"org": str(source["organization_id"]), "ws": str(source["workspace_id"]),
         "src": str(source["id"]), "hash": digest, "content": content,
         "status": http_status, "size": byte_size},
    ).scalar()

    if previous is None:
        _mark_source(session, source["id"], status="ok")
        return {"source_id": source["id"], "status": "baseline"}

    diff = unified_diff(previous["content"], content)
    assessment = _assess_change(session, source=source, old=previous["content"], new=content, diff=diff)

    details = {
        "changes": assessment.changes,
        "recommended_action": assessment.recommended_action,
        "diff": diff[:4000],
    }
    change = session.execute(
        text(
            "insert into public.monitor_changes "
            "(organization_id, workspace_id, source_id, snapshot_id, previous_snapshot_id, summary, "
            " importance, meaningful, details) "
            "values (:org, :ws, :src, :snap, :prev, :summary, :importance, :meaningful, cast(:details as jsonb)) "
            "returning *"
        ),
        {"org": str(source["organization_id"]), "ws": str(source["workspace_id"]),
         "src": str(source["id"]), "snap": snapshot_id, "prev": previous["id"],
         "summary": assessment.summary, "importance": assessment.importance,
         "meaningful": bool(assessment.meaningful), "details": json.dumps(details)},
    ).mappings().one()

    if assessment.meaningful:
        severity = {"low": "low", "medium": "medium", "high": "high"}.get(assessment.importance, "medium")
        session.execute(
            text("insert into public.alerts (organization_id, workspace_id, source_id, change_id, "
                 " title, body, severity) values (:org, :ws, :src, :change, :title, :body, :sev)"),
            {"org": str(source["organization_id"]), "ws": str(source["workspace_id"]),
             "src": str(source["id"]), "change": change["id"],
             "title": f"Change detected: {source['name']}",
             "body": assessment.summary, "sev": severity},
        )

    _mark_source(session, source["id"], status="changed")
    audit.write_audit(
        session, organization_id=str(source["organization_id"]), workspace_id=str(source["workspace_id"]),
        action="monitor.change_detected", entity_type="monitor_change",
        metadata={"change_id": change["id"], "source_id": str(source["id"]),
                  "meaningful": bool(assessment.meaningful), "importance": assessment.importance},
    )
    return {
        "source_id": source["id"], "status": "changed", "change_id": change["id"],
        "meaningful": bool(assessment.meaningful), "summary": assessment.summary,
    }


def run_due_sources(session: Session, workspace_id: str, *, now: datetime | None = None,
                    fetcher=None) -> dict:
    """Run every enabled source whose interval has elapsed."""
    now = now or datetime.now(timezone.utc)
    sources = list_sources(session, workspace_id)
    results = []
    for source in sources:
        if not source["enabled"]:
            continue
        last_run = source["last_run_at"]
        if last_run is not None and now - last_run < timedelta(minutes=int(source["interval_minutes"])):
            continue
        results.append(run_source(session, source, fetcher=fetcher))
    return {"ran": len(results), "results": results}


# ---------------------------------------------------------------------------
# Changes and alerts
# ---------------------------------------------------------------------------


def list_changes(session: Session, workspace_id: str, limit: int = 100) -> list[dict]:
    rows = session.execute(
        text("select c.*, s.name as source_name from public.monitor_changes c "
             "left join public.monitor_sources s on s.id = c.source_id "
             "where c.workspace_id = :ws order by c.created_at desc limit :limit"),
        {"ws": str(workspace_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


def list_alerts(session: Session, workspace_id: str, status: str | None = None,
                limit: int = 100) -> list[dict]:
    if status:
        rows = session.execute(
            text("select * from public.alerts where workspace_id = :ws and status = :s "
                 "order by created_at desc limit :limit"),
            {"ws": str(workspace_id), "s": status, "limit": limit},
        ).mappings().all()
    else:
        rows = session.execute(
            text("select * from public.alerts where workspace_id = :ws order by created_at desc limit :limit"),
            {"ws": str(workspace_id), "limit": limit},
        ).mappings().all()
    return [dict(r) for r in rows]


def set_alert_status(session: Session, alert_id: str, status: str) -> dict:
    if status not in ("open", "acknowledged", "dismissed"):
        raise MonitorError(f"unknown alert status {status!r}")
    row = session.execute(
        text("update public.alerts set status = :s, acknowledged_at = case when :s <> 'open' then now() "
             "else acknowledged_at end where id = :id returning *"),
        {"s": status, "id": str(alert_id)},
    ).mappings().first()
    if row is None:
        raise MonitorNotFound("alert not found")
    return dict(row)


# ---------------------------------------------------------------------------
# Review replies
# ---------------------------------------------------------------------------


def get_reply(session: Session, reply_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.review_replies where id = :id"), {"id": str(reply_id)}
    ).mappings().first()
    return dict(row) if row else None


def list_replies(session: Session, workspace_id: str, limit: int = 100) -> list[dict]:
    rows = session.execute(
        text("select * from public.review_replies where workspace_id = :ws "
             "order by created_at desc limit :limit"),
        {"ws": str(workspace_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


def draft_review_reply(session: Session, *, organization_id: str, workspace_id: str,
                       review_text: str, review_ref: str | None = None,
                       source_id: str | None = None, actor_user_id: str | None = None) -> dict:
    """Draft a reply with the model, then put it in the shared approval queue."""
    facts_rows = session.execute(
        text("select key, value from public.business_facts where workspace_id = :ws "
             "and status = 'verified' order by key limit 30"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    facts = "\n".join(f"- {r['key']}: {r['value']}" for r in facts_rows) or "none"

    prompt = (
        f"Verified business facts:\n{facts}\n\n"
        f"Customer review:\n{review_text}\n\n"
        "Write a short public reply."
    )
    try:
        result = llm_gateway.generate_structured_output(
            session,
            organization_id=organization_id,
            workspace_id=workspace_id,
            target_schema=ReviewReplyDraft,
            system_prompt=REPLY_SYSTEM_PROMPT,
            user_prompt=prompt,
            metadata={"module": "monitor"},
            max_output_tokens=400,
        )
        draft: ReviewReplyDraft = result.data  # type: ignore[assignment]
    except llm_gateway.LLMGatewayError as exc:
        raise MonitorError(f"could not draft a reply: {exc}") from exc

    reply = session.execute(
        text(
            "insert into public.review_replies "
            "(organization_id, workspace_id, source_id, review_text, review_ref, draft_text, tone, created_by) "
            "values (:org, :ws, :src, :review, :ref, :draft, :tone, :by) returning *"
        ),
        {"org": organization_id, "ws": workspace_id, "src": source_id, "review": review_text,
         "ref": review_ref, "draft": draft.reply, "tone": draft.tone,
         "by": str(actor_user_id) if actor_user_id else None},
    ).mappings().one()

    approval = approvals_service.create_approval(
        session,
        organization_id=organization_id,
        workspace_id=workspace_id,
        module="monitor",
        title=f"Publish reply to review: {review_text[:60]}",
        summary="AI drafted a public reply. It is published only after a human approves it.",
        proposed_action={"action": "publish_review_reply", "review_reply_id": str(reply["id"]),
                         "draft": draft.reply},
        validation=[{"check": "no_promises", "ok": not draft.escalate},
                    {"check": "draft_ready", "ok": bool(draft.reply.strip())}],
        risk_level="high" if draft.escalate else "medium",
        priority="high" if draft.escalate else "normal",
        requested_by="review-monitor",
        source_type="review_reply",
        source_id=str(reply["id"]),
    )
    updated = session.execute(
        text("update public.review_replies set status = 'pending_approval', approval_id = :a, "
             "updated_at = now() where id = :id returning *"),
        {"a": str(approval["id"]), "id": str(reply["id"])},
    ).mappings().one()
    return dict(updated)


def update_reply_draft(session: Session, reply_id: str, draft_text: str) -> dict:
    reply = get_reply(session, reply_id)
    if reply is None:
        raise MonitorNotFound("reply not found")
    if reply["status"] not in ("draft", "pending_approval"):
        raise MonitorError(f"a {reply['status']} reply cannot be edited")
    row = session.execute(
        text("update public.review_replies set draft_text = :t, updated_at = now() "
             "where id = :id returning *"),
        {"t": draft_text, "id": str(reply_id)},
    ).mappings().one()
    return dict(row)


def set_reply_status(session: Session, reply_id: str, status: str) -> dict | None:
    """Used by the approvals hook: approved → reply 'approved', rejected → 'rejected'."""
    row = session.execute(
        text("update public.review_replies set status = :s, updated_at = now() "
             "where id = :id returning *"),
        {"s": status, "id": str(reply_id)},
    ).mappings().first()
    return dict(row) if row else None


def publish_reply(session: Session, reply_id: str, actor_user_id: str | None = None) -> dict:
    """Publish a reply — only after it has been approved."""
    reply = get_reply(session, reply_id)
    if reply is None:
        raise MonitorNotFound("reply not found")
    if reply["status"] != "approved":
        raise MonitorError("a reply can only be published after a human approves it")

    row = session.execute(
        text("update public.review_replies set status = 'published', published_at = now(), "
             "updated_at = now() where id = :id returning *"),
        {"id": str(reply_id)},
    ).mappings().one()
    audit.write_audit(
        session, organization_id=reply["organization_id"], workspace_id=reply["workspace_id"],
        actor_user_id=actor_user_id, action="review_reply.published",
        entity_type="review_reply", entity_id=str(reply_id),
        metadata={"note": "recorded by NodeDesk; the platform post is made outside this system"},
    )
    return dict(row)
