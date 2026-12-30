from __future__ import annotations

import json

from sqlalchemy import text

from app.services import llm_gateway
from helpers import auth, create_org, create_workspace, signup, tenant_session

SERVICE = {"X-Service-Token": "test-service-token"}
REFUND_TEXT = (
    "Refund policy: customers can request a refund within 30 days of purchase. "
    "Refunds are processed within 5 business days."
)


def _setup(client, *, enable: bool = True):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    if enable:
        r = client.put(
            f"/workspaces/{ws['id']}/voice/settings",
            json={"enabled": True},
            headers=auth(s["access_token"]),
        )
        assert r.status_code == 200, r.text
    return s, org, ws


def _support_answer(citations=None, escalate: bool = False) -> str:
    return json.dumps({
        "answer": "Refunds are allowed within 30 days.",
        "supported": bool(citations),
        "citations": citations or [],
        "escalate": escalate,
        "escalation_reason": "no answer" if escalate else None,
        "category": "general",
        "confidence": 0.85,
    })


def _lead_turn(reply="Sure — which time works?", **kw) -> str:
    return json.dumps({
        "reply": reply, "name": kw.get("name"), "phone": None, "email": None,
        "intent": kw.get("intent"), "answers": kw.get("answers", {}),
        "wants_to_book": kw.get("wants_to_book", False),
        "selected_slot": kw.get("selected_slot"), "uncertain": False,
    })


def _start(client, ws_id, **kw):
    r = client.post(
        f"/workspaces/{ws_id}/voice/calls",
        json={"from_number": "919999900000", **kw},
        headers=SERVICE,
    )
    assert r.status_code == 201, r.text
    return r.json()


def _turn(client, ws_id, call_id, text, **kw):
    return client.post(
        f"/workspaces/{ws_id}/voice/calls/{call_id}/turns",
        json={"caller_text": text, **kw},
        headers=SERVICE,
    )


def _chunk_ids(user_id: str, ws_id: str) -> list[int]:
    with tenant_session(user_id, ws_id) as session:
        rows = session.execute(
            text("select id from knowledge_chunks where workspace_id = :ws order by id"),
            {"ws": ws_id},
        ).all()
    return [int(r[0]) for r in rows]


# ---------------------------------------------------------------------------
# Settings and auth
# ---------------------------------------------------------------------------


def test_voice_settings_defaults_and_update(client):
    s, org, ws = _setup(client, enable=False)

    defaults = client.get(f"/workspaces/{ws['id']}/voice/settings", headers=auth(s["access_token"])).json()
    assert defaults["enabled"] is False
    assert defaults["require_consent"] is True
    assert defaults["greeting"]

    updated = client.put(
        f"/workspaces/{ws['id']}/voice/settings",
        json={"enabled": True, "greeting": "Welcome to Sharma Dental.", "voice": "anushka"},
        headers=auth(s["access_token"]),
    ).json()
    assert updated["enabled"] is True
    assert updated["greeting"] == "Welcome to Sharma Dental."


def test_calls_require_the_service_token_and_enabled_voice(client):
    s, org, ws = _setup(client, enable=False)

    # disabled → 409 even with a valid service token
    disabled = client.post(
        f"/workspaces/{ws['id']}/voice/calls", json={"from_number": "919999900000"}, headers=SERVICE
    )
    assert disabled.status_code == 409

    client.put(f"/workspaces/{ws['id']}/voice/settings", json={"enabled": True},
               headers=auth(s["access_token"]))

    assert client.post(f"/workspaces/{ws['id']}/voice/calls", json={}).status_code == 401
    assert client.post(
        f"/workspaces/{ws['id']}/voice/calls", json={}, headers={"X-Service-Token": "wrong"}
    ).status_code == 401


def test_start_call_returns_greeting_with_recording_disclosure(client):
    s, org, ws = _setup(client)
    started = _start(client, ws["id"])
    assert started["consent"] == "pending"
    assert "recorded" in started["greeting"].lower()
    assert started["call_id"]


# ---------------------------------------------------------------------------
# Turns: FAQ, booking, handoff, consent
# ---------------------------------------------------------------------------


