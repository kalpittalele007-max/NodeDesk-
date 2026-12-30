"""Shared approval queue: one state machine for every module.

    suggested -> validated -> needs_approval -> approved -> executed -> verified
                                              \-> rejected

An approval is not an execution. Approving moves the request to `approved`;
only an execution record moves it to `executed`, and only that record may say
whether the real-world action succeeded.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from .audit import write_audit

APPROVABLE_STATUSES = ("suggested", "validated", "needs_approval")
DECISIONS = ("approve", "reject", "request_changes", "edit")


class ApprovalError(Exception):
    pass


class ApprovalNotFound(ApprovalError):
    pass


class ApprovalConflict(ApprovalError):
    pass


class ApprovalForbidden(ApprovalError):
    pass


def _apply_update(session: Session, sql: str, params: dict) -> dict:
    """Run an UPDATE ... RETURNING that RLS may filter to zero rows.

    Zero rows means the caller can see the request but may not decide it.
    """
    row = session.execute(text(sql), params).mappings().first()
    if row is None:
        raise ApprovalForbidden("you do not have permission to decide this request")
    return dict(row)


def get_request(session: Session, request_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.approval_requests where id = :id"), {"id": str(request_id)}
    ).mappings().first()
    return dict(row) if row else None


def list_requests(session: Session, workspace_id: str, status: str | None = None,
                  limit: int = 100) -> list[dict]:
    if status:
        rows = session.execute(
            text(
                "select * from public.approval_requests "
                "where workspace_id = :ws and status = :status order by created_at desc limit :limit"
            ),
            {"ws": str(workspace_id), "status": status, "limit": limit},
        ).mappings().all()
    else:
        rows = session.execute(
            text(
                "select * from public.approval_requests "
                "where workspace_id = :ws order by created_at desc limit :limit"
            ),
            {"ws": str(workspace_id), "limit": limit},
        ).mappings().all()
    return [dict(r) for r in rows]


def create_approval(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    module: str,
    title: str,
    summary: str | None = None,
    proposed_action: dict[str, Any] | None = None,
    validation: list[dict[str, Any]] | None = None,
    risk_level: str = "medium",
    priority: str = "normal",
    requested_by: str = "system",
    source_type: str | None = None,
    source_id: str | None = None,
    expires_at: str | None = None,
) -> dict:
    row = session.execute(
        text(
            "insert into public.approval_requests "
            "(organization_id, workspace_id, module, title, summary, proposed_action, validation, "
            " risk_level, priority, requested_by, source_type, source_id, expires_at) "
            "values (:org, :ws, :module, :title, :summary, cast(:action as jsonb), cast(:validation as jsonb), "
            " :risk, :priority, :requested_by, :source_type, :source_id, :expires_at) "
            "returning *"
        ),
        {
            "org": str(organization_id),
            "ws": str(workspace_id),
            "module": module,
            "title": title,
            "summary": summary,
            "action": json.dumps(proposed_action or {}),
            "validation": json.dumps(validation or []),
            "risk": risk_level,
            "priority": priority,
            "requested_by": requested_by,
            "source_type": source_type,
            "source_id": str(source_id) if source_id else None,
            "expires_at": expires_at,
        },
    ).mappings().one()

    write_audit(
        session,
        organization_id=organization_id,
        workspace_id=workspace_id,
        action="approval.requested",
        entity_type="approval_request",
        entity_id=row["id"],
        metadata={"module": module, "title": title, "risk_level": risk_level},
    )
    return dict(row)


def decide(
    session: Session,
    *,
    request_id: str,
    actor_user_id: str | None,
    decision: str,
    note: str | None = None,
    edited_payload: dict[str, Any] | None = None,
) -> dict:
    if decision not in DECISIONS:
        raise ApprovalConflict(f"unknown decision {decision!r}")

    request = get_request(session, request_id)
    if request is None:
        raise ApprovalNotFound("approval request not found")
    if request["status"] not in APPROVABLE_STATUSES:
        raise ApprovalConflict(f"cannot {decision} a request in status {request['status']!r}")

    session.execute(
        text(
            "insert into public.approval_decisions "
            "(approval_request_id, organization_id, workspace_id, actor_user_id, decision, note, edited_payload) "
            "values (:req, :org, :ws, :actor, :decision, :note, cast(:payload as jsonb))"
        ),
        {
            "req": str(request_id),
            "org": str(request["organization_id"]),
            "ws": str(request["workspace_id"]),
            "actor": str(actor_user_id) if actor_user_id else None,
            "decision": decision,
            "note": note,
            "payload": json.dumps(edited_payload) if edited_payload is not None else None,
        },
    )

    if decision == "approve":
        updated = _apply_update(session, "update public.approval_requests set status = 'approved', "
                                         "updated_at = now() where id = :id returning *",
                                {"id": str(request_id)})
    elif decision == "reject":
        updated = _apply_update(session, "update public.approval_requests set status = 'rejected', "
                                         "updated_at = now() where id = :id returning *",
                                {"id": str(request_id)})
    elif decision == "edit":
        updated = _apply_update(
            session,
            "update public.approval_requests "
            "set proposed_action = coalesce(cast(:payload as jsonb), proposed_action), updated_at = now() "
            "where id = :id returning *",
            {"payload": json.dumps(edited_payload) if edited_payload is not None else None,
             "id": str(request_id)},
        )
    else:  # request_changes
        updated = _apply_update(session, "update public.approval_requests set status = 'needs_approval', "
                                         "updated_at = now() where id = :id returning *",
                                {"id": str(request_id)})

    write_audit(
        session,
        organization_id=request["organization_id"],
        workspace_id=request["workspace_id"],
        actor_user_id=actor_user_id,
        action=f"approval.{decision}",
        entity_type="approval_request",
        entity_id=request_id,
        metadata={"note": note},
    )
    return dict(updated)


def record_execution(
    session: Session,
    *,
    request_id: str,
    status: str,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict:
    """Record what actually happened after approval. Approval != execution."""
    if status not in ("pending", "succeeded", "failed"):
        raise ApprovalConflict(f"unknown execution status {status!r}")

    request = get_request(session, request_id)
    if request is None:
        raise ApprovalNotFound("approval request not found")
    if request["status"] != "approved":
        raise ApprovalConflict(
            f"only an approved request can be executed (status is {request['status']!r})"
        )

    session.execute(
        text(
            "insert into public.approval_execution_records "
            "(approval_request_id, organization_id, workspace_id, status, result, error, executed_at) "
            "values (:req, :org, :ws, :status, cast(:result as jsonb), :error, now())"
        ),
        {
            "req": str(request_id),
            "org": str(request["organization_id"]),
            "ws": str(request["workspace_id"]),
            "status": status,
            "result": json.dumps(result or {}),
            "error": error,
        },
    )

    if status == "succeeded":
        updated = _apply_update(session, "update public.approval_requests set status = 'executed', "
                                         "updated_at = now() where id = :id returning *",
                                {"id": str(request_id)})
    elif status == "failed":
        updated = _apply_update(session, "update public.approval_requests set status = 'needs_approval', "
                                         "updated_at = now() where id = :id returning *",
                                {"id": str(request_id)})
    else:
        updated = dict(session.execute(
            text("select * from public.approval_requests where id = :id"), {"id": str(request_id)}
        ).mappings().one())

    write_audit(
        session,
        organization_id=request["organization_id"],
        workspace_id=request["workspace_id"],
        action=f"approval.execution_{status}",
        entity_type="approval_request",
        entity_id=request_id,
        metadata={"status": status},
    )
    return dict(updated)


def list_decisions(session: Session, request_id: str) -> list[dict]:
    rows = session.execute(
        text("select * from public.approval_decisions where approval_request_id = :id order by created_at"),
        {"id": str(request_id)},
    ).mappings().all()
    return [dict(r) for r in rows]
