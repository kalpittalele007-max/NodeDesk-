from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..deps import get_session
from ..services import readiness

router = APIRouter(tags=["health"])


@router.get("/health")
def health(session: Session = Depends(get_session)) -> dict:
    """Liveness: the process is up and the database answers."""
    db_ok = False
    try:
        session.execute(text("select 1"))
        db_ok = True
    except Exception:  # pragma: no cover - reported through the payload
        db_ok = False
    settings = get_settings()
    return {
        "status": "ok" if db_ok else "degraded",
        "service": settings.app_name,
        "version": settings.api_version,
        "environment": settings.environment,
        "database": "ok" if db_ok else "unavailable",
    }


@router.get("/health/ready")
def health_ready(response: Response, session: Session = Depends(get_session)) -> dict:
    """Readiness: the schema is installed, not just the connection open.

    200 when every migration is applied and the tables, roles and functions
    exist; 503 with the report when something is missing.
    """
    report = readiness.check(session)
    response.status_code = 200 if report["ready"] else 503
    return report
