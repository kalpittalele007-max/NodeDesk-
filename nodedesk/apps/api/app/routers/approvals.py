from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_platform import ApprovalCreate, ApprovalOut, DecisionIn
from ..services import approvals as approvals_service

router = APIRouter(tags=["approvals"])


@router.get("/workspaces/{workspace_id}/approvals", response_model=list[ApprovalOut])
def list_approvals(
    workspace_id: UUID,
    status: str | None = Query(default=None),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[ApprovalOut]:
    rows = approvals_service.list_requests(session, str(workspace_id), status)
    return [ApprovalOut(**r) for r in rows]


@router.post("/workspaces/{workspace_id}/approvals", response_model=ApprovalOut, status_code=201)
def create_approval(
    workspace_id: UUID,
    payload: ApprovalCreate,
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> ApprovalOut:
    data = payload.model_dump()
    data["source_id"] = str(data["source_id"]) if data["source_id"] else None
    data["expires_at"] = data["expires_at"].isoformat() if data["expires_at"] else None
    row = approvals_service.create_approval(
        session,
        organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id),
        requested_by=user.email,
        **data,
    )
    return ApprovalOut(**row)


@router.get("/approvals/{approval_id}", response_model=ApprovalOut)
def get_approval(
    approval_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ApprovalOut:
    row = approvals_service.get_request(session, str(approval_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    return ApprovalOut(**row)


@router.post("/approvals/{approval_id}/decisions", response_model=ApprovalOut)
def decide(
    approval_id: UUID,
    payload: DecisionIn,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ApprovalOut:
    try:
        row = approvals_service.decide(
            session,
            request_id=str(approval_id),
            actor_user_id=str(user.id),
            decision=payload.decision,
            note=payload.note,
            edited_payload=payload.edited_payload,
        )
    except approvals_service.ApprovalNotFound:
        raise HTTPException(status_code=404, detail="Approval request not found")
    except approvals_service.ApprovalForbidden:
        raise HTTPException(status_code=403, detail="You do not have permission to decide this request")
    except approvals_service.ApprovalConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    # An approval raised by the invoice processor is the human decision on that
    # invoice: approving validates it, rejecting rejects it.
    if row.get("source_type") == "invoice" and row.get("source_id"):
        from ..services import invoices as invoices_service

        if payload.decision == "approve":
            invoices_service.mark_validated(session, str(row["source_id"]), str(user.id), force=True)
        elif payload.decision == "reject":
            invoices_service.reject_invoice(session, str(row["source_id"]), str(user.id))

    # Activating a workflow needs approval too: approve → active, reject → back to draft.
    if row.get("source_type") == "workflow" and row.get("source_id"):
        from ..services import workflows as workflows_service

        if payload.decision == "approve":
            workflows_service.set_status(session, str(row["source_id"]), "active")
        elif payload.decision == "reject":
            workflows_service.set_status(session, str(row["source_id"]), "draft")

    # A review reply drafted by the monitor is published only after approval.
    if row.get("source_type") == "review_reply" and row.get("source_id"):
        from ..services import monitor as monitor_service

        if payload.decision == "approve":
            monitor_service.set_reply_status(session, str(row["source_id"]), "approved")
        elif payload.decision == "reject":
            monitor_service.set_reply_status(session, str(row["source_id"]), "rejected")

    return ApprovalOut(**row)
