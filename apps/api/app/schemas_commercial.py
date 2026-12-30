from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field


class PlanOut(BaseModel):
    key: str
    name: str
    description: str | None = None
    monthly_price: float
    currency: str
    limits: dict[str, Any] = Field(default_factory=dict)


class EntitlementAssignIn(BaseModel):
    workspace_id: UUID
    plan_key: str
    status: str = "active"
    limit_overrides: dict[str, Any] | None = None


class EntitlementOut(BaseModel):
    workspace_id: UUID
    name: str | None = None
    plan_key: str | None = None
    plan_name: str | None = None
    status: str | None = None
    limits: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None


class BrandingIn(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    logo_url: str | None = Field(default=None, max_length=500)
    primary_color: str | None = Field(default=None, max_length=16)
    accent_color: str | None = Field(default=None, max_length=16)
    custom_domain: str | None = Field(default=None, max_length=200)
    support_email: str | None = Field(default=None, max_length=200)
    portal_enabled: bool | None = None


class BrandingOut(BaseModel):
    organization_id: UUID
    display_name: str | None = None
    logo_url: str | None = None
    primary_color: str
    accent_color: str
    custom_domain: str | None = None
    support_email: str | None = None
    portal_enabled: bool


class BillingWebhookIn(BaseModel):
    organization_id: UUID
    provider: str = "manual"
    external_id: str
    type: str
    amount: float | None = None
    currency: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class BillingEventOut(BaseModel):
    id: int
    provider: str
    external_id: str
    type: str
    amount: float | None = None
    currency: str | None = None
    created_at: datetime


class PortalInviteIn(BaseModel):
    email: EmailStr


class PortalInviteOut(BaseModel):
    workspace_id: UUID
    email: str
    role: str


class PortalOut(BaseModel):
    workspace: dict[str, Any]
    counts: dict[str, Any]
    pending_approvals: list[dict[str, Any]] = Field(default_factory=list)


class OnboardingStepOut(BaseModel):
    key: str
    label: str
    done: bool


class OnboardingOut(BaseModel):
    workspace_id: UUID
    steps: list[OnboardingStepOut]
    completed: int
    total: int
    percent: int


class DeepHealthOut(BaseModel):
    status: str
    checks: dict[str, Any]


class BackupOut(BaseModel):
    id: int
    started_at: datetime
    finished_at: datetime | None = None
    status: str
    size_bytes: int | None = None
    checksum_sha256: str | None = None
    location: str | None = None
    note: str | None = None
