from __future__ import annotations

import os
import pathlib
import subprocess
import sys

from sqlalchemy import create_engine, text

from app.services import readiness
from helpers import auth, create_org, create_workspace, signup

API_ROOT = pathlib.Path(__file__).resolve().parents[1]


def _run_migrate(url: str | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if url is not None:
        env["DATABASE_ADMIN_URL"] = url
    return subprocess.run(
        [sys.executable, "scripts/migrate.py"], cwd=API_ROOT, env=env,
        capture_output=True, text=True,
    )


def _empty_database_url() -> str:
    """Create a database with no schema at all and return its URL."""
    admin = os.environ["DATABASE_ADMIN_URL"]
    engine = create_engine(admin, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(text("drop database if exists nodedesk_empty"))
        conn.execute(text("create database nodedesk_empty"))
    engine.dispose()
    return admin.replace("/nodedesk_test?", "/nodedesk_empty?")


def test_liveness_and_readiness(client):
    live = client.get("/health")
    assert live.status_code == 200
    assert live.json()["status"] == "ok"

    ready = client.get("/health/ready")
    assert ready.status_code == 200, ready.text
    body = ready.json()
    assert body["ready"] is True
    assert body["status"] == "ready"
    checks = body["checks"]
    assert checks["database"] is True
    assert checks["schema_migrations"] is True
    assert checks["migrations"]["pending"] == []
    assert checks["migrations"]["applied"] == checks["migrations"]["expected"]
    assert checks["tables"]["missing"] == []
    assert checks["roles"]["missing"] == []
    assert checks["functions"]["missing"] == []


def test_readiness_reports_an_uninitialised_database(client):
    url = _empty_database_url()
    engine = create_engine(url)
    with engine.connect() as conn:
        report = readiness.check(conn)
    engine.dispose()

    assert report["ready"] is False
    assert report["status"] == "not_ready"
    checks = report["checks"]
    assert checks["database"] is True          # the connection works ...
    assert checks["schema_migrations"] is False  # ... the schema does not exist
    assert len(checks["migrations"]["pending"]) == checks["migrations"]["expected"]
    assert "users" in checks["tables"]["missing"]


def test_readiness_when_the_database_is_unreachable():
    class Broken:
        def execute(self, *args, **kwargs):
            raise RuntimeError("database is down")

    report = readiness.check(Broken())  # type: ignore[arg-type]
    assert report["ready"] is False
    assert report["checks"]["database"] is False


def test_migrations_are_idempotent():
    second = _run_migrate()
    assert second.returncode == 0, second.stderr
    assert "skip  0001_foundation.sql" in second.stdout
    assert "done:" in second.stdout


def test_a_failed_migration_is_not_silent():
    bad = _run_migrate("postgresql+psycopg://postgres@/does_not_exist?host=/tmp/nodedesk-test-pg")
    assert bad.returncode != 0
    assert "does_not_exist" in (bad.stderr + bad.stdout) or "error" in (bad.stderr + bad.stdout).lower()


def test_the_runtime_role_is_restricted(client):
    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.connect() as conn:
        rows = {
            r[0]: (r[1], r[2], r[3])
            for r in conn.execute(
                text("select rolname, rolsuper, rolbypassrls, rolcanlogin from pg_roles "
                     "where rolname in ('nodedesk_app', 'nodedesk_owner', 'nodedesk_definer')")
            )
        }
    engine.dispose()

    app_role = rows["nodedesk_app"]
    assert app_role[0] is False and app_role[1] is False and app_role[2] is True   # not super, no bypass, can login
    owner = rows["nodedesk_owner"]
    assert owner[0] is False and owner[1] is False and owner[2] is False
    definer = rows["nodedesk_definer"]
    assert definer[1] is True and definer[2] is False                              # bypasses RLS, cannot login


def test_signup_login_duplicate_and_invalid(client):
    s = signup(client)
    assert s["access_token"]

    dup = client.post("/auth/signup", json={
        "email": s["email"], "password": s["password"], "full_name": "Again",
    })
    assert dup.status_code == 409

    bad = client.post("/auth/login", json={"email": s["email"], "password": "wrong-password"})
    assert bad.status_code == 401

    ok = client.post("/auth/login", json={"email": s["email"], "password": s["password"]})
    assert ok.status_code == 200
    assert ok.json()["access_token"]


def test_definer_role_is_nologin_and_has_a_policy_on_every_rls_table(client):
    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.connect() as conn:
        can_login = conn.execute(
            text("select rolcanlogin from pg_roles where rolname = 'nodedesk_definer'")
        ).scalar()
        missing = conn.execute(text(
            "select count(*) from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'public' and c.relkind = 'r' and c.relrowsecurity "
            "and not exists (select 1 from pg_policies p where p.schemaname = 'public' "
            "  and p.tablename = c.relname and p.policyname = c.relname || '_definer_all')"
        )).scalar()
    engine.dispose()

    assert can_login is False          # nothing can connect as the definer role
    assert missing == 0                # every RLS table has the definer policy


def test_the_definer_role_still_reads_across_tenants(client):
    a = signup(client)
    b = signup(client)
    org_a = create_org(client, a["access_token"])
    org_b = create_org(client, b["access_token"])
    create_workspace(client, a["access_token"], org_a["id"])
    create_workspace(client, b["access_token"], org_b["id"])

    engine = create_engine(os.environ["DATABASE_ADMIN_URL"], isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(text("set role nodedesk_definer"))
        seen = conn.execute(text("select count(*) from public.workspaces")).scalar()
        conn.execute(text("reset role"))
    engine.dispose()
    assert seen >= 2                   # the SECURITY DEFINER helpers can see every tenant


def test_a_failed_migration_rolls_back_and_is_not_recorded(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("migrate_script", API_ROOT / "scripts" / "migrate.py")
    migrate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migrate)  # type: ignore[union-attr]

    (tmp_path / "0001_good.sql").write_text("create table public.migrate_good (id int);")
    (tmp_path / "0002_bad.sql").write_text(
        "create table public.migrate_bad (id int);\nselect * from public.no_such_table;"
    )
    migrate.MIGRATIONS_DIR = tmp_path

    engine = create_engine(os.environ["DATABASE_ADMIN_URL"], isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(text("drop table if exists public.migrate_good"))
        conn.execute(text("drop table if exists public.migrate_bad"))
        conn.execute(text("delete from public.schema_migrations where version like '000%_good.sql' "
                          "or version like '000%_bad.sql'"))
    engine.dispose()

    rc = migrate.apply_pending(create_engine(os.environ["DATABASE_ADMIN_URL"]), "")
    assert rc == 1

    engine = create_engine(os.environ["DATABASE_ADMIN_URL"], isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        recorded = {r[0] for r in conn.execute(text("select version from public.schema_migrations"))}
        good = conn.execute(text("select to_regclass('public.migrate_good') is not null")).scalar()
        bad = conn.execute(text("select to_regclass('public.migrate_bad') is not null")).scalar()
        conn.execute(text("drop table if exists public.migrate_good"))
        conn.execute(text("delete from public.schema_migrations where version like '000%_good.sql' "
                          "or version like '000%_bad.sql'"))
    engine.dispose()

    assert "0001_good.sql" in recorded          # the good one was applied and recorded
    assert "0002_bad.sql" not in recorded       # the bad one was not
    assert good is True
    assert bad is False                         # its CREATE TABLE rolled back with it


def test_migrations_apply_without_a_superuser_administrator():
    """The Render shape: a fresh cluster whose administrator has CREATEDB +
    CREATEROLE and no superuser. Nothing may require superuser — no BYPASSRLS
    role, no ownership surprise — and the runtime role must still connect."""
    import pgserver
    import psycopg

    pgdata = "/tmp/nodedesk-managed-test-pg"
    srv = pgserver.get_server(pgdata)
    srv.psql("drop database if exists nodedesk_managed_test;")
    srv.psql("drop role if exists managed_admin;")
    srv.psql("create role managed_admin login password 'pw' createdb createrole;")
    srv.psql("create database nodedesk_managed_test owner managed_admin;")
    # pgvector is installed by the provider; a non-superuser cannot create it
    with psycopg.connect(f"postgresql://postgres@/nodedesk_managed_test?host={pgdata}", autocommit=True) as conn:
        conn.execute("create extension if not exists vector")

    base = f"postgresql+psycopg://{{who}}@/nodedesk_managed_test?host={pgdata}"
    env = dict(os.environ)
    env["DATABASE_ADMIN_URL"] = base.format(who="managed_admin:pw")
    env["NODEDESK_APP_PASSWORD"] = "managed-app-password"
    proc = subprocess.run(
        [sys.executable, "scripts/migrate.py"], cwd=API_ROOT, env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr[-800:]
    assert "done: 15 migration file(s) present" in proc.stdout

    engine = create_engine(base.format(who="nodedesk_app:managed-app-password"))
    with engine.connect() as conn:
        bypass = conn.execute(
            text("select rolbypassrls from pg_roles where rolname = 'nodedesk_definer'")
        ).scalar()
        policies = conn.execute(
            text("select count(*) from pg_policies where policyname like '%_definer_all'")
        ).scalar()
        visible = conn.execute(text("select count(*) from public.workspaces")).scalar()
        helper = conn.execute(
            text("select count(*) from app.find_user_by_email('nobody@example.com')")
        ).scalar()
    engine.dispose()

    assert bypass is False           # no superuser was needed
    assert policies > 50             # the definer role gets policies instead
    assert visible == 0              # RLS still hides every tenant from the runtime role
    assert helper == 0               # and the SECURITY DEFINER helper still runs


def test_a_migration_may_contain_a_percent_sign(tmp_path):
    """psycopg reads % as a placeholder; the runner doubles it."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("migrate_script2", API_ROOT / "scripts" / "migrate.py")
    migrate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migrate)  # type: ignore[union-attr]

    (tmp_path / "0001_percent.sql").write_text(
        "create table public.percent_test (x text);\n"
        "insert into public.percent_test values ('a%b');\n"
        "create table public.percent_like as select * from public.percent_test where x like '%b%';"
    )
    migrate.MIGRATIONS_DIR = tmp_path

    engine = create_engine(os.environ["DATABASE_ADMIN_URL"], isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(text("drop table if exists public.percent_like"))
        conn.execute(text("drop table if exists public.percent_test"))
        conn.execute(text("delete from public.schema_migrations where version = '0001_percent.sql'"))

    assert migrate.apply_pending(create_engine(os.environ["DATABASE_ADMIN_URL"]), "") == 0

    with engine.connect() as conn:
        rows = conn.execute(text("select count(*) from public.percent_like")).scalar()
        conn.execute(text("drop table if exists public.percent_like"))
        conn.execute(text("drop table if exists public.percent_test"))
        conn.execute(text("delete from public.schema_migrations where version = '0001_percent.sql'"))
    engine.dispose()
    assert rows == 1
