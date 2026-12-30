"""Backup: pg_dump → gzip → sha256 → a manifest row in backup_runs.

    DATABASE_ADMIN_URL=postgresql+psycopg://postgres:postgres@localhost:5432/nodedesk \
    DATABASE_URL=postgresql+psycopg://nodedesk_app:nodedesk_app@localhost:5432/nodedesk \
    BACKUP_DIR=/var/backups/nodedesk \
    python scripts/backup.py

Restore (documented in docs/PHASE-10-COMMERCIAL.md):
    gunzip -c nodedesk-YYYYMMDD-HHMMSS.sql.gz | psql "$DATABASE_ADMIN_URL"
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import os
import pathlib
import subprocess
import sys

from sqlalchemy import create_engine, text


def main() -> int:
    admin_url = os.environ.get("DATABASE_ADMIN_URL")
    runtime_url = os.environ.get("DATABASE_URL")
    if not admin_url or not runtime_url:
        print("DATABASE_ADMIN_URL and DATABASE_URL are required", file=sys.stderr)
        return 2

    out_dir = pathlib.Path(os.environ.get("BACKUP_DIR", "/tmp/nodedesk-backups"))
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    target = out_dir / f"nodedesk-{stamp}.sql.gz"

    libpq_url = admin_url.replace("postgresql+psycopg://", "postgresql://")
    # PG_DUMP lets you point at the pg_dump that matches the server version.
    pg_dump = os.environ.get("PG_DUMP", "pg_dump")
    proc = subprocess.run(
        [pg_dump, "--no-owner", "--no-privileges", libpq_url],
        capture_output=True,
    )

    engine = create_engine(runtime_url)
    if proc.returncode != 0:
        with engine.begin() as conn:
            conn.execute(
                text("insert into public.backup_runs (finished_at, status, note) "
                     "values (now(), 'failed', :note)"),
                {"note": proc.stderr.decode("utf-8", "replace")[:500]},
            )
        print("pg_dump failed:", proc.stderr.decode("utf-8", "replace")[:500], file=sys.stderr)
        return 1

    payload = gzip.compress(proc.stdout)
    target.write_bytes(payload)
    checksum = hashlib.sha256(payload).hexdigest()

    with engine.begin() as conn:
        conn.execute(
            text("insert into public.backup_runs (finished_at, status, size_bytes, checksum_sha256, location) "
                 "values (now(), 'succeeded', :size, :checksum, :location)"),
            {"size": len(payload), "checksum": checksum, "location": str(target)},
        )
    print(f"backup written: {target} ({len(payload)} bytes, sha256 {checksum[:16]}…)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
