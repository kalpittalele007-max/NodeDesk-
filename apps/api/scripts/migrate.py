"""Apply SQL migrations in order, recording each one in schema_migrations.

Run with the bootstrap connection (DATABASE_ADMIN_URL) — a superuser locally,
or the database administrator on a managed host. Never run this with the
runtime role: it has no DDL rights.

Safety properties:
  * an advisory lock serialises concurrent runs (a second deploy or a manual
    run waits instead of racing);
  * each migration runs in ONE transaction with its schema_migrations row, so
    a failure rolls the whole file back and nothing is recorded as applied;
  * a failed migration stops the run with a non-zero exit code — the caller
    (scripts/entrypoint.sh or the app's startup hook) then refuses to serve.
"""
from __future__ import annotations

import os
import pathlib
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

MIGRATIONS_DIR = pathlib.Path(__file__).resolve().parents[1] / "migrations"
LOCK_NAME = "nodedesk_migrations"


def apply_pending(engine, app_password: str) -> int:
    with engine.begin() as conn:
        conn.execute(text(
            "create table if not exists public.schema_migrations ("
            " version text primary key,"
            " applied_at timestamptz not null default now())"
        ))

    with engine.connect() as conn:
        applied = {row[0] for row in conn.execute(text("select version from public.schema_migrations"))}

    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    for path in files:
        version = path.name
        if version in applied:
            print(f"skip  {version}")
            continue
        sql = path.read_text()
        try:
            with engine.begin() as conn:
                if app_password:
                    # The runtime role's password travels as a session setting
                    # (0001 creates the role with it, 0013 rotates it).
                    conn.execute(text("select set_config('nodedesk.app_password', :p, false)"),
                                 {"p": app_password})
                # psycopg treats % as a placeholder even with no parameters:
                # double it so a migration may use LIKE '%x%' or format().
                conn.exec_driver_sql(sql.replace("%", "%%"))
                conn.execute(text("insert into public.schema_migrations (version) values (:v)"),
                             {"v": version})
        except Exception as exc:  # noqa: BLE001 - reported, never swallowed
            print(f"FAILED {version}: {exc}", file=sys.stderr)
            print("no further migrations were applied", file=sys.stderr)
            return 1
        print(f"apply {version}")

    print(f"done: {len(files)} migration file(s) present")
    return 0


def main() -> int:
    admin_url = os.environ.get("DATABASE_ADMIN_URL")
    if not admin_url:
        print("DATABASE_ADMIN_URL is not set; refusing to migrate.", file=sys.stderr)
        return 2

    # The runtime role's password: set NODEDESK_APP_PASSWORD in production.
    app_password = os.environ.get("NODEDESK_APP_PASSWORD") or ""

    database_url = make_url(admin_url)
    if database_url.drivername in {"postgres", "postgresql"}:
        database_url = database_url.set(drivername="postgresql+psycopg")
    elif database_url.drivername != "postgresql+psycopg":
        print("DATABASE_ADMIN_URL must use PostgreSQL with psycopg 3.", file=sys.stderr)
        return 2
    engine = create_engine(database_url)

    # Only one migration run at a time. The lock is session-scoped: it is held
    # on this connection until the run ends (or the process dies).
    with engine.connect() as lock_conn:
        lock_conn.execute(text("select pg_advisory_lock(hashtext(:name))"), {"name": LOCK_NAME})
        lock_conn.commit()
        try:
            return apply_pending(engine, app_password)
        finally:
            try:
                lock_conn.execute(text("select pg_advisory_unlock(hashtext(:name))"), {"name": LOCK_NAME})
                lock_conn.commit()
            except Exception:  # the connection may already be gone
                pass


if __name__ == "__main__":
    raise SystemExit(main())
