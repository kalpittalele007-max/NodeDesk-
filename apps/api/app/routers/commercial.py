from __future__ import annotations

import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_commercial import (
    BackupOut,
    BillingEventOut,
    BrandingIn,
    BrandingOut,
    DeepHealthOut,
    EntitlementAssignIn,
    EntitlementOut,
    OnboardingOut,
    PlanOut,
    PortalInviteIn,
    PortalInviteOut,
    PortalOut,
)
from ..services import commercial as commercial_service
from ..services import webhooks as webhooks_service

router = APIRouter(tags=["commercial"])


def _require_org(session: Session, org_id: UUID) -> None:
    found = session.execute(
        text("select 1 from public.organizations where id = :id"), {"id": str(org_id)}
    ).first()
    if found is None:
        raise HTTPException(status_code=404, detail="Organization not found")


# ---------------------------------------------------------------------------
# Plans and entitlements
# ---------------------------------------------------------------------------


@router.get("/platform/plans", response_model=list[PlanOut])
def list_plans(user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> list[PlanOut]:
    return [PlanOut(**p) for p in commercial_service.list_plans(session)]


@router.get("/organizations/{organization_id}/entitlements", response_model=list[EntitlementOut])
def org_entitlements(
    organization_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[EntitlementOut]:
    _require_org(session, organization_id)
    rows = commercial_service.org_entitlements(session, str(organization_id))
    return [EntitlementOut(**r) for r in rows]


@router.put("/organizations/{organization_id}/entitlements", response_model=EntitlementOut)
def assign_entitlement(
    organization_id: UUID,
    payload: EntitlementAssignIn,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> EntitlementOut:
    _require_org(session, organization_id)
    try:
        commercial_service.assign_plan(
            session,
            organization_id=str(organization_id),
            workspace_id=str(payload.workspace_id),
            plan_key=payload.plan_key,
            status=payload.status,
            overrides=payload.limit_overrides,
        )
    except commercial_service.CommercialNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except commercial_service.CommercialError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    for row in commercial_service.org_entitlements(session, str(organization_id)):
        if str(row["workspace_id"]) == str(payload.workspace_id):
            return EntitlementOut(**row)
    raise HTTPException(status_code=404, detail="Workspace not found")


# ---------------------------------------------------------------------------
# White-label branding
# ---------------------------------------------------------------------------


@router.get("/organizations/{organization_id}/branding", response_model=BrandingOut)
def get_branding(
    organization_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> BrandingOut:
    _require_org(session, organization_id)
    return BrandingOut(**commercial_service.get_branding(session, str(organization_id)))


@router.put("/organizations/{organization_id}/branding", response_model=BrandingOut)
def put_branding(
    organization_id: UUID,
    payload: BrandingIn,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> BrandingOut:
    _require_org(session, organization_id)
    row = commercial_service.upsert_branding(
        session, str(organization_id), **payload.model_dump(exclude_unset=True)
    )
    return BrandingOut(**row)


# ---------------------------------------------------------------------------
# Billing events (HMAC-verified webhook + read)
# ---------------------------------------------------------------------------


@router.post("/organizations/{organization_id}/billing-events", status_code=201)
async def billing_webhook(
    organization_id: UUID,
    request: Request,
    session: Session = Depends(get_session),
) -> dict:
    raw = await request.body()
    secret = get_settings().billing_webhook_secret
    signature = request.headers.get("x-billing-signature")
    if not secret or not signature or not webhooks_service.verify_signature(secret, raw, signature):
        raise HTTPException(status_code=401, detail="Invalid billing webhook signature")
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except Exception:
        raise HTTPException(status_code=400, detail="Body is not valid JSON")
    if str(payload.get("organization_id", "")) not in ("", str(organization_id)):
        raise HTTPException(status_code=400, detail="organization_id does not match the path")

    event_id = commercial_service.record_billing_event(
        session,
        organization_id=str(organization_id),
        provider=str(payload.get("provider") or "manual"),
        external_id=str(payload.get("external_id") or payload.get("id") or ""),
        event_type=str(payload.get("type") or "manual"),
        amount=payload.get("amount"),
        currency=payload.get("currency"),
        payload=payload.get("payload") if isinstance(payload.get("payload"), dict) else {},
    )
    return {"received": True, "event_id": event_id, "duplicate": event_id is None}


@router.get("/organizations/{organization_id}/billing-events", response_model=list[BillingEventOut])
def list_billing_events(
    organization_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[BillingEventOut]:
    _require_org(session, organization_id)
    return [BillingEventOut(**e) for e in commercial_service.list_billing_events(session, str(organization_id))]


# ---------------------------------------------------------------------------
# Client portal
# ---------------------------------------------------------------------------


@router.post("/workspaces/{workspace_id}/portal/invite", response_model=PortalInviteOut)
def portal_invite(
    workspace_id: UUID,
    payload: PortalInviteIn,
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> PortalInviteOut:
    try:
        result = commercial_service.invite_client_viewer(
            session,
            organization_id=str(workspace["organization_id"]),
            workspace_id=str(workspace_id),
            email=str(payload.email),
            actor_user_id=str(user.id),
        )
    except commercial_service.CommercialNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return PortalInviteOut(**result)


@router.get("/workspaces/{workspace_id}/portal", response_model=PortalOut)
def portal(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> PortalOut:
    return PortalOut(**commercial_service.portal_summary(session, str(workspace_id)))


# ---------------------------------------------------------------------------
# Onboarding, deep health, backups
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/onboarding", response_model=OnboardingOut)
def onboarding(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> OnboardingOut:
    return OnboardingOut(**commercial_service.onboarding(session, str(workspace_id)))


@router.get("/health/deep", response_model=DeepHealthOut)
def deep_health(session: Session = Depends(get_session)) -> DeepHealthOut:
    return DeepHealthOut(**commercial_service.deep_health(session))


@router.get("/platform/backups", response_model=list[BackupOut])
def list_backups(
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[BackupOut]:
    return [BackupOut(**b) for b in commercial_service.list_backups(session)]
