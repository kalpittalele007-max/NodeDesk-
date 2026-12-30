"""NodeDesk Celery tasks (Phase 2).

Phase 2 wires the shared platform core: the transactional outbox dispatcher,
the usage rollup and the webhook inbox drain. Module handlers (invoice, lead,
support, monitor, voice) register in Phase 3+ — the task names below are the
stable contract they plug into.
"""
from __future__ import annotations

import json
import logging

from sqlalchemy import text

from celery_app import celery_app
from db import engine

logger = logging.getLogger("nodedesk.worker")

MAX_ATTEMPTS = 5


@celery_app.task(name="worker.heartbeat")
def heartbeat() -> dict:
    return {"status": "ok", "worker": "nodedesk"}


@celery_app.task(name="worker.dispatch_outbox")
def dispatch_outbox(limit: int = 50) -> dict:
    """Move pending outbox events onto the queue. Never loses an event.

    A failed send increments attempts and pushes available_at out with backoff;
    after MAX_ATTEMPTS the event is marked dead and copied to dead_letter_records.
    """
    dispatched = failed = dead = 0
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                "select id, event_type, organization_id, workspace_id, payload, attempts "
                "from public.outbox_events "
                "where status = 'pending' and available_at <= now() "
                "order by id limit :limit for update skip locked"
            ),
            {"limit": limit},
        ).mappings().all()

        for row in rows:
            try:
                celery_app.send_task(
                    "worker.handle_outbox_event",
                    args=[row["id"], row["event_type"], row["payload"]],
                )
            except Exception as exc:  # broker down, serialisation error, ...
                attempts = int(row["attempts"]) + 1
                if attempts >= MAX_ATTEMPTS:
                    conn.execute(
                        text("update public.outbox_events set status = 'dead', attempts = :a, "
                             "last_error = :err where id = :id"),
                        {"a": attempts, "err": str(exc)[:500], "id": row["id"]},
                    )
                    conn.execute(
                        text("insert into public.dead_letter_records "
                             "(source, source_id, organization_id, payload, error) "
                             "values ('outbox', :sid, :org, cast(:payload as jsonb), :err)"),
                        {"sid": row["id"], "org": row["organization_id"],
                         "payload": json.dumps(row["payload"] or {}), "err": str(exc)[:500]},
                    )
                    dead += 1
                else:
                    conn.execute(
                        text("update public.outbox_events set attempts = :a, last_error = :err, "
                             "available_at = now() + (:backoff || ' seconds')::interval where id = :id"),
                        {"a": attempts, "err": str(exc)[:500],
                         "backoff": min(300, 2 ** attempts), "id": row["id"]},
                    )
                    failed += 1
                continue

            conn.execute(
                text("update public.outbox_events set status = 'dispatched', "
                     "attempts = attempts + 1, dispatched_at = now() where id = :id"),
                {"id": row["id"]},
            )
            dispatched += 1

    return {"dispatched": dispatched, "failed": failed, "dead": dead}


@celery_app.task(name="worker.handle_outbox_event")
def handle_outbox_event(event_id: int, event_type: str, payload: dict) -> dict:
    """Placeholder consumer.

    Phase 2 has no business consumers yet: the event is acknowledged and logged.
    Module tasks (Phase 3+) are dispatched by event_type from here.
    """
    logger.info("outbox event handled (no consumer yet): %s %s", event_type, event_id)
    return {"event_id": event_id, "event_type": event_type, "handled": False}


@celery_app.task(name="worker.rollup_usage")
def rollup_usage(days: int = 2) -> dict:
    """Refresh daily usage_summaries from the append-only usage_ledger."""
    with engine.begin() as conn:
        rows = conn.execute(text("select app.rollup_usage_summaries(:days)"), {"days": days}).scalar()
    return {"rows": int(rows or 0)}


@celery_app.task(name="worker.drain_webhook_events")
def drain_webhook_events(limit: int = 50) -> dict:
    """Pick up stored webhook events for processing.

    Phase 2 only moves them from 'received' to 'processing' and logs them; the
    Meta WhatsApp handler arrives in Phase 5.
    """
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                "select id, provider, external_event_id from public.webhook_events "
                "where status = 'received' order by id limit :limit for update skip locked"
            ),
            {"limit": limit},
        ).mappings().all()
        for row in rows:
            conn.execute(
                text("update public.webhook_events set status = 'processing', attempts = attempts + 1 "
                     "where id = :id"),
                {"id": row["id"]},
            )
            logger.info("webhook event queued for handler: %s %s", row["provider"], row["external_event_id"])
    return {"picked": len(rows)}
