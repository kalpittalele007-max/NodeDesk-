from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_workflows import (
    CloneIn,
    RunDetailOut,
    RunIn,
    RunOut,
    SimulationOut,
    SimulationRequest,
    TemplateOut,
    WorkflowDetailOut,
    WorkflowFromDescriptionIn,
    WorkflowOut,
)
from ..services import workflows as workflows_service

router = APIRouter(tags=["workflows"])


def _workflow_out(row: dict) -> WorkflowOut:
    return WorkflowOut(**{k: row.get(k) for k in WorkflowOut.model_fields if k in row})


# ---------------------------------------------------------------------------
# Natural-language builder
# ---------------------------------------------------------------------------


@router.post("/workspaces/{workspace_id}/workflows/from-description", response_model=WorkflowDetailOut, status_code=201)
def workflow_from_description(
    workspace_id: UUID,
    payload: WorkflowFromDescriptionIn,
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> WorkflowDetailOut:
    try:
        row = workflows_service.propose_workflow(
            session,
            organization_id=str(workspace["organization_id"]),
            workspace_id=str(workspace_id),
            description=payload.description,
            actor_user_id=str(user.id),
        )
    except workflows_service.WorkflowError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return WorkflowDetailOut(**row)


@router.get("/workspaces/{workspace_id}/workflows", response_model=list[WorkflowOut])
def list_workflows(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[WorkflowOut]:
    return [_workflow_out(w) for w in workflows_service.list_workflows(session, str(workspace_id))]


@router.get("/workflows/{workflow_id}", response_model=WorkflowDetailOut)
def get_workflow(
    workflow_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> WorkflowDetailOut:
    row = workflows_service.get_workflow(session, str(workflow_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return WorkflowDetailOut(**row)


# ---------------------------------------------------------------------------
# Simulator (never touches production)
# ---------------------------------------------------------------------------


@router.post("/workflows/{workflow_id}/simulate", response_model=list[SimulationOut])
def simulate_workflow(
    workflow_id: UUID,
    payload: SimulationRequest | None = None,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[SimulationOut]:
    try:
        rows = workflows_service.simulate_workflow(
            session, str(workflow_id), scenarios=(payload.scenarios if payload else None)
        )
    except workflows_service.WorkflowNotFound:
        raise HTTPException(status_code=404, detail="Workflow not found")
    except workflows_service.WorkflowError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return [SimulationOut(**r) for r in rows]


@router.get("/workflows/{workflow_id}/simulations", response_model=list[SimulationOut])
def list_simulations(
    workflow_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[SimulationOut]:
    if workflows_service.get_workflow(session, str(workflow_id)) is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return [SimulationOut(**r) for r in workflows_service.list_simulations(session, str(workflow_id))]


# ---------------------------------------------------------------------------
# Activation (through the approval queue) and pause/resume
# ---------------------------------------------------------------------------


@router.post("/workflows/{workflow_id}/request-activation", response_model=WorkflowOut)
def request_activation(
    workflow_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> WorkflowOut:
    try:
        row = workflows_service.request_activation(session, str(workflow_id), actor_user_id=str(user.id))
    except workflows_service.WorkflowNotFound:
        raise HTTPException(status_code=404, detail="Workflow not found")
    except workflows_service.WorkflowError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return _workflow_out(row)


@router.post("/workflows/{workflow_id}/pause", response_model=WorkflowOut)
def pause_workflow(
    workflow_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> WorkflowOut:
    workflow = workflows_service.get_workflow(session, str(workflow_id))
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if workflow["status"] != "active":
        raise HTTPException(status_code=409, detail="only an active workflow can be paused")
    return _workflow_out(workflows_service.set_status(session, str(workflow_id), "paused") or workflow)


@router.post("/workflows/{workflow_id}/resume", response_model=WorkflowOut)
def resume_workflow(
    workflow_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> WorkflowOut:
    workflow = workflows_service.get_workflow(session, str(workflow_id))
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if workflow["status"] != "paused":
        raise HTTPException(status_code=409, detail="only a paused workflow can be resumed")
    return _workflow_out(workflows_service.set_status(session, str(workflow_id), "active") or workflow)


# ---------------------------------------------------------------------------
# Runs and replay
# ---------------------------------------------------------------------------


@router.post("/workflows/{workflow_id}/runs", response_model=RunDetailOut, status_code=201)
def record_run(
    workflow_id: UUID,
    payload: RunIn,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> RunDetailOut:
    try:
        run = workflows_service.record_run(
            session, str(workflow_id), input_data=payload.input, actor_user_id=str(user.id)
        )
    except workflows_service.WorkflowNotFound:
        raise HTTPException(status_code=404, detail="Workflow not found")
    except workflows_service.WorkflowError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return RunDetailOut(**run)


@router.get("/workflows/{workflow_id}/runs", response_model=list[RunOut])
def list_runs(
    workflow_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[RunOut]:
    if workflows_service.get_workflow(session, str(workflow_id)) is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return [RunOut(**r) for r in workflows_service.list_runs(session, str(workflow_id))]


@router.get("/workflow-runs/{run_id}", response_model=RunDetailOut)
def get_run(
    run_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> RunDetailOut:
    run = workflows_service.get_run(session, str(run_id))
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return RunDetailOut(**run)


@router.post("/workflow-runs/{run_id}/replay", response_model=RunDetailOut)
def replay_run(
    run_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> RunDetailOut:
    try:
        run = workflows_service.replay_run(session, str(run_id), actor_user_id=str(user.id))
    except workflows_service.WorkflowNotFound:
        raise HTTPException(status_code=404, detail="Run not found")
    except workflows_service.WorkflowError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return RunDetailOut(**run)


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


@router.get("/organizations/{organization_id}/workflow-templates", response_model=list[TemplateOut])
def list_templates(
    organization_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[TemplateOut]:
    found = session.execute(
        text("select 1 from public.organizations where id = :id"), {"id": str(organization_id)}
    ).first()
    if found is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return [TemplateOut(**t) for t in workflows_service.list_templates(session, str(organization_id))]


@router.post("/workflow-templates/{template_id}/clone", response_model=WorkflowDetailOut, status_code=201)
def clone_template(
    template_id: UUID,
    payload: CloneIn,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> WorkflowDetailOut:
    try:
        row = workflows_service.clone_template(
            session, template_id=str(template_id), workspace_id=str(payload.workspace_id),
            actor_user_id=str(user.id),
        )
    except workflows_service.WorkflowNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return WorkflowDetailOut(**row)
