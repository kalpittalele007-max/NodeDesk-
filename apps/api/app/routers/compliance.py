from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_compliance import (
    ContactIn,
    ContactOut,
    CredentialIn,
    CredentialOut,
    CustomerIn,
    CustomerOut,
    InboxItemOut,
    IntegrationIn,
    IntegrationOut,
    JobIn,
    JobOut,
    JobToggleIn,
    MetricIn,
    MetricOut,
    RetentionIn,
    RetentionOut,
    RoleOut,
)
from ..services import compliance as compliance_service

router = APIRouter(tags=["compliance"])


# ---------------------------------------------------------------------------
# Reference data
# ---------------------------------------------------------------------------


@router.get("/platform/roles", response_model=list[RoleOut])
def list_roles(user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> list[RoleOut]:
    return [RoleOut(**r) for r in compliance_service.list_roles(session)]


# ---------------------------------------------------------------------------
# Contacts and customers
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/contacts", response_model=list[ContactOut])
def list_contacts(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[ContactOut]:
    return [ContactOut(**c) for c in compliance_service.list_contacts(session, str(workspace_id))]


@router.post("/workspaces/{workspace_id}/contacts", response_model=ContactOut, status_code=201)
def create_contact(
    workspace_id: UUID,
    payload: ContactIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> ContactOut:
    row = compliance_service.create_contact(
        session,
        organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id),
        name=payload.name,
        email=str(payload.email) if payload.email else None,
        phone=payload.phone,
        company=payload.company,
        source=payload.source,
        tags=payload.tags,
    )
    return ContactOut(**row)


@router.get("/workspaces/{workspace_id}/customers", response_model=list[CustomerOut])
def list_customers(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[CustomerOut]:
    return [CustomerOut(**c) for c in compliance_service.list_customers(session, str(workspace_id))]


@router.post("/workspaces/{workspace_id}/customers", response_model=CustomerOut, status_code=201)
def create_customer(
    workspace_id: UUID,
    payload: CustomerIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> CustomerOut:
    row = compliance_service.create_customer(
        session,
        organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id),
        name=payload.name,
        email=str(payload.email) if payload.email else None,
        phone=payload.phone,
        company=payload.company,
        notes=payload.notes,
    )
    return CustomerOut(**row)


# ---------------------------------------------------------------------------
# Scheduled jobs
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/scheduled-jobs", response_model=list[JobOut])
def list_jobs(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[JobOut]:
    return [JobOut(**j) for j in compliance_service.list_jobs(session, str(workspace_id))]


@router.post("/workspaces/{workspace_id}/scheduled-jobs", response_model=JobOut, status_code=201)
def create_job(
    workspace_id: UUID,
    payload: JobIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> JobOut:
    row = compliance_service.create_job(
        session,
        organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id),
        name=payload.name,
        schedule=payload.schedule,
        workflow_id=str(payload.workflow_id) if payload.workflow_id else None,
        interval_minutes=payload.interval_minutes,
    )
    return JobOut(**row)


@router.patch("/scheduled-jobs/{job_id}", response_model=JobOut)
def toggle_job(
    job_id: UUID,
    payload: JobToggleIn,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> JobOut:
    try:
        row = compliance_service.set_job_enabled(session, str(job_id), payload.enabled)
    except compliance_service.ComplianceNotFound:
        raise HTTPException(status_code=404, detail="Scheduled job not found")
    return JobOut(**row)


# ---------------------------------------------------------------------------
# Performance metrics
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/performance-metrics", response_model=list[MetricOut])
def list_metrics(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[MetricOut]:
    return [MetricOut(**m) for m in compliance_service.list_metrics(session, str(workspace_id))]


@router.post("/workspaces/{workspace_id}/performance-metrics", response_model=MetricOut, status_code=201)
def record_metric(
    workspace_id: UUID,
    payload: MetricIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> MetricOut:
    row = compliance_service.record_metric(
        session,
        organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id),
        metric_key=payload.metric_key,
        value=payload.value,
        metric_date=payload.metric_date.isoformat() if payload.metric_date else None,
    )
    return MetricOut(**row)


# ---------------------------------------------------------------------------
# Integrations and credentials
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/integrations", response_model=list[IntegrationOut])
def list_integrations(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[IntegrationOut]:
    return [IntegrationOut(**i) for i in compliance_service.list_integrations(session, str(workspace_id))]


@router.put("/workspaces/{workspace_id}/integrations", response_model=IntegrationOut)
def upsert_integration(
    workspace_id: UUID,
    payload: IntegrationIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> IntegrationOut:
    try:
        row = compliance_service.upsert_integration(
            session,
            organization_id=str(workspace["organization_id"]),
            workspace_id=str(workspace_id),
            provider=payload.provider,
            status=payload.status,
            display_name=payload.display_name,
            config=payload.config,
        )
    except compliance_service.ComplianceError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return IntegrationOut(**row)


@router.get("/workspaces/{workspace_id}/credentials", response_model=list[CredentialOut])
def list_credentials(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[CredentialOut]:
    return [CredentialOut(**c) for c in compliance_service.list_credential_metadata(session, str(workspace_id))]


@router.post("/workspaces/{workspace_id}/credentials", response_model=CredentialOut, status_code=201)
def store_credential(
    workspace_id: UUID,
    payload: CredentialIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> CredentialOut:
    row = compliance_service.store_credential(
        session,
        organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id),
        name=payload.name,
        secret=payload.secret,
        connection_id=str(payload.connection_id) if payload.connection_id else None,
    )
    return CredentialOut(**row)


# ---------------------------------------------------------------------------
# Data-retention policies
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/retention", response_model=list[RetentionOut])
def list_retention(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[RetentionOut]:
    return [RetentionOut(**r) for r in compliance_service.list_retention(session, str(workspace_id))]


@router.put("/workspaces/{workspace_id}/retention", response_model=RetentionOut)
def upsert_retention(
    workspace_id: UUID,
    payload: RetentionIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> RetentionOut:
    try:
        row = compliance_service.upsert_retention(
            session,
            organization_id=str(workspace["organization_id"]),
            workspace_id=str(workspace_id),
            entity=payload.entity,
            retention_days=payload.retention_days,
            action=payload.action,
            enabled=payload.enabled,
        )
    except compliance_service.ComplianceError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return RetentionOut(**row)


# ---------------------------------------------------------------------------
# Unified inbox
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/inbox", response_model=list[InboxItemOut])
def unified_inbox(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[InboxItemOut]:
    return [InboxItemOut(**i) for i in compliance_service.unified_inbox(session, str(workspace_id))]
