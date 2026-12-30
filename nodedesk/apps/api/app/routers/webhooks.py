from __future__ import annotations

import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..config import get_settings
from ..deps import get_session
from ..services import webhooks as webhooks_service

router = APIRouter(tags=["webhooks"])


def _secret_for(provider: str) -> str:
    settings = get_settings()
    if provider in ("meta_whatsapp", "whatsapp"):
        return settings.webhook_secret_meta_whatsapp
    return ""


@router.post("/webhooks/{provider}", status_code=202)
async def receive_webhook(
    provider: str,
    request: Request,
    session: Session = Depends(get_session),
) -> dict:
    """Accept a webhook only after it is durably stored.

    Signature check -> store (dedup by provider + external event id) -> 202.
    Processing happens later in the worker; this endpoint never does the work
    itself, so a slow handler cannot make the sender retry a lost event.
    """
    raw = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}

    secret = _secret_for(provider)
    signature = headers.get("x-hub-signature-256") or headers.get("x-nodedesk-signature")
    if signature and signature.startswith("sha256="):
        signature = signature.split("=", 1)[1]

    verified = False
    if secret:
        verified = webhooks_service.verify_signature(secret, raw, signature)
        if not verified:
            raise HTTPException(status_code=401, detail="Invalid webhook signature")

    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except Exception:
        raise HTTPException(status_code=400, detail="Body is not valid JSON")

    external_id = (
        headers.get("x-nodedesk-event-id")
        or (str(payload.get("id")) if isinstance(payload, dict) and payload.get("id") else None)
        or hashlib.sha256(raw).hexdigest()
    )

    event_id, created = webhooks_service.receive_webhook(
        session,
        provider=provider,
        external_event_id=str(external_id),
        raw_body=raw,
        headers=headers,
        signature_verified=verified,
        payload=payload if isinstance(payload, dict) else {"raw": payload},
    )
    return {"status": "accepted", "event_id": event_id, "duplicate": not created}
