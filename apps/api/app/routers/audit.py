from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..deps import get_session, get_workspace
from ..schemas_platform import AuditOut

router = APIRouter(tags=["audit"])


@router.get("/workspaces/{workspace_id}/audit-logs", response_model=list[AuditOut])
def list_audit_logs(
    workspace_id: UUID,
    limit: int = Query(default=100, ge=1, le=500),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[AuditOut]:
    rows = session.execute(
        text("select * from public.audit_logs where workspace_id = :ws order by id desc limit :limit"),
        {"ws": str(workspace_id), "limit": limit},
    ).mappings().all()
    return [AuditOut(**dict(r)) for r in rows]
