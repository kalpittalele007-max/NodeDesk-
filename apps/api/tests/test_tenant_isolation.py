"""Negative cross-tenant tests: these are the acceptance criteria that matter.

Every query below runs on the *runtime* connection (nodedesk_app), never on a
superuser or table-owner connection.
"""
from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from helpers import auth, create_org, create_workspace, signup


@pytest.fixture(scope="module")
def two_tenants(client):
    a = signup(client)
    b = signup(client)
    org_a = create_org(client, a["access_token"], name="Agency A")
    org_b = create_org(client, b["access_token"], name="Agency B")
    ws_a = create_workspace(client, a["access_token"], org_a["id"], name="Client A1")
    ws_b = create_workspace(client, b["access_token"], org_b["id"], name="Client B1")
    return {"a": a, "b": b, "org_a": org_a, "org_b": org_b, "ws_a": ws_a, "ws_b": ws_b}


def _engine():
    return create_engine(os.environ["DATABASE_URL"])


def _as(conn, user_id: str) -> None:
    conn.execute(text("select set_config('app.current_user_id', :u, true)"), {"u": user_id})


def test_api_hides_other_tenants_workspace(client, two_tenants):
    a = two_tenants["a"]
    ws_b = two_tenants["ws_b"]
    org_b = two_tenants["org_b"]

    assert client.get(f"/workspaces/{ws_b['id']}", headers=auth(a["access_token"])).status_code == 404
    assert client.get(
        f"/organizations/{org_b['id']}/workspaces", headers=auth(a["access_token"])
    ).status_code == 404
    orgs = client.get("/organizations", headers=auth(a["access_token"])).json()
    assert [o["id"] for o in orgs] == [two_tenants["org_a"]["id"]]


def test_api_cannot_edit_other_tenants_workspace(client, two_tenants):
    a = two_tenants["a"]
    ws_b = two_tenants["ws_b"]
    r = client.patch(f"/workspaces/{ws_b['id']}", json={"name": "Hijacked"}, headers=auth(a["access_token"]))
    assert r.status_code == 404


def test_rls_blocks_cross_tenant_reads(two_tenants):
    a = two_tenants["a"]
    b = two_tenants["b"]
    engine = _engine()

    with engine.begin() as conn:
        _as(conn, a["user"]["id"])
        assert conn.execute(text("select count(*) from workspaces where id = :w"),
                            {"w": two_tenants["ws_b"]["id"]}).scalar() == 0
        assert conn.execute(text("select count(*) from organizations where id = :o"),
                            {"o": two_tenants["org_b"]["id"]}).scalar() == 0
        assert conn.execute(text("select count(*) from users where id = :u"),
                            {"u": b["user"]["id"]}).scalar() == 0
        assert conn.execute(text("select count(*) from audit_logs where organization_id = :o"),
                            {"o": two_tenants["org_b"]["id"]}).scalar() == 0
        # And the tenant does still see its own rows.
        assert conn.execute(text("select count(*) from workspaces where id = :w"),
                            {"w": two_tenants["ws_a"]["id"]}).scalar() == 1


def test_no_tenant_context_means_no_rows(two_tenants):
    engine = _engine()
    with engine.begin() as conn:
        for table in ("organizations", "workspaces", "organization_members",
                      "workspace_members", "audit_logs", "users"):
            assert conn.execute(text(f"select count(*) from {table}")).scalar() == 0, table


def test_rls_blocks_cross_tenant_writes(two_tenants):
    a = two_tenants["a"]
    engine = _engine()

    # UPDATE on another tenant's row touches zero rows.
    with engine.begin() as conn:
        _as(conn, a["user"]["id"])
        result = conn.execute(
            text("update workspaces set name = 'hacked' where id = :w"),
            {"w": two_tenants["ws_b"]["id"]},
        )
        assert result.rowcount == 0

    # INSERT into another tenant's organization is refused outright (SQLSTATE 42501).
    with pytest.raises(DBAPIError) as excinfo:
        with engine.begin() as conn:
            _as(conn, a["user"]["id"])
            conn.execute(
                text("insert into workspaces (organization_id, name, slug) values (:o, 'Sneaky', 'sneaky')"),
                {"o": two_tenants["org_b"]["id"]},
            )
    assert getattr(excinfo.value.orig, "sqlstate", None) == "42501"


def test_audit_log_is_append_only_for_runtime_role(two_tenants):
    a = two_tenants["a"]
    engine = _engine()
    with engine.begin() as conn:
        _as(conn, a["user"]["id"])
        # No UPDATE/DELETE policy exists, so both statements affect zero rows.
        upd = conn.execute(text("update audit_logs set action = 'tampered'"))
        dele = conn.execute(text("delete from audit_logs"))
        assert upd.rowcount == 0
        assert dele.rowcount == 0
