from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_monitor import (
    AlertOut,
    ChangeOut,
    ReviewReplyIn,
    ReviewReplyOut,
    ReviewReplyPatch,
    RunDueOut,
    RunResultOut,
    SnapshotOut,
    SourceIn,
    SourceOut,
    SourcePatch,
)
from ..services import monitor as monitor_service

router = APIRouter(tags=["monitor"])


def _source_out(row: dict) -> SourceOut:
    return SourceOut(**row)


# ---------------------------------------------------------------------------
# Watchlist
# ---------------------------------------------------------------------------


@router.post("/workspaces/{workspace_id}/monitor/sources", response_model=SourceOut, status_code=201)
def create_source(
    workspace_id: UUID,
    payload: SourceIn,
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> SourceOut:
    try:
        row = monitor_service.create_source(
            session, organization_id=str(workspace["organization_id"]), workspace_id=str(workspace_id),
            kind=payload.kind, name=payload.name, url=payload.url,
            interval_minutes=payload.interval_minutes, created_by=str(user.id),
        )
    except monitor_service.MonitorError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return _source_out(row)


@router.get("/workspaces/{workspace_id}/monitor/sources", response_model=list[SourceOut])
def list_sources(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[SourceOut]:
    return [_source_out(s) for s in monitor_service.list_sources(session, str(workspace_id))]


@router.patch("/monitor/sources/{source_id}", response_model=SourceOut)
def patch_source(
    source_id: UUID,
    payload: SourcePatch,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> SourceOut:
    try:
        row = monitor_service.patch_source(session, str(source_id), payload.model_dump(exclude_unset=True))
    except monitor_service.MonitorNotFound:
        raise HTTPException(status_code=404, detail="Source not found")
    return _source_out(row)


@router.delete("/monitor/sources/{source_id}", status_code=204)
def delete_source(
    source_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> None:
    try:
        monitor_service.delete_source(session, str(source_id))
    except monitor_service.MonitorNotFound:
        raise HTTPException(status_code=404, detail="Source not found")


@router.get("/monitor/sources/{source_id}/snapshots", response_model=list[SnapshotOut])
def list_snapshots(
    source_id: UUID,
    limit: int = Query(default=20, ge=1, le=100),
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[SnapshotOut]:
    if monitor_service.get_source(session, str(source_id)) is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return [SnapshotOut(**s) for s in monitor_service.list_snapshots(session, str(source_id), limit)]


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------


@router.post("/monitor/sources/{source_id}/run", response_model=RunResultOut)
def run_source(
    source_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> RunResultOut:
    source = monitor_service.get_source(session, str(source_id))
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    result = monitor_service.run_source(session, source)
    return RunResultOut(**result)


@router.post("/workspaces/{workspace_id}/monitor/run-due", response_model=RunDueOut)
def run_due(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> RunDueOut:
    result = monitor_service.run_due_sources(session, str(workspace_id))
    return RunDueOut(ran=result["ran"], results=[RunResultOut(**r) for r in result["results"]])


# ---------------------------------------------------------------------------
# Changes and alerts
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/monitor/changes", response_model=list[ChangeOut])
def list_changes(
    workspace_id: UUID,
    limit: int = Query(default=100, ge=1, le=300),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[ChangeOut]:
    return [ChangeOut(**c) for c in monitor_service.list_changes(session, str(workspace_id), limit)]


@router.get("/workspaces/{workspace_id}/alerts", response_model=list[AlertOut])
def list_alerts(
    workspace_id: UUID,
    status: str | None = Query(default=None),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[AlertOut]:
    return [AlertOut(**a) for a in monitor_service.list_alerts(session, str(workspace_id), status)]


@router.post("/alerts/{alert_id}/acknowledge", response_model=AlertOut)
def acknowledge_alert(
    alert_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> AlertOut:
    try:
        row = monitor_service.set_alert_status(session, str(alert_id), "acknowledged")
    except monitor_service.MonitorNotFound:
        raise HTTPException(status_code=404, detail="Alert not found")
    return AlertOut(**row)


@router.post("/alerts/{alert_id}/dismiss", response_model=AlertOut)
def dismiss_alert(
    alert_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> AlertOut:
    try:
        row = monitor_service.set_alert_status(session, str(alert_id), "dismissed")
    except monitor_service.MonitorNotFound:
        raise HTTPException(status_code=404, detail="Alert not found")
    return AlertOut(**row)


# ---------------------------------------------------------------------------
# Review replies (drafted → approved → published)
# ---------------------------------------------------------------------------


@router.post("/workspaces/{workspace_id}/review-replies", response_model=ReviewReplyOut, status_code=201)
def create_review_reply(
    workspace_id: UUID,
    payload: ReviewReplyIn,
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> ReviewReplyOut:
    try:
        row = monitor_service.draft_review_reply(
            session,
            organization_id=str(workspace["organization_id"]),
            workspace_id=str(workspace_id),
            review_text=payload.review_text,
            review_ref=payload.review_ref,
            source_id=str(payload.source_id) if payload.source_id else None,
            actor_user_id=str(user.id),
        )
    except monitor_service.MonitorError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return ReviewReplyOut(**row)


@router.get("/workspaces/{workspace_id}/review-replies", response_model=list[ReviewReplyOut])
def list_review_replies(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[ReviewReplyOut]:
    return [ReviewReplyOut(**r) for r in monitor_service.list_replies(session, str(workspace_id))]


@router.patch("/review-replies/{reply_id}", response_model=ReviewReplyOut)
def edit_review_reply(
    reply_id: UUID,
    payload: ReviewReplyPatch,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ReviewReplyOut:
    try:
        row = monitor_service.update_reply_draft(session, str(reply_id), payload.draft_text)
    except monitor_service.MonitorNotFound:
        raise HTTPException(status_code=404, detail="Reply not found")
    except monitor_service.MonitorError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return ReviewReplyOut(**row)


@router.post("/review-replies/{reply_id}/publish", response_model=ReviewReplyOut)
def publish_review_reply(
    reply_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ReviewReplyOut:
    try:
        row = monitor_service.publish_reply(session, str(reply_id), str(user.id))
    except monitor_service.MonitorNotFound:
        raise HTTPException(status_code=404, detail="Reply not found")
    except monitor_service.MonitorError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return ReviewReplyOut(**row)
