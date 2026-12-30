"""Readiness: is this database actually initialised for NodeDesk?

`select 1` only proves the connection works. This checks that the migrations
were applied: the tracking table, every migration file recorded, the essential
tables, the three database roles and the authorisation functions.
"""
from __future__ import annotations

import logging
import pathlib
import re

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger("nodedesk.api.readiness")

MIGRATIONS_DIR = pathlib.Path(__file__).resolve().parents[2] / "migrations"

REQUIRED_TABLES = [
    "organizations", "workspaces", "users", "organization_members", "workspace_members",
    "invitations", "audit_logs", "approval_requests", "approval_decisions",
    "documents", "invoices", "invoice_lines", "knowledge_documents", "knowledge_chunks",
    "leads", "appointments", "monitor_sources", "workflows", "workflow_runs",
    "subscription_plans", "workspace_entitlements", "contacts", "customers",
    "scheduled_jobs", "performance_metrics", "integration_connections",
    "encrypted_credentials", "data_retention_policies",
]

REQUIRED_ROLES = ["nodedesk_owner", "nodedesk_app", "nodedesk_definer"]

REQUIRED_FUNCTIONS = [
    "app.find_user_by_email", "app.add_workspace_member", "app.can_access_workspace",
    "app.is_org_admin", "app.current_user_id",
]

_URL_CREDENTIALS = re.compile(
    r"(?i)\b((?:postgres(?:ql)?(?:\+\w+)?|postgres)://)[^/\s@]*@"
)
_SENSITIVE_ASSIGNMENTS = re.compile(
    r"""(?i)\b(password|passwd|pwd|passphrase|token|secret|api[_-]?key|authorization|credential)"""
    r"""(\s*[=:]\s*)(?:'[^']*'|"[^"]*"|[^,\s;]+)"""
)


def _safe_diagnostics(exc: Exception) -> dict[str, str]:
    """Extract bounded PostgreSQL diagnostics without logging exception text."""
    original = getattr(exc, "orig", exc)
    diag = getattr(original, "diag", None)
    sqlstate = (
        getattr(original, "sqlstate", None)
        or getattr(original, "pgcode", None)
        or getattr(diag, "sqlstate", None)
    )
    details = {
        "error_type": type(original).__name__,
        "sqlstate": sqlstate or "unknown",
    }

    message = getattr(diag, "message_primary", None)
    if isinstance(message, str) and message:
        message = _URL_CREDENTIALS.sub(r"\1[redacted]@", message)
        message = _SENSITIVE_ASSIGNMENTS.sub(r"\1\2[redacted]", message)
        details["database_reason"] = message[:240]
    return details


def _rollback_failed_check(session: Session) -> None:
    """Reset an aborted PostgreSQL transaction so later checks can run."""
    rollback = getattr(session, "rollback", None)
    if not callable(rollback):
        return
    try:
        rollback()
    except Exception as exc:
        logger.warning(
            "database readiness rollback failed",
            extra=_safe_diagnostics(exc),
        )


def expected_migrations() -> list[str]:
    return sorted(p.name for p in MIGRATIONS_DIR.glob("*.sql"))


def check(session: Session) -> dict:
    """Return a readiness report. Never raises and never includes credentials."""
    report: dict = {"status": "not_ready", "ready": False, "checks": {}}
    checks = report["checks"]
    try:
        session.execute(text("select 1"))
        checks["database"] = True
    except Exception as exc:
        _rollback_failed_check(session)
        logger.error(
            "database readiness connection failed",
            extra=_safe_diagnostics(exc),
        )
        checks["database"] = False
        return report

    expected = expected_migrations()
    applied: list[str] = []
    try:
        applied = [
            r[0] for r in session.execute(text("select version from public.schema_migrations"))
        ]
        checks["schema_migrations"] = True
    except Exception as exc:
        _rollback_failed_check(session)
        logger.warning(
            "database readiness check failed",
            extra={"check": "schema_migrations", **_safe_diagnostics(exc)},
        )
        checks["schema_migrations"] = False

    pending = [m for m in expected if m not in set(applied)]
    checks["migrations"] = {
        "expected": len(expected),
        "applied": len(set(applied) & set(expected)),
        "pending": pending,
    }

    try:
        tables = {
            r[0] for r in session.execute(
                text("select table_name from information_schema.tables where table_schema = 'public'")
            )
        }
        checks["tables"] = {"missing": [t for t in REQUIRED_TABLES if t not in tables]}
    except Exception as exc:
        _rollback_failed_check(session)
        logger.warning(
            "database readiness check failed",
            extra={"check": "tables", **_safe_diagnostics(exc)},
        )
        checks["tables"] = {"missing": REQUIRED_TABLES}

    try:
        roles = {r[0] for r in session.execute(text("select rolname from pg_roles"))}
        checks["roles"] = {"missing": [r for r in REQUIRED_ROLES if r not in roles]}
    except Exception as exc:
        _rollback_failed_check(session)
        logger.warning(
            "database readiness check failed",
            extra={"check": "roles", **_safe_diagnostics(exc)},
        )
        checks["roles"] = {"missing": REQUIRED_ROLES}

    try:
        functions = {
            r[0] for r in session.execute(
                text(
                    "select n.nspname || '.' || p.proname from pg_proc p "
                    "join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'app'"
                )
            )
        }
        checks["functions"] = {"missing": [f for f in REQUIRED_FUNCTIONS if f not in functions]}
    except Exception as exc:
        _rollback_failed_check(session)
        logger.warning(
            "database readiness check failed",
            extra={"check": "functions", **_safe_diagnostics(exc)},
        )
        checks["functions"] = {"missing": REQUIRED_FUNCTIONS}

    ready = (
        checks.get("database") is True
        and checks.get("schema_migrations") is True
        and not pending
        and not checks["tables"]["missing"]
        and not checks["roles"]["missing"]
        and not checks["functions"]["missing"]
    )
    report["ready"] = bool(ready)
    report["status"] = "ready" if ready else "not_ready"
    return report
