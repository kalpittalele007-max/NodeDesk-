from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_platform import FactCreate, FactOut, FactProposalOut, FactVersionOut
from ..services import business_brain

router = APIRouter(tags=["business-brain"])


@router.get("/workspaces/{workspace_id}/facts", response_model=list[FactOut])
def list_facts(
    workspace_id: UUID,
    status: str | None = Query(default=None),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[FactOut]:
    return [FactOut(**r) for r in business_brain.list_facts(session, str(workspace_id), status)]


@router.post("/workspaces/{workspace_id}/facts", response_model=FactProposalOut, status_code=201)
def propose_fact(
    workspace_id: UUID,
    payload: FactCreate,
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> FactProposalOut:
    result = business_brain.propose_fact(
        session,
        organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id),
        actor_user_id=str(user.id),
        **payload.model_dump(),
    )
    return FactProposalOut(fact=FactOut(**result["fact"]), conflict=result["conflict"])


@router.post("/facts/{fact_id}/verify", response_model=FactOut)
def verify_fact(
    fact_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> FactOut:
    try:
        fact = business_brain.verify_fact(session, str(fact_id), str(user.id))
    except business_brain.FactNotFound:
        raise HTTPException(status_code=404, detail="Fact not found")
    return FactOut(**fact)


@router.get("/facts/{fact_id}/versions", response_model=list[FactVersionOut])
def list_versions(
    fact_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[FactVersionOut]:
    return [FactVersionOut(**r) for r in business_brain.list_versions(session, str(fact_id))]
