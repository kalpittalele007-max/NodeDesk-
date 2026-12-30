from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_platform import ExceptionCreate, ExceptionOut, ExceptionStatusIn
from ..services import exceptions as exceptions_service

router = APIRouter(tags=["exceptions"])


@router.get("/workspaces/{workspace_id}/exceptions", response_model=list[ExceptionOut])
def list_exceptions(
    workspace_id: UUID,
    status: str | None = Query(default=None),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[ExceptionOut]:
    return [ExceptionOut(**r) for r in exceptions_service.list_exceptions(session, str(workspace_id), status)]


@router.post("/workspaces/{workspace_id}/exceptions", response_model=ExceptionOut, status_code=201)
def create_exception(
    workspace_id: UUID,
    payload: ExceptionCreate,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> ExceptionOut:
    try:
        row = exceptions_service.raise_exception(
            session,
            organization_id=str(workspace["organization_id"]),
            workspace_id=str(workspace_id),
            **payload.model_dump(),
        )
    except exceptions_service.ExceptionError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return ExceptionOut(**row)


@router.post("/exceptions/{exception_id}/status", response_model=ExceptionOut)
def set_status(
    exception_id: UUID,
    payload: ExceptionStatusIn,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ExceptionOut:
    try:
        row = exceptions_service.set_status(session, str(exception_id), payload.status, str(user.id))
    except exceptions_service.ExceptionNotFound:
        raise HTTPException(status_code=404, detail="Exception not found")
    except exceptions_service.ExceptionError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return ExceptionOut(**row)
