"""Transactional outbox.

Business code calls `enqueue(...)` inside the same database transaction as the
state change it describes. The outbox dispatcher (a Celery beat task) then
moves pending events onto the queue. If the transaction rolls back, the event
never existed; if Redis is down, the event stays pending — it is never lost.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.orm import Session


def enqueue(
    session: Session,
    *,
    event_type: str,
    organization_id: str | None = None,
    workspace_id: str | None = None,
    payload: dict[str, Any] | None = None,
    dedupe_key: str | None = None,
) -> int | None:
    """Insert an outbox event in the caller's transaction.

    Returns the new id, or None when an event with the same dedupe_key exists.
    """
    return session.execute(
        text(
            "insert into public.outbox_events "
            "(event_type, organization_id, workspace_id, dedupe_key, payload) "
            "values (:event_type, :org, :ws, :dedupe, cast(:payload as jsonb)) "
            "on conflict (dedupe_key) do nothing "
            "returning id"
        ),
        {
            "event_type": event_type,
            "org": str(organization_id) if organization_id else None,
            "ws": str(workspace_id) if workspace_id else None,
            "dedupe": dedupe_key,
            "payload": json.dumps(payload or {}),
        },
    ).scalar()


def claim_pending(session: Session, limit: int = 50) -> list[dict]:
    rows = session.execute(
        text(
            "select id, event_type, organization_id, workspace_id, payload, attempts "
            "from public.outbox_events "
            "where status = 'pending' and available_at <= now() "
            "order by id "
            "limit :limit "
            "for update skip locked"
        ),
        {"limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


def dispatch_pending(
    session: Session,
    sender: Callable[[dict], None],
    *,
    limit: int = 50,
    max_attempts: int = 5,
) -> dict[str, int]:
    """Hand pending events to `sender` (the queue). Bounded retries, then dead-letter."""
    rows = claim_pending(session, limit=limit)
    dispatched = failed = dead = 0

    for row in rows:
        try:
            sender(row)
        except Exception as exc:  # queue down, handler rejected, ...
            attempts = int(row["attempts"]) + 1
            if attempts >= max_attempts:
                session.execute(
                    text("update public.outbox_events set status = 'dead', attempts = :a, "
                         "last_error = :err where id = :id"),
                    {"a": attempts, "err": str(exc)[:500], "id": row["id"]},
                )
                session.execute(
                    text("insert into public.dead_letter_records (source, source_id, organization_id, payload, error) "
                         "values ('outbox', :sid, :org, cast(:payload as jsonb), :err)"),
                    {"sid": row["id"], "org": row["organization_id"],
                     "payload": json.dumps(row["payload"] or {}), "err": str(exc)[:500]},
                )
                dead += 1
            else:
                backoff_seconds = min(300, 2 ** attempts)
                session.execute(
                    text("update public.outbox_events set attempts = :a, last_error = :err, "
                         "available_at = now() + (:backoff || ' seconds')::interval where id = :id"),
                    {"a": attempts, "err": str(exc)[:500], "backoff": backoff_seconds, "id": row["id"]},
                )
                failed += 1
            continue

        session.execute(
            text("update public.outbox_events set status = 'dispatched', attempts = attempts + 1, "
                 "dispatched_at = now() where id = :id"),
            {"id": row["id"]},
        )
        dispatched += 1

    return {"dispatched": dispatched, "failed": failed, "dead": dead, "claimed": len(rows)}
