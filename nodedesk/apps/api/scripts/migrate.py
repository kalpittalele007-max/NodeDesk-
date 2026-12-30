"""Apply SQL migrations in order, recording each one in schema_migrations.

Run with the bootstrap/superuser connection (DATABASE_ADMIN_URL). Never run
this with the runtime role: the runtime role has no DDL rights.
"""
from __future__ import annotations

import os
import pathlib
import sys

from sqlalchemy import create_engine, text

MIGRATIONS_DIR = pathlib.Path(__file__).resolve().parents[1] / "migrations"


def main() -> int:
    admin_url = os.environ.get("DATABASE_ADMIN_URL")
    if not admin_url:
        print("DATABASE_ADMIN_URL is not set; refusing to migrate.", file=sys.stderr)
        return 2

    # The runtime role's password: set NODEDESK_APP_PASSWORD in production.
    # When it is set it is passed to the SQL as the session setting
    # nodedesk.app_password (0001 creates the role with it, 0013 rotates it).
    app_password = os.environ.get("NODEDESK_APP_PASSWORD") or ""

    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with engine.begin() as conn:
        conn.execute(text(
            "create table if not exists public.schema_migrations ("
            " version text primary key,"
            " applied_at timestamptz not null default now())"
        ))

    applied = set()
    with engine.connect() as conn:
        applied = {row[0] for row in conn.execute(text("select version from public.schema_migrations"))}

    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    for path in files:
        version = path.name
        if version in applied:
            print(f"skip  {version}")
            continue
        sql = path.read_text()
        with engine.begin() as conn:
            if app_password:
                conn.execute(text("select set_config('nodedesk.app_password', :p, false)"),
                             {"p": app_password})
            conn.exec_driver_sql(sql)
            conn.execute(text("insert into public.schema_migrations (version) values (:v)"), {"v": version})
        print(f"apply {version}")

    print(f"done: {len(files)} migration file(s) present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
