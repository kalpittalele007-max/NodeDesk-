from __future__ import annotations

import hashlib
import hmac
import json
import uuid

from app.services import llm_gateway, whatsapp as whatsapp_service
from helpers import auth, create_org, create_workspace, signup, tenant_session

APP_SECRET = "test-app-secret"


class FakeWhatsAppClient:
    def __init__(self):
        self.texts: list[tuple[str, str]] = []
        self.templates: list[tuple[str, str]] = []

    def send_text(self, phone, body):
        self.texts.append((phone, body))
        return {"messages": [{"id": "wamid.out" + uuid.uuid4().hex[:16]}]}

    def send_template(self, phone, name, language="en", params=None):
        self.templates.append((phone, name))
        return {"messages": [{"id": "wamid.tpl" + uuid.uuid4().hex[:16]}]}


def _sign(body: bytes) -> str:
    return "sha256=" + hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()


def _payload(phone_number_id: str, messages=None, statuses=None):
    value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": phone_number_id}}
    if messages:
        value["messages"] = messages
        value["contacts"] = [
            {"wa_id": m["from"], "profile": {"name": "Asha"}} for m in messages
        ]
    if statuses:
        value["statuses"] = statuses
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"field": "messages", "value": value}]}]}


def _text_message(wa_id: str, body: str, sender: str = "919999900000"):
    return {"from": sender, "id": wa_id, "timestamp": "1700000000", "type": "text",
            "text": {"body": body}}


def _turn(reply="Thanks!") -> str:
    return json.dumps({
        "reply": reply, "name": None, "phone": None, "email": None, "intent": None,
        "answers": {}, "wants_to_book": False, "selected_slot": None, "uncertain": False,
    })


