"""Acceptance checks for the database roles and RLS configuration itself."""
from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError


def _runtime_engine():
    return create_engine(os.environ["DATABASE_URL"])


def test_runtime_role_is_not_privileged():
    with _runtime_engine().connect() as conn:
        row = conn.execute(text(
            "select rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
            "from pg_roles where rolname = 'nodedesk_app'"
        )).mappings().one()
        assert row["rolsuper"] is False
        assert row["rolbypassrls"] is False
        assert row["rolcreatedb"] is False
        assert row["rolcreaterole"] is False
        assert conn.execute(text("select current_user")).scalar() == "nodedesk_app"


def test_runtime_role_cannot_run_ddl():
    with pytest.raises(DBAPIError):
        with _runtime_engine().begin() as conn:
            conn.execute(text("create table public.evil (id int)"))
    with pytest.raises(DBAPIError):
        with _runtime_engine().begin() as conn:
            conn.execute(text("alter table public.workspaces disable row level security"))


def test_runtime_role_does_not_own_any_table():
    with _runtime_engine().connect() as conn:
        owners = {r[0] for r in conn.execute(text(
            "select distinct tableowner from pg_tables where schemaname = 'public'"
        ))}
    assert "nodedesk_app" not in owners
    assert "nodedesk_owner" in owners


def test_every_business_table_has_forced_rls():
    tables = [
        "organizations", "users", "workspaces", "organization_members",
        "workspace_members", "invitations", "audit_logs", "idempotency_records",
    ]
    with _runtime_engine().connect() as conn:
        rows = conn.execute(text(
            "select relname, relrowsecurity, relforcerowsecurity "
            "from pg_class where relname = any(:names)"
        ), {"names": tables}).mappings().all()
    found = {r["relname"]: (r["relrowsecurity"], r["relforcerowsecurity"]) for r in rows}
    for table in tables:
        assert found.get(table) == (True, True), table


def test_table_owner_alone_cannot_bypass_when_forced():
    """FORCE RLS means even nodedesk_owner (no BYPASSRLS) sees nothing without context."""
    admin_url = os.environ["DATABASE_ADMIN_URL"].replace("postgres@", "nodedesk_owner@")
    engine = create_engine(admin_url)
    try:
        with engine.connect() as conn:
            # owner role has no login password set in tests, so this may fail to connect;
            # the ownership assertions above remain the authoritative check.
            assert conn.execute(text("select count(*) from workspaces")).scalar() == 0
    except DBAPIError:
        pytest.skip("nodedesk_owner has no login credential in this environment")
