from __future__ import annotations

import json
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session
from ..schemas import OrganizationCreate, OrganizationOut, WorkspaceCreate, WorkspaceOut

router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.post("", response_model=OrganizationOut, status_code=201)
def create_organization(
    payload: OrganizationCreate,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> OrganizationOut:
    row = session.execute(
        text("select * from app.create_organization(:name, :slug)"),
        {"name": payload.name, "slug": payload.slug},
    ).mappings().first()
    return OrganizationOut(
        id=row["id"], name=row["name"], slug=row["slug"], role="owner", created_at=row["created_at"]
    )


@router.get("", response_model=list[OrganizationOut])
def list_organizations(
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[OrganizationOut]:
    rows = session.execute(
        text(
            "select o.id, o.name, o.slug, o.created_at, m.role "
            "from public.organizations o "
            "join public.organization_members m on m.organization_id = o.id and m.user_id = :uid "
            "order by o.created_at"
        ),
        {"uid": str(user.id)},
    ).mappings().all()
    return [OrganizationOut(**dict(r)) for r in rows]


def _require_org(session: Session, org_id: UUID) -> None:
    found = session.execute(
        text("select 1 from public.organizations where id = :id"), {"id": str(org_id)}
    ).first()
    if found is None:
        raise HTTPException(status_code=404, detail="Organization not found")


@router.get("/{org_id}/workspaces", response_model=list[WorkspaceOut])
def list_workspaces(
    org_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[WorkspaceOut]:
    _require_org(session, org_id)
    rows = session.execute(
        text("select * from public.workspaces where organization_id = :org order by created_at"),
        {"org": str(org_id)},
    ).mappings().all()
    return [WorkspaceOut(**dict(r)) for r in rows]


@router.post("/{org_id}/workspaces", response_model=WorkspaceOut, status_code=201)
def create_workspace(
    org_id: UUID,
    payload: WorkspaceCreate,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> WorkspaceOut:
    _require_org(session, org_id)

    from ..services import commercial

    try:
        commercial.check_workspace_limit(session, str(org_id))
    except commercial.UsageLimitExceeded as exc:
        raise HTTPException(status_code=402, detail=str(exc))

    # The INSERT policy on workspaces requires app.is_org_admin(organization_id).
    # A non-admin gets an RLS violation (SQLSTATE 42501), mapped to 403 by the
    # application error handler.
    #
    # Note: no INSERT ... RETURNING here. The RETURNING clause is filtered by the
    # SELECT policy, and a policy subquery cannot see the row this statement is
    # still inserting. Insert, then read the row back in its own statement.
    workspace_id = uuid4()
    session.execute(
        text(
            "insert into public.workspaces (id, organization_id, name, slug, kind) "
            "values (:id, :org, :name, :slug, :kind)"
        ),
        {"id": str(workspace_id), "org": str(org_id), "name": payload.name,
         "slug": payload.slug, "kind": payload.kind},
    )
    row = session.execute(
        text("select * from public.workspaces where id = :id"), {"id": str(workspace_id)}
    ).mappings().one()
    # The creator also becomes the workspace's manager, so the member list shows
    # who is responsible for the workspace rather than only invited colleagues.
    session.execute(
        text(
            "insert into public.workspace_members (organization_id, workspace_id, user_id, role) "
            "values (:org, :ws, :user, 'manager')"
        ),
        {"org": str(org_id), "ws": str(workspace_id), "user": str(user.id)},
    )
    session.execute(
        text(
            "insert into public.audit_logs (organization_id, workspace_id, actor_user_id, action, "
            "entity_type, entity_id, metadata) "
            "values (:org, :ws, :actor, 'workspace.created', 'workspace', :ws, cast(:meta as jsonb))"
        ),
        {
            "org": str(org_id),
            "ws": str(row["id"]),
            "actor": str(user.id),
            "meta": json.dumps({"name": payload.name, "kind": payload.kind}),
        },
    )
    return WorkspaceOut(**dict(row))
