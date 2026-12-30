from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class ApprovalCreate(BaseModel):
    module: str = Field(min_length=2, max_length=60)
    title: str = Field(min_length=2, max_length=200)
    summary: str | None = None
    proposed_action: dict[str, Any] = Field(default_factory=dict)
    validation: list[dict[str, Any]] = Field(default_factory=list)
    risk_level: str = "medium"
    priority: str = "normal"
    source_type: str | None = None
    source_id: UUID | None = None
    expires_at: datetime | None = None


class ApprovalOut(BaseModel):
    id: UUID
    organization_id: UUID
    workspace_id: UUID
    module: str
    title: str
    summary: str | None = None
    proposed_action: dict[str, Any]
    validation: list[Any]
    risk_level: str
    priority: str
    status: str
    requested_by: str
    source_type: str | None = None
    source_id: UUID | None = None
    expires_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DecisionIn(BaseModel):
    decision: str
    note: str | None = None
    edited_payload: dict[str, Any] | None = None


class FactCreate(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    value: Any
    category: str = "general"
    source_type: str = "manual"
    source_ref: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)


class FactOut(BaseModel):
    id: UUID
    organization_id: UUID
    workspace_id: UUID
    key: str
    category: str
    value: Any
    status: str
    source_type: str
    source_ref: str | None = None
    confidence: float | None = None
    verified_by: UUID | None = None
    verified_at: datetime | None = None
    valid_from: datetime
    created_at: datetime
    updated_at: datetime


class FactProposalOut(BaseModel):
    fact: FactOut
    conflict: bool


class FactVersionOut(BaseModel):
    id: int
    fact_id: UUID
    version: int
    value: Any
    status: str
    changed_by: UUID | None = None
    change_reason: str | None = None
    created_at: datetime


class ExceptionCreate(BaseModel):
    category: str = Field(min_length=2, max_length=60)
    title: str = Field(min_length=2, max_length=200)
    explanation: str = Field(min_length=2)
    severity: str = "medium"
    suggested_resolution: str | None = None
    impact_score: float | None = None
    confidence: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExceptionOut(BaseModel):
    id: UUID
    organization_id: UUID
    workspace_id: UUID
    category: str
    severity: str
    title: str
    explanation: str
    suggested_resolution: str | None = None
    status: str
    impact_score: float | None = None
    confidence: float | None = None
    occurrence_count: int
    first_seen_at: datetime
    last_seen_at: datetime
    metadata: dict[str, Any]
    created_at: datetime


class ExceptionStatusIn(BaseModel):
    status: str


class UsageOut(BaseModel):
    days: int
    input_tokens: int
    output_tokens: int
    cost_micros: int
    cost_usd: float
    requests: int
    by_model: list[dict[str, Any]] | None = None


class AuditOut(BaseModel):
    id: int
    organization_id: UUID
    workspace_id: UUID | None = None
    actor_user_id: UUID | None = None
    action: str
    entity_type: str
    entity_id: UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
