"""Exception intelligence: one place every module reports operational problems.

Exceptions are de-duplicated: the same (workspace, category, title) that is
still open bumps occurrence_count instead of creating noise. Every exception
must carry a plain-language explanation and a suggested resolution.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from .audit import write_audit

SEVERITIES = ("low", "medium", "high", "critical")
STATUSES = ("open", "acknowledged", "resolved", "dismissed")


class ExceptionError(Exception):
    pass


class ExceptionNotFound(ExceptionError):
    pass


def raise_exception(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    category: str,
    title: str,
    explanation: str,
    severity: str = "medium",
    suggested_resolution: str | None = None,
    impact_score: float | None = None,
    confidence: float | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict:
    if severity not in SEVERITIES:
        raise ExceptionError(f"unknown severity {severity!r}")

    existing = session.execute(
        text(
            "select * from public.exceptions "
            "where workspace_id = :ws and category = :cat and title = :title and status = 'open' "
            "limit 1"
        ),
        {"ws": str(workspace_id), "cat": category, "title": title},
    ).mappings().first()

    if existing is not None:
        row = session.execute(
            text(
                "update public.exceptions "
                "set occurrence_count = occurrence_count + 1, last_seen_at = now(), "
                "    severity = :severity, explanation = :explanation "
                "where id = :id returning *"
            ),
            {"severity": severity, "explanation": explanation, "id": existing["id"]},
        ).mappings().one()
        return dict(row)

    row = session.execute(
        text(
            "insert into public.exceptions "
            "(organization_id, workspace_id, category, severity, title, explanation, suggested_resolution, "
            " impact_score, confidence, metadata) "
            "values (:org, :ws, :cat, :severity, :title, :explanation, :resolution, :impact, :confidence, "
            " cast(:meta as jsonb)) returning *"
        ),
        {
            "org": str(organization_id),
            "ws": str(workspace_id),
            "cat": category,
            "severity": severity,
            "title": title,
            "explanation": explanation,
            "resolution": suggested_resolution,
            "impact": impact_score,
            "confidence": confidence,
            "meta": json.dumps(metadata or {}),
        },
    ).mappings().one()

    write_audit(
        session,
        organization_id=organization_id,
        workspace_id=workspace_id,
        action="exception.raised",
        entity_type="exception",
        entity_id=row["id"],
        metadata={"category": category, "severity": severity, "title": title},
    )
    return dict(row)


def list_exceptions(session: Session, workspace_id: str, status: str | None = None,
                    limit: int = 100) -> list[dict]:
    if status:
        rows = session.execute(
            text(
                "select * from public.exceptions where workspace_id = :ws and status = :status "
                "order by last_seen_at desc limit :limit"
            ),
            {"ws": str(workspace_id), "status": status, "limit": limit},
        ).mappings().all()
    else:
        rows = session.execute(
            text(
                "select * from public.exceptions where workspace_id = :ws "
                "order by last_seen_at desc limit :limit"
            ),
            {"ws": str(workspace_id), "limit": limit},
        ).mappings().all()
    return [dict(r) for r in rows]


def set_status(session: Session, exception_id: str, status: str,
               actor_user_id: str | None = None) -> dict:
    if status not in STATUSES:
        raise ExceptionError(f"unknown status {status!r}")
    row = session.execute(
        text("update public.exceptions set status = :s where id = :id returning *"),
        {"s": status, "id": str(exception_id)},
    ).mappings().first()
    if row is None:
        raise ExceptionNotFound("exception not found")
    write_audit(
        session,
        organization_id=row["organization_id"],
        workspace_id=row["workspace_id"],
        actor_user_id=actor_user_id,
        action=f"exception.{status}",
        entity_type="exception",
        entity_id=exception_id,
    )
    return dict(row)
