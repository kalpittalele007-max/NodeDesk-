from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_agency import (
    ContractIn,
    ContractOut,
    ExceptionSummaryRow,
    IntelligenceGraphOut,
    PortfolioCardOut,
    PortfolioSummaryOut,
    ProfitabilityOut,
    RoiOut,
    SnapshotCaptureOut,
    SnapshotOut,
)
from ..services import agency as agency_service

router = APIRouter(tags=["agency-intelligence"])


def _require_org(session: Session, org_id: UUID) -> None:
    """RLS already limits organisations to the caller's memberships."""
    found = session.execute(
        text("select 1 from public.organizations where id = :id"), {"id": str(org_id)}
    ).first()
    if found is None:
        raise HTTPException(status_code=404, detail="Organization not found")


# ---------------------------------------------------------------------------
# Portfolio
# ---------------------------------------------------------------------------


@router.get("/organizations/{organization_id}/portfolio", response_model=list[PortfolioCardOut])
def portfolio(
    organization_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[PortfolioCardOut]:
    _require_org(session, organization_id)
    return [PortfolioCardOut(**c) for c in agency_service.portfolio(session, str(organization_id), days)]


@router.get("/organizations/{organization_id}/portfolio/summary", response_model=PortfolioSummaryOut)
def portfolio_summary(
    organization_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PortfolioSummaryOut:
    _require_org(session, organization_id)
    return PortfolioSummaryOut(**agency_service.portfolio_summary(session, str(organization_id), days))


@router.get("/organizations/{organization_id}/exceptions/summary", response_model=list[ExceptionSummaryRow])
def exception_summary(
    organization_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[ExceptionSummaryRow]:
    _require_org(session, organization_id)
    return [ExceptionSummaryRow(**r) for r in agency_service.exception_summary(session, str(organization_id), days)]


@router.get("/organizations/{organization_id}/intelligence-graph", response_model=IntelligenceGraphOut)
def intelligence_graph(
    organization_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> IntelligenceGraphOut:
    _require_org(session, organization_id)
    graph = agency_service.intelligence_graph(session, str(organization_id), days)
    return IntelligenceGraphOut(**graph)


@router.post("/organizations/{organization_id}/health-snapshots", response_model=SnapshotCaptureOut)
def capture_health_snapshots(
    organization_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> SnapshotCaptureOut:
    _require_org(session, organization_id)
    captured = agency_service.capture_health_snapshots(session, str(organization_id), days)
    return SnapshotCaptureOut(captured=captured)


@router.get("/organizations/{organization_id}/health-snapshots", response_model=list[SnapshotOut])
def latest_health_snapshots(
    organization_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[SnapshotOut]:
    _require_org(session, organization_id)
    return [SnapshotOut(**s) for s in agency_service.latest_snapshots(session, str(organization_id))]


@router.get("/organizations/{organization_id}/profitability", response_model=list[ProfitabilityOut])
def org_profitability(
    organization_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[ProfitabilityOut]:
    _require_org(session, organization_id)
    out = []
    for card in agency_service.portfolio(session, str(organization_id), days):
        out.append(ProfitabilityOut(**agency_service.profitability(session, card["workspace_id"], days)))
    return out


# ---------------------------------------------------------------------------
# Per workspace: health, ROI, profitability, contract
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/health")
def workspace_health(
    workspace_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> dict:
    cards = agency_service.portfolio(session, str(workspace["organization_id"]), days)
    for card in cards:
        if card["workspace_id"] == str(workspace_id):
            return card["health"]
    raise HTTPException(status_code=404, detail="Workspace not found")


@router.get("/workspaces/{workspace_id}/roi", response_model=RoiOut)
def workspace_roi(
    workspace_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> RoiOut:
    try:
        return RoiOut(**agency_service.roi(session, str(workspace_id), days))
    except agency_service.AgencyNotFound:
        raise HTTPException(status_code=404, detail="Workspace not found")


@router.get("/workspaces/{workspace_id}/profitability", response_model=ProfitabilityOut)
def workspace_profitability(
    workspace_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> ProfitabilityOut:
    try:
        return ProfitabilityOut(**agency_service.profitability(session, str(workspace_id), days))
    except agency_service.AgencyNotFound:
        raise HTTPException(status_code=404, detail="Workspace not found")


@router.get("/workspaces/{workspace_id}/contract", response_model=ContractOut)
def get_contract(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> ContractOut:
    contract = agency_service.get_contract(session, str(workspace_id))
    if contract is None:
        return ContractOut(workspace_id=workspace_id, currency="INR", service_limits={},
                           roi_assumptions=agency_service.DEFAULT_ASSUMPTIONS)
    return ContractOut(
        workspace_id=workspace_id,
        monthly_fee=float(contract["monthly_fee"]) if contract["monthly_fee"] is not None else None,
        currency=contract["currency"],
        usd_rate=float(contract["usd_rate"]) if contract["usd_rate"] is not None else None,
        service_limits=contract["service_limits"] or {},
        roi_assumptions=contract["roi_assumptions"] or {},
    )


@router.put("/workspaces/{workspace_id}/contract", response_model=ContractOut)
def put_contract(
    workspace_id: UUID,
    payload: ContractIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> ContractOut:
    contract = agency_service.upsert_contract(
        session,
        organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id),
        monthly_fee=payload.monthly_fee,
        currency=payload.currency,
        usd_rate=payload.usd_rate,
        service_limits=payload.service_limits,
        roi_assumptions=payload.roi_assumptions,
    )
    return ContractOut(
        workspace_id=workspace_id,
        monthly_fee=float(contract["monthly_fee"]) if contract["monthly_fee"] is not None else None,
        currency=contract["currency"],
        usd_rate=float(contract["usd_rate"]) if contract["usd_rate"] is not None else None,
        service_limits=contract["service_limits"] or {},
        roi_assumptions=contract["roi_assumptions"] or {},
    )
