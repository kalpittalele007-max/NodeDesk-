from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..deps import get_session

router = APIRouter(tags=["health"])


@router.get("/health")
def health(session: Session = Depends(get_session)) -> dict:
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
