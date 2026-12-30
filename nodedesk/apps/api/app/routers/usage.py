from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_platform import UsageOut
from ..services import usage as usage_service

router = APIRouter(tags=["usage"])


@router.get("/workspaces/{workspace_id}/usage", response_model=UsageOut)
def workspace_usage(
    workspace_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> UsageOut:
    return UsageOut(**usage_service.workspace_usage(session, str(workspace_id), days))


@router.get("/organizations/{organization_id}/usage", response_model=UsageOut)
def organization_usage(
    organization_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> UsageOut:
    # RLS filters this lookup to organisations the caller belongs to.
    found = session.execute(
        text("select 1 from public.organizations where id = :id"), {"id": str(organization_id)}
    ).first()
    if found is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return UsageOut(**usage_service.organization_usage(session, str(organization_id), days))
