"""Durable webhook inbox.

A webhook is accepted only once it is durably stored. Duplicate deliveries are
recognised by (provider, external_event_id) and ignored. Signature verification
is a plain HMAC comparison with hmac.compare_digest.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def compute_signature(secret: str, raw_body: bytes, algorithm: str = "sha256") -> str:
    digest = getattr(hashlib, algorithm)
    return hmac.new(secret.encode("utf-8"), raw_body, digest).hexdigest()


def verify_signature(secret: str, raw_body: bytes, signature: str | None,
                     algorithm: str = "sha256") -> bool:
    if not secret or not signature:
        return False
    expected = compute_signature(secret, raw_body, algorithm)
    return hmac.compare_digest(expected, signature.strip().lower())


def receive_webhook(
    session: Session,
    *,
    provider: str,
    external_event_id: str,
    raw_body: bytes,
    headers: dict[str, str],
    signature_verified: bool,
    payload: dict[str, Any] | None = None,
    organization_id: str | None = None,
    workspace_id: str | None = None,
) -> tuple[int | None, bool]:
    """Store the event. Returns (id, created). created=False means duplicate."""
    body_hash = hashlib.sha256(raw_body).hexdigest()
    row_id = session.execute(
        text(
            "insert into public.webhook_events "
            "(provider, external_event_id, organization_id, workspace_id, signature_verified, "
            " raw_body_hash, headers, payload) "
            "values (:provider, :ext, :org, :ws, :verified, :hash, cast(:headers as jsonb), cast(:payload as jsonb)) "
            "on conflict (provider, external_event_id) do nothing "
            "returning id"
        ),
        {
            "provider": provider,
            "ext": external_event_id,
            "org": str(organization_id) if organization_id else None,
            "ws": str(workspace_id) if workspace_id else None,
            "verified": bool(signature_verified),
            "hash": body_hash,
            "headers": json.dumps(headers or {}),
            "payload": json.dumps(payload or {}),
        },
    ).scalar()
    return (int(row_id) if row_id is not None else None), row_id is not None


def mark_processed(session: Session, event_id: int, status: str = "processed",
                   error: str | None = None) -> None:
    session.execute(
        text(
            "update public.webhook_events set status = :status, processed_at = now(), "
            "attempts = attempts + 1, last_error = :err where id = :id"
        ),
        {"status": status, "err": error, "id": event_id},
    )
