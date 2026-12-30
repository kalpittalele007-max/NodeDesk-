from __future__ import annotations

from helpers import auth, create_org, create_workspace, signup


def test_organization_creation_creates_owner_membership(client):
    s = signup(client)
    token = s["access_token"]

    org = create_org(client, token)
    assert org["role"] == "owner"

    me = client.get("/auth/me", headers=auth(token)).json()
    assert len(me["memberships"]) == 1
    assert me["memberships"][0]["organization_id"] == org["id"]
    assert me["memberships"][0]["role"] == "owner"

    listed = client.get("/organizations", headers=auth(token)).json()
    assert [o["id"] for o in listed] == [org["id"]]


def test_workspace_creation_and_listing(client):
    s = signup(client)
    token = s["access_token"]
    org = create_org(client, token)

    ws = create_workspace(client, token, org["id"], name="Sharma Dental")
    assert ws["organization_id"] == org["id"]
    assert ws["status"] == "active"

    listed = client.get(f"/organizations/{org['id']}/workspaces", headers=auth(token)).json()
    assert [w["id"] for w in listed] == [ws["id"]]

    one = client.get(f"/workspaces/{ws['id']}", headers=auth(token))
    assert one.status_code == 200
    assert one.json()["name"] == "Sharma Dental"


def test_owner_can_update_workspace(client):
    s = signup(client)
    token = s["access_token"]
    org = create_org(client, token)
    ws = create_workspace(client, token, org["id"])

    r = client.patch(f"/workspaces/{ws['id']}", json={"name": "Renamed", "status": "paused"},
                     headers=auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Renamed"
    assert r.json()["status"] == "paused"


def test_workspace_member_permissions(client):
    owner = signup(client)
    owner_token = owner["access_token"]
    org = create_org(client, owner_token)
    ws = create_workspace(client, owner_token, org["id"])

    colleague = signup(client)
    colleague_token = colleague["access_token"]

    # Owner adds the colleague as a viewer.
    added = client.post(
        f"/workspaces/{ws['id']}/members",
        json={"email": colleague["email"], "role": "viewer"},
        headers=auth(owner_token),
    )
    assert added.status_code == 201, added.text

    # The viewer can read the workspace and its members...
    assert client.get(f"/workspaces/{ws['id']}", headers=auth(colleague_token)).status_code == 200
    members = client.get(f"/workspaces/{ws['id']}/members", headers=auth(colleague_token)).json()
    assert {m["email"] for m in members} == {owner["email"], colleague["email"]}

    # ...but cannot edit it, and cannot add members.
    denied = client.patch(f"/workspaces/{ws['id']}", json={"name": "Hijacked"}, headers=auth(colleague_token))
    assert denied.status_code == 403
    denied_add = client.post(
        f"/workspaces/{ws['id']}/members",
        json={"email": colleague["email"], "role": "manager"},
        headers=auth(colleague_token),
    )
    assert denied_add.status_code == 403


def test_audit_log_records_workspace_creation(client):
    from sqlalchemy import create_engine, text
    import os

    s = signup(client)
    token = s["access_token"]
    org = create_org(client, token)
    ws = create_workspace(client, token, org["id"])

    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.begin() as conn:
        conn.execute(text("select set_config('app.current_user_id', :u, true)"), {"u": s["user"]["id"]})
        actions = [r[0] for r in conn.execute(text("select action from audit_logs order by id"))]
    assert "organization.created" in actions
    assert "workspace.created" in actions
