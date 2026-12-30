from __future__ import annotations

from app.services import approvals as approvals_service
from helpers import auth, create_org, create_workspace, signup, tenant_session


def _setup(client):
    owner = signup(client)
    org = create_org(client, owner["access_token"])
    ws = create_workspace(client, owner["access_token"], org["id"])
    return owner, org, ws


def _create_request(client, token, ws_id):
    r = client.post(
        f"/workspaces/{ws_id}/approvals",
        json={
            "module": "invoice",
            "title": "Send payment reminder for INV-1042",
            "summary": "Invoice total does not match the line items.",
            "proposed_action": {"action": "send_email", "to": "vendor@example.com"},
            "validation": [{"check": "arithmetic", "ok": False}],
            "risk_level": "high",
            "priority": "high",
        },
        headers=auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_create_and_list_approval(client):
    owner, org, ws = _setup(client)
    req = _create_request(client, owner["access_token"], ws["id"])
    assert req["status"] == "needs_approval"

    listed = client.get(f"/workspaces/{ws['id']}/approvals", headers=auth(owner["access_token"])).json()
    assert [r["id"] for r in listed] == [req["id"]]

    filtered = client.get(
        f"/workspaces/{ws['id']}/approvals?status=approved", headers=auth(owner["access_token"])
    ).json()
    assert filtered == []


def test_owner_can_approve_and_execution_is_recorded_separately(client):
    owner, org, ws = _setup(client)
    req = _create_request(client, owner["access_token"], ws["id"])

    approved = client.post(
        f"/approvals/{req['id']}/decisions",
        json={"decision": "approve", "note": "looks right"},
        headers=auth(owner["access_token"]),
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    # Approving did not execute anything.
    with tenant_session(owner["user"]["id"], ws["id"]) as session:
        executed = approvals_service.record_execution(
            session, request_id=req["id"], status="succeeded", result={"sent": True}
        )
        assert executed["status"] == "executed"


def test_cannot_decide_an_already_rejected_request(client):
    owner, org, ws = _setup(client)
    req = _create_request(client, owner["access_token"], ws["id"])

    rejected = client.post(
        f"/approvals/{req['id']}/decisions",
        json={"decision": "reject"},
        headers=auth(owner["access_token"]),
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    again = client.post(
        f"/approvals/{req['id']}/decisions",
        json={"decision": "approve"},
        headers=auth(owner["access_token"]),
    )
    assert again.status_code == 409


def test_viewer_cannot_approve(client):
    owner, org, ws = _setup(client)
    req = _create_request(client, owner["access_token"], ws["id"])

    viewer = signup(client)
    added = client.post(
        f"/workspaces/{ws['id']}/members",
        json={"email": viewer["email"], "role": "viewer"},
        headers=auth(owner["access_token"]),
    )
    assert added.status_code == 201

    # Viewer can see the queue...
    assert client.get(f"/workspaces/{ws['id']}/approvals", headers=auth(viewer["access_token"])).status_code == 200
    # ...but cannot decide it.
    denied = client.post(
        f"/approvals/{req['id']}/decisions",
        json={"decision": "approve"},
        headers=auth(viewer["access_token"]),
    )
    assert denied.status_code == 403


def test_other_tenant_cannot_see_or_decide(client):
    owner, org, ws = _setup(client)
    req = _create_request(client, owner["access_token"], ws["id"])

    stranger = signup(client)
    assert client.get(f"/approvals/{req['id']}", headers=auth(stranger["access_token"])).status_code == 404
    assert client.post(
        f"/approvals/{req['id']}/decisions",
        json={"decision": "approve"},
        headers=auth(stranger["access_token"]),
    ).status_code == 404