def test_turn_answers_faq_from_the_shared_knowledge_base(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    client.post(
        f"/workspaces/{ws['id']}/knowledge/documents",
        json={"title": "Refund policy", "text": REFUND_TEXT},
        headers=auth(token),
    )
    chunk_id = _chunk_ids(s["user"]["id"], ws["id"])[0]

    call = _start(client, ws["id"])

    llm_gateway.set_stub_response(_support_answer(citations=[{"chunk_id": chunk_id}]))
    try:
        r = _turn(client, ws["id"], call["call_id"], "What is your refund policy?", ttfa_ms=620, turn_ms=900)
    finally:
        llm_gateway.set_stub_response(None)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "answered"
    assert body["handoff"] is False
    assert "refund" in body["reply"].lower()

    detail = client.get(f"/voice/calls/{call['call_id']}", headers=auth(token)).json()
    assert [t["role"] for t in detail["transcript"]] == ["assistant", "caller", "assistant"]
    assert detail["outcome"] == "answered"
    assert detail["metrics"]["ttfa_ms"] == [620]


def test_turn_books_an_appointment_through_the_shared_calendar(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    call = _start(client, ws["id"])

    llm_gateway.set_stub_response(_lead_turn("Happy to help — which time suits you?", wants_to_book=True))
    try:
        first = _turn(client, ws["id"], call["call_id"], "I want to book an appointment")
    finally:
        llm_gateway.set_stub_response(None)

    assert first.status_code == 200, first.text
    assert first.json()["outcome"] == "answered"
    assert "Available appointment slots" in first.json()["reply"]

    detail = client.get(f"/voice/calls/{call['call_id']}", headers=auth(token)).json()
    conversation_id = detail["lead_conversation_id"]
    assert conversation_id

    conversation = client.get(f"/lead-conversations/{conversation_id}", headers=auth(token)).json()
    chosen = conversation["offered_slots"][0]

    llm_gateway.set_stub_response(_lead_turn("Booked!", selected_slot=chosen))
    try:
        second = _turn(client, ws["id"], call["call_id"], "The first one works")
    finally:
        llm_gateway.set_stub_response(None)

    body = second.json()
    assert body["outcome"] == "booked"
    assert body["appointment_id"]

    appointments = client.get(f"/workspaces/{ws['id']}/appointments", headers=auth(token)).json()
    assert len(appointments) == 1
    assert appointments[0]["contact_phone"] == "919999900000"


def test_human_request_hands_off(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    call = _start(client, ws["id"])

    r = _turn(client, ws["id"], call["call_id"], "Can I speak to a human please?")
    assert r.status_code == 200
    assert r.json()["outcome"] == "handoff"
    assert r.json()["handoff"] is True

    ended = client.post(
        f"/workspaces/{ws['id']}/voice/calls/{call['call_id']}/end",
        json={"outcome": "handoff", "duration_seconds": 74},
        headers=SERVICE,
    )
    assert ended.status_code == 200
    assert ended.json()["outcome"] == "handoff"
    assert ended.json()["handoff"] is True
    assert ended.json()["duration_seconds"] == 74


def test_declined_recording_consent_ends_the_call(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    call = _start(client, ws["id"])

    r = _turn(client, ws["id"], call["call_id"], "hello", consent="declined")
    assert r.status_code == 200
    body = r.json()
    assert body["ended"] is True
    assert body["outcome"] == "consent_declined"

    after = _turn(client, ws["id"], call["call_id"], "hello again")
    assert after.status_code == 409  # the call is over

    detail = client.get(f"/voice/calls/{call['call_id']}", headers=auth(token)).json()
    assert detail["consent"] == "declined"
    assert detail["outcome"] == "consent_declined"


def test_granted_consent_is_recorded(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    call = _start(client, ws["id"])

    r = _turn(client, ws["id"], call["call_id"], "yes that is fine", consent="granted")
    assert r.status_code == 200
    detail = client.get(f"/voice/calls/{call['call_id']}", headers=auth(token)).json()
    assert detail["consent"] == "granted"


# ---------------------------------------------------------------------------
# Metrics and isolation
# ---------------------------------------------------------------------------


def test_voice_metrics_report_p50_and_p95(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    client.post(
        f"/workspaces/{ws['id']}/knowledge/documents",
        json={"title": "Refund policy", "text": REFUND_TEXT},
        headers=auth(token),
    )
    chunk_id = _chunk_ids(s["user"]["id"], ws["id"])[0]
    call = _start(client, ws["id"])

    llm_gateway.set_stub_response(_support_answer(citations=[{"chunk_id": chunk_id}]))
    try:
        for ttfa in (600, 700, 900):
            _turn(client, ws["id"], call["call_id"], "What is your refund policy?", ttfa_ms=ttfa, turn_ms=ttfa + 200)
    finally:
        llm_gateway.set_stub_response(None)

    client.post(
        f"/workspaces/{ws['id']}/voice/calls/{call['call_id']}/end",
        json={"outcome": "answered", "duration_seconds": 95},
        headers=SERVICE,
    )

    metrics = client.get(f"/workspaces/{ws['id']}/voice/metrics", headers=auth(token)).json()
    assert metrics["calls"] == 1
    assert metrics["answered"] == 1
    assert metrics["ttfa_p50_ms"] == 700
    assert metrics["ttfa_p95_ms"] == 900
    assert metrics["turn_p50_ms"] == 900
    assert metrics["turns_measured"] == 3


def test_voice_calls_are_tenant_isolated(client):
    a, org_a, ws_a = _setup(client)
    call = _start(client, ws_a["id"])
    b = signup(client)

    assert client.get(f"/voice/calls/{call['call_id']}", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a['id']}/voice/calls", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a['id']}/voice/metrics", headers=auth(b["access_token"])).status_code == 404

    with tenant_session(b["user"]["id"]) as session:
        for table in ("voice_settings", "call_logs", "call_transcripts"):
            assert session.execute(text(f"select count(*) from {table}")).scalar() == 0, table


def test_turns_require_the_service_token(client):
    s, org, ws = _setup(client)
    call = _start(client, ws["id"])
    r = client.post(
        f"/workspaces/{ws['id']}/voice/calls/{call['call_id']}/turns",
        json={"caller_text": "hello"},
    )
    assert r.status_code == 401
