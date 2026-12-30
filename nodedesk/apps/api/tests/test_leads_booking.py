from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.services import booking
from app.services import llm_gateway
from helpers import auth, create_org, create_workspace, signup, tenant_session


def _setup(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    return s, org, ws


def _same_instant(a: str, b: str) -> bool:
    return datetime.fromisoformat(a.replace("Z", "+00:00")) == datetime.fromisoformat(b)


def _turn(reply="Thanks!", **kw) -> str:
    return json.dumps({
        "reply": reply,
        "name": kw.get("name"),
        "phone": kw.get("phone"),
        "email": kw.get("email"),
        "intent": kw.get("intent"),
        "answers": kw.get("answers", {}),
        "wants_to_book": kw.get("wants_to_book", False),
        "selected_slot": kw.get("selected_slot"),
        "uncertain": kw.get("uncertain", False),
    })


# ---------------------------------------------------------------------------
# Calendar
# ---------------------------------------------------------------------------


def test_availability_respects_working_hours_and_holidays(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    r = client.put(
        f"/workspaces/{ws['id']}/booking-settings",
        json={
            "timezone": "Asia/Kolkata",
            "slot_minutes": 30,
            "working_hours": {"mon": [["09:00", "11:00"]]},
            "holidays": [],
        },
        headers=auth(token),
    )
    assert r.status_code == 200, r.text

    monday = datetime(2026, 1, 5, 8, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    with tenant_session(s["user"]["id"], ws["id"]) as session:
        slots = booking.available_slots(session, ws["id"], now=monday, days=1, limit=10)
    assert slots == [
        "2026-01-05T09:00:00+05:30",
        "2026-01-05T09:30:00+05:30",
        "2026-01-05T10:00:00+05:30",
        "2026-01-05T10:30:00+05:30",
    ]

    # a holiday removes the whole day
    client.put(
        f"/workspaces/{ws['id']}/booking-settings",
        json={"holidays": ["2026-01-05"]},
        headers=auth(token),
    )
    with tenant_session(s["user"]["id"], ws["id"]) as session:
        assert booking.available_slots(session, ws["id"], now=monday, days=1, limit=10) == []


def test_booking_prevents_double_booking_and_is_idempotent(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    slots = client.get(f"/workspaces/{ws['id']}/availability", headers=auth(token)).json()["slots"]
    assert slots
    first_slot = slots[0]

    created = client.post(
        f"/workspaces/{ws['id']}/appointments",
        json={"starts_at": first_slot, "contact_name": "Asha", "contact_phone": "9876543210",
              "idempotency_key": "req-1"},
        headers=auth(token),
    )
    assert created.status_code == 201, created.text
    appointment = created.json()

    # the same request again (same idempotency key) → the same appointment
    again = client.post(
        f"/workspaces/{ws['id']}/appointments",
        json={"starts_at": first_slot, "contact_name": "Asha", "idempotency_key": "req-1"},
        headers=auth(token),
    )
    assert again.status_code == 201
    assert again.json()["id"] == appointment["id"]

    # a different request for the same slot → 409
    clash = client.post(
        f"/workspaces/{ws['id']}/appointments",
        json={"starts_at": first_slot, "contact_name": "Ravi"},
        headers=auth(token),
    )
    assert clash.status_code == 409

    # the database itself refuses an overlapping row
    with tenant_session(s["user"]["id"], ws["id"]) as session:
        start = datetime.fromisoformat(first_slot)
        with pytest.raises(DBAPIError):
            session.execute(
                text("insert into public.appointments "
                     "(organization_id, workspace_id, starts_at, ends_at) "
                     "values (:org, :ws, :s, :e)"),
                {"org": org["id"], "ws": ws["id"], "s": start + timedelta(minutes=15),
                 "e": start + timedelta(minutes=45)},
            )


def test_reschedule_and_cancel(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    slots = client.get(f"/workspaces/{ws['id']}/availability?limit=5", headers=auth(token)).json()["slots"]

    created = client.post(
        f"/workspaces/{ws['id']}/appointments",
        json={"starts_at": slots[0], "contact_name": "Asha"},
        headers=auth(token),
    ).json()

    moved = client.post(
        f"/appointments/{created['id']}/reschedule",
        json={"starts_at": slots[1]},
        headers=auth(token),
    )
    assert moved.status_code == 200, moved.text
    assert _same_instant(moved.json()["starts_at"], slots[1])

    # moving onto the first slot is fine now (it was freed), moving onto a booked one is not
    other = client.post(
        f"/workspaces/{ws['id']}/appointments",
        json={"starts_at": slots[2], "contact_name": "Ravi"},
        headers=auth(token),
    ).json()
    clash = client.post(
        f"/appointments/{created['id']}/reschedule",
        json={"starts_at": slots[2]},
        headers=auth(token),
    )
    assert clash.status_code == 409

    cancelled = client.post(f"/appointments/{created['id']}/cancel", headers=auth(token))
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    after_cancel = client.post(
        f"/appointments/{created['id']}/reschedule",
        json={"starts_at": slots[3]},
        headers=auth(token),
    )
    assert after_cancel.status_code == 409

    listed = client.get(f"/workspaces/{ws['id']}/appointments", headers=auth(token)).json()
    assert len(listed) == 2  # created + other (cancelled one still listed)


# ---------------------------------------------------------------------------
# Lead qualification
# ---------------------------------------------------------------------------


def test_lead_flow_qualifies_offers_slots_and_books(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    client.post(
        f"/workspaces/{ws['id']}/lead-criteria",
        json={"key": "budget", "question": "What is your budget?", "required": True, "weight": 1},
        headers=auth(token),
    )
    client.post(
        f"/workspaces/{ws['id']}/lead-criteria",
        json={"key": "timeline", "question": "When do you want to start?", "weight": 1},
        headers=auth(token),
    )

    llm_gateway.set_stub_response(_turn(
        reply="Thanks Asha! What is your budget?",
        name="Asha", phone="9876543210", intent="consultation",
        answers={"budget": "50k"}, wants_to_book=True,
    ))
    try:
        first = client.post(
            f"/workspaces/{ws['id']}/leads/message",
            json={"message": "Hi, I need a consultation", "phone": "9876543210"},
            headers=auth(token),
        )
    finally:
        llm_gateway.set_stub_response(None)

    assert first.status_code == 201, first.text
    body = first.json()
    assert body["lead"]["name"] == "Asha"
    assert body["lead"]["status"] == "qualified"
    assert body["lead"]["score"] == 50.0
    assert body["offered_slots"], "the qualifier must offer real slots"
    assert "Available appointment slots" in body["reply"]
    conversation_id = body["conversation"]["id"]

    # the lead picks one of the offered slots
    chosen = body["offered_slots"][0]
    llm_gateway.set_stub_response(_turn(reply="Great, booking that now.", selected_slot=chosen))
    try:
        second = client.post(
            f"/workspaces/{ws['id']}/leads/message",
            json={"message": "I'll take the first one", "conversation_id": conversation_id},
            headers=auth(token),
        )
    finally:
        llm_gateway.set_stub_response(None)

    assert second.status_code == 201, second.text
    booked = second.json()
    assert booked["appointment"] is not None
    assert _same_instant(booked["appointment"]["starts_at"], chosen)
    assert booked["lead"]["status"] == "booked"
    assert "booked" in booked["reply"].lower()

    appointments = client.get(f"/workspaces/{ws['id']}/appointments", headers=auth(token)).json()
    assert len(appointments) == 1
    assert appointments[0]["contact_name"] == "Asha"


def test_selected_slot_must_be_an_offered_slot(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    llm_gateway.set_stub_response(_turn(
        reply="Sure!", selected_slot="2031-01-01T10:00:00+05:30",
    ))
    try:
        r = client.post(
            f"/workspaces/{ws['id']}/leads/message",
            json={"message": "Book me for 1 Jan 2031 at 10am"},
            headers=auth(token),
        )
    finally:
        llm_gateway.set_stub_response(None)

    assert r.status_code == 201
    body = r.json()
    assert body["appointment"] is None
    assert body["offered_slots"]  # re-offered real slots instead
    assert client.get(f"/workspaces/{ws['id']}/appointments", headers=auth(token)).json() == []


def test_uncertain_turn_escalates_and_opens_ticket(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    llm_gateway.set_stub_response(_turn(reply="I'm not sure I understand.", uncertain=True))
    try:
        r = client.post(
            f"/workspaces/{ws['id']}/leads/message",
            json={"message": "asdkjhasd", "phone": "9000000001"},
            headers=auth(token),
        )
    finally:
        llm_gateway.set_stub_response(None)

    assert r.status_code == 201
    body = r.json()
    assert body["lead"]["status"] == "escalated"
    assert body["conversation"]["status"] == "escalated"

    with tenant_session(s["user"]["id"], ws["id"]) as session:
        tickets = session.execute(text("select count(*) from tickets where workspace_id = :ws"),
                                  {"ws": ws["id"]}).scalar()
    assert tickets == 1


def test_criteria_crud(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    created = client.post(
        f"/workspaces/{ws['id']}/lead-criteria",
        json={"key": "budget", "question": "What is your budget?", "required": True, "weight": 3},
        headers=auth(token),
    )
    assert created.status_code == 201
    criterion_id = created.json()["id"]

    listed = client.get(f"/workspaces/{ws['id']}/lead-criteria", headers=auth(token)).json()
    assert [c["key"] for c in listed] == ["budget"]

    deleted = client.delete(f"/lead-criteria/{criterion_id}", headers=auth(token))
    assert deleted.status_code == 204

    after = client.get(f"/workspaces/{ws['id']}/lead-criteria", headers=auth(token)).json()
    assert after[0]["active"] is False


def test_leads_and_appointments_are_tenant_isolated(client):
    a, org_a, ws_a = _setup(client)
    b = signup(client)

    llm_gateway.set_stub_response(_turn(reply="Hello!", name="Asha"))
    try:
        reply = client.post(
            f"/workspaces/{ws_a['id']}/leads/message",
            json={"message": "Hi", "phone": "9000000002"},
            headers=auth(a["access_token"]),
        ).json()
    finally:
        llm_gateway.set_stub_response(None)

    lead_id = reply["lead"]["id"]
    conv_id = reply["conversation"]["id"]

    assert client.get(f"/leads/{lead_id}", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/lead-conversations/{conv_id}", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a['id']}/leads", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a['id']}/appointments", headers=auth(b["access_token"])).status_code == 404

    with tenant_session(b["user"]["id"]) as session:
        for table in ("leads", "lead_conversations", "lead_messages", "appointments", "lead_criteria"):
            assert session.execute(text(f"select count(*) from {table}")).scalar() == 0, table
