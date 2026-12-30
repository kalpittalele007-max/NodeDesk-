from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class HealthOut(BaseModel):
    status: str
    score: int
    reasons: list[str]


class PortfolioCardOut(BaseModel):
    workspace_id: UUID
    name: str
    workspace_status: str
    active_modules: list[str]
    health: HealthOut
    invoices_processed: int
    appointments_booked: int
    conversations_handled: int
    approvals_pending: int
    open_exceptions: int
    ai_cost_usd: float
    ai_requests: int
    monthly_fee: float | None = None
    currency: str | None = None
    last_activity: datetime | None = None


class PortfolioSummaryOut(BaseModel):
    days: int
    clients: int
    active_clients: int
    health: dict[str, int]
    invoices_processed: int
    appointments_booked: int
    conversations_handled: int
    approvals_pending: int
    open_exceptions: int
    ai_cost_usd: float
    monthly_fees_recorded: float


class ExceptionSummaryRow(BaseModel):
    category: str
    exceptions: int
    clients: int
    has_high_severity: bool
    client_names: list[str]


class GraphNodeOut(BaseModel):
    id: str
    name: str
    health: str
    score: int
    open_exceptions: int
    ai_cost_usd: float
    active_modules: list[str]


class GraphEdgeOut(BaseModel):
    source: str
    target: str
    label: str


class IntelligenceGraphOut(BaseModel):
    nodes: list[GraphNodeOut]
    edges: list[GraphEdgeOut]


class RoiOut(BaseModel):
    workspace_id: UUID
    workspace_name: str
    days: int
    measured: dict[str, Any]
    estimated: dict[str, Any]


class ProfitabilityOut(BaseModel):
    workspace_id: UUID
    workspace_name: str
    days: int
    monthly_fee: float | None = None
    currency: str
    ai_cost_usd: float
    ai_cost_local: float | None = None
    margin: float | None = None
    margin_note: str
    ai_requests: int
    human_interventions: int
    service_limits: dict[str, Any] = Field(default_factory=dict)


class ContractIn(BaseModel):
    monthly_fee: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, max_length=8)
    usd_rate: float | None = Field(default=None, gt=0)
    service_limits: dict[str, Any] | None = None
    roi_assumptions: dict[str, Any] | None = None


class ContractOut(BaseModel):
    workspace_id: UUID
    monthly_fee: float | None = None
    currency: str
    usd_rate: float | None = None
    service_limits: dict[str, Any] = Field(default_factory=dict)
    roi_assumptions: dict[str, Any] = Field(default_factory=dict)


class SnapshotOut(BaseModel):
    workspace_id: UUID
    captured_at: datetime
    status: str
    score: int
    reasons: list[Any] = Field(default_factory=list)


class SnapshotCaptureOut(BaseModel):
    captured: int
