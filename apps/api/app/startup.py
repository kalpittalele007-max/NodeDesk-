"""Startup tasks — run before the API accepts traffic."""
from __future__ import annotations

import json
import logging
import pathlib
import subprocess
import sys

logger = logging.getLogger("nodedesk.api")


def run_migrations() -> None:
    """Apply pending SQL migrations. Raises if any of them fails.

    Enabled with RUN_MIGRATIONS=1 (needs DATABASE_ADMIN_URL). It is the
    deployment path for hosts without a pre-deploy command.
    """
    api_root = pathlib.Path(__file__).resolve().parents[1]
    script = api_root / "scripts" / "migrate.py"
    proc = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
    lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    applied = sum(1 for line in lines if line.startswith("apply "))
    skipped = sum(1 for line in lines if line.startswith("skip "))
    logger.info("migrations", extra={"applied": applied, "skipped": skipped})
    if proc.returncode != 0:
        raise RuntimeError(
            "database migrations failed: " + ((proc.stderr or proc.stdout or "").strip()[-400:])
        )


def verify_schema_ready() -> None:
    """Refuse to serve traffic when the schema is not installed.

    A process that answers /health while public.users does not exist looks
    healthy and fails every signup. This raises instead.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from .config import get_settings, normalize_database_url
    from .services import readiness

    settings = get_settings()
    engine = create_engine(
        normalize_database_url(settings.database_url),
        pool_pre_ping=True,
    )
    try:
        with Session(engine) as session:
            report = readiness.check(session)
    finally:
        engine.dispose()

    if not report["ready"]:
        checks = json.dumps(report["checks"])[:600]
        logger.error("database schema is not ready", extra={"error_type": "SchemaNotReady"})
        raise RuntimeError("database schema is not ready — run scripts/migrate.py: " + checks)
    logger.info("database schema is ready")