def _setup(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    phone_number_id = "pn" + uuid.uuid4().hex[:12]
    r = client.post(
        f"/workspaces/{ws['id']}/whatsapp/channels",
        json={"phone_number_id": phone_number_id, "display_number": "+91 99999 00000"},
        headers=auth(s["access_token"]),
    )
    assert r.status_code == 201, r.text
    return s, org, ws, phone_number_id


def _post_webhook(client, payload: dict, signature: str | None = None):
    body = json.dumps(payload).encode()
    headers = {"content-type": "application/json",
               "x-hub-signature-256": signature if signature is not None else _sign(body)}
    return client.post("/webhooks/whatsapp", content=body, headers=headers)


def test_webhook_get_verification(client):
    ok = client.get("/webhooks/whatsapp", params={
        "hub.mode": "subscribe", "hub.verify_token": "test-verify-token", "hub.challenge": "challenge-123",
    })
    assert ok.status_code == 200
    assert ok.text == "challenge-123"

    bad = client.get("/webhooks/whatsapp", params={
        "hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "x",
    })
    assert bad.status_code == 403


def test_webhook_rejects_bad_signature(client):
    r = _post_webhook(client, _payload("pn-unused", [_text_message("wamid.bad1", "hi")]), signature="sha256=deadbeef")
    assert r.status_code == 401


def test_inbound_message_runs_lead_flow_and_replies(client, monkeypatch):
    s, org, ws, pnid = _setup(client)
    fake = FakeWhatsAppClient()
    monkeypatch.setattr(whatsapp_service, "get_whatsapp_client", lambda: fake)

    llm_gateway.set_stub_response(_turn("Hello! How can I help you today?"))
    try:
        r = _post_webhook(client, _payload(pnid, [_text_message("wamid.in1", "Hi, I need a consultation")]))
    finally:
        llm_gateway.set_stub_response(None)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["processed"] == 1
    assert body["duplicates"] == 0

    # the reply was sent through the (fake) Cloud API client
    assert fake.texts
    assert fake.texts[0][0] == "919999900000"
    assert "How can I help" in fake.texts[0][1]

    # a lead and a conversation exist, and the message log has both directions
    leads = client.get(f"/workspaces/{ws['id']}/leads", headers=auth(s["access_token"])).json()
    assert len(leads) == 1
    assert leads[0]["phone"] == "919999900000"
    assert leads[0]["channel"] == "whatsapp"

    messages = client.get(f"/workspaces/{ws['id']}/whatsapp/messages", headers=auth(s["access_token"])).json()
    directions = sorted(m["direction"] for m in messages)
    assert directions == ["inbound", "outbound"]
    outbound = [m for m in messages if m["direction"] == "outbound"][0]
    assert outbound["status"] == "sent"

    # inbound message implies consent
    contacts = client.get(f"/workspaces/{ws['id']}/whatsapp/contacts", headers=auth(s["access_token"])).json()
    assert contacts[0]["consent"] == "opted_in"


def test_duplicate_message_id_is_ignored(client, monkeypatch):
    s, org, ws, pnid = _setup(client)
    fake = FakeWhatsAppClient()
    monkeypatch.setattr(whatsapp_service, "get_whatsapp_client", lambda: fake)

    llm_gateway.set_stub_response(_turn("First reply"))
    try:
        first = _post_webhook(client, _payload(pnid, [_text_message("wamid.dup1", "hello")]))
        second = _post_webhook(client, _payload(pnid, [_text_message("wamid.dup1", "hello")]))
    finally:
        llm_gateway.set_stub_response(None)

    assert first.json()["processed"] == 1
    assert second.json()["processed"] == 0
    assert second.json()["duplicates"] == 1
    assert len(fake.texts) == 1

    messages = client.get(f"/workspaces/{ws['id']}/whatsapp/messages", headers=auth(s["access_token"])).json()
    inbound = [m for m in messages if m["direction"] == "inbound"]
    assert len(inbound) == 1


def test_delivery_status_update_is_recorded(client, monkeypatch):
    s, org, ws, pnid = _setup(client)
    fake = FakeWhatsAppClient()
    monkeypatch.setattr(whatsapp_service, "get_whatsapp_client", lambda: fake)

    llm_gateway.set_stub_response(_turn("Reply"))
    try:
        _post_webhook(client, _payload(pnid, [_text_message("wamid.status1", "hello")]))
    finally:
        llm_gateway.set_stub_response(None)

    outbound = [m for m in client.get(
        f"/workspaces/{ws['id']}/whatsapp/messages", headers=auth(s["access_token"])
    ).json() if m["direction"] == "outbound"][0]
    assert outbound["status"] == "sent"
    wa_id = outbound["wa_message_id"]
    assert wa_id

    status_payload = _payload(pnid, statuses=[{"id": wa_id, "status": "delivered", "timestamp": "1700000001"}])
    r = _post_webhook(client, status_payload)
    assert r.status_code == 200
    assert r.json()["statuses"] == 1

    updated = [m for m in client.get(
        f"/workspaces/{ws['id']}/whatsapp/messages", headers=auth(s["access_token"])
    ).json() if m["direction"] == "outbound"][0]
    assert updated["status"] == "delivered"


def test_outside_service_window_requires_an_approved_template(client, monkeypatch):
    s, org, ws, pnid = _setup(client)
    token = s["access_token"]
    fake = FakeWhatsAppClient()
    monkeypatch.setattr(whatsapp_service, "get_whatsapp_client", lambda: fake)

    # no inbound message from this number → the 24h window is closed
    refused = client.post(
        f"/workspaces/{ws['id']}/whatsapp/send",
        json={"phone": "918888800000", "body": "Hello there"},
        headers=auth(token),
    )
    assert refused.status_code == 409

    client.post(
        f"/workspaces/{ws['id']}/whatsapp/templates",
        json={"name": "follow_up", "body": "Hi {{1}}, following up on your enquiry.", "status": "approved"},
        headers=auth(token),
    )
    sent = client.post(
        f"/workspaces/{ws['id']}/whatsapp/send",
        json={"phone": "918888800000", "template_name": "follow_up"},
        headers=auth(token),
    )
    assert sent.status_code == 201, sent.text
    assert sent.json()["type"] == "template"
    assert fake.templates == [("918888800000", "follow_up")]


def test_opted_out_contact_is_never_messaged(client, monkeypatch):
    s, org, ws, pnid = _setup(client)
    token = s["access_token"]
    fake = FakeWhatsAppClient()
    monkeypatch.setattr(whatsapp_service, "get_whatsapp_client", lambda: fake)

    opt_out = client.post(
        f"/workspaces/{ws['id']}/whatsapp/contacts/919999900000/consent",
        json={"consent": "opted_out"},
        headers=auth(token),
    )
    assert opt_out.status_code == 200
    assert opt_out.json()["consent"] == "opted_out"

    refused = client.post(
        f"/workspaces/{ws['id']}/whatsapp/send",
        json={"phone": "919999900000", "template_name": "follow_up"},
        headers=auth(token),
    )
    assert refused.status_code == 409
    assert fake.templates == []

    # an inbound message from an opted-out contact does not re-consent them
    llm_gateway.set_stub_response(_turn("Sorry, you are unsubscribed."))
    try:
        r = _post_webhook(client, _payload(pnid, [_text_message("wamid.optout1", "hello again")]))
    finally:
        llm_gateway.set_stub_response(None)
    assert r.status_code == 200

    contacts = client.get(f"/workspaces/{ws['id']}/whatsapp/contacts", headers=auth(token)).json()
    assert contacts[0]["consent"] == "opted_out"
    # the automatic reply was refused, not sent
    assert fake.texts == []


def test_whatsapp_is_tenant_isolated(client):
    a, org_a, ws_a, pnid = _setup(client)
    b = signup(client)

    assert client.get(f"/workspaces/{ws_a['id']}/whatsapp/messages", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a['id']}/whatsapp/channels", headers=auth(b["access_token"])).status_code == 404

    with tenant_session(b["user"]["id"]) as session:
        from sqlalchemy import text

        for table in ("whatsapp_channels", "whatsapp_contacts", "whatsapp_messages"):
            assert session.execute(text(f"select count(*) from {table}")).scalar() == 0, table


def test_webhook_without_a_known_channel_is_ignored(client):
    # the payload's phone_number_id belongs to no channel
    payload = _payload("9999999999", [_text_message("wamid.unknown1", "hello")])
    r = _post_webhook(client, payload)
    assert r.status_code == 200
    assert r.json()["processed"] == 0
    assert any("no active channel" in e for e in r.json()["errors"])
