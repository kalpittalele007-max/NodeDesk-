from __future__ import annotations

import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas import WorkspaceMemberAdd, WorkspaceMemberOut, WorkspaceOut, WorkspaceUpdate

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


@router.get("/{workspace_id}", response_model=WorkspaceOut)
def read_workspace(workspace: dict = Depends(get_workspace)) -> WorkspaceOut:
    return WorkspaceOut(**workspace)


@router.patch("/{workspace_id}", response_model=WorkspaceOut)
def update_workspace(
    workspace_id: UUID,
    payload: WorkspaceUpdate,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
    workspace: dict = Depends(get_workspace),
) -> WorkspaceOut:
    result = session.execute(
        text(
            "update public.workspaces "
            "set name = coalesce(:name, name), status = coalesce(:status, status), updated_at = now() "
            "where id = :id returning *"
        ),
        {"id": str(workspace_id), "name": payload.name, "status": payload.status},
    ).mappings().first()
    if result is None:
        # Visible (member) but not editable: the UPDATE policy requires an org admin.
        raise HTTPException(status_code=403, detail="You do not have permission to change this workspace")

    session.execute(
        text(
            "insert into public.audit_logs (organization_id, workspace_id, actor_user_id, action, "
            "entity_type, entity_id, metadata) "
            "values (:org, :ws, :actor, 'workspace.updated', 'workspace', :ws, cast(:meta as jsonb))"
        ),
        {
            "org": str(workspace["organization_id"]),
            "ws": str(workspace_id),
            "actor": str(user.id),
            "meta": json.dumps({"name": payload.name, "status": payload.status}),
        },
    )
    return WorkspaceOut(**dict(result))


@router.get("/{workspace_id}/members", response_model=list[WorkspaceMemberOut])
def list_members(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[WorkspaceMemberOut]:
    rows = session.execute(
        text("select * from app.list_workspace_members(:ws)"), {"ws": str(workspace_id)}
    ).mappings().all()
    return [WorkspaceMemberOut(**dict(r)) for r in rows]


@router.post("/{workspace_id}/members", response_model=WorkspaceMemberOut, status_code=201)
def add_member(
    workspace_id: UUID,
    payload: WorkspaceMemberAdd,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> WorkspaceMemberOut:
    row = session.execute(
        text("select * from app.add_workspace_member(:ws, :email, :role)"),
        {"ws": str(workspace_id), "email": str(payload.email).lower(), "role": payload.role},
    ).mappings().first()
    return WorkspaceMemberOut(
        id=row["id"], workspace_id=row["workspace_id"], user_id=row["user_id"],
        role=row["role"], email=str(payload.email).lower(),
    )
