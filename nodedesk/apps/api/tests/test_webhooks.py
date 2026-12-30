from __future__ import annotations

import hashlib
import hmac
import json

from sqlalchemy import text

from app.services import webhooks
from helpers import tenant_session, signup

SECRET = "test-webhook-secret"


def _sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def test_signature_verification():
    body = b'{"id": "evt-1"}'
    sig = webhooks.compute_signature(SECRET, body)
    assert webhooks.verify_signature(SECRET, body, sig) is True
    assert webhooks.verify_signature(SECRET, body, "deadbeef") is False
    assert webhooks.verify_signature("", body, sig) is False


def test_webhook_is_stored_and_deduplicated(client):
    body = json.dumps({"id": "evt-abc", "type": "message"}).encode()
    headers = {
        "content-type": "application/json",
        "x-hub-signature-256": _sign(body),
    }

    first = client.post("/webhooks/meta_whatsapp", content=body, headers=headers)
    assert first.status_code == 202
    assert first.json()["duplicate"] is False

    second = client.post("/webhooks/meta_whatsapp", content=body, headers=headers)
    assert second.status_code == 202
    assert second.json()["duplicate"] is True

    s = signup(client)
    with tenant_session(s["user"]["id"]) as session:
        count = session.execute(
            text("select count(*) from webhook_events where external_event_id = 'evt-abc'")
        ).scalar()
        assert count == 1
        verified = session.execute(
            text("select signature_verified from webhook_events where external_event_id = 'evt-abc'")
        ).scalar()
        assert verified is True


def test_webhook_with_bad_signature_is_rejected(client):
    body = b'{"id": "evt-bad"}'
    r = client.post(
        "/webhooks/meta_whatsapp",
        content=body,
        headers={"content-type": "application/json", "x-hub-signature-256": "sha256=not-a-real-signature"},
    )
    assert r.status_code == 401
