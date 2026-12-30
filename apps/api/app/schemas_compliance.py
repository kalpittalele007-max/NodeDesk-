from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field


class RoleOut(BaseModel):
    key: str
    name: str
    scope: str
    description: str | None = None


class ContactIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    company: str | None = Field(default=None, max_length=200)
    source: str = Field(default="manual", max_length=60)
    tags: list[str] = Field(default_factory=list)


class ContactOut(BaseModel):
    id: UUID
    name: str
    email: str | None = None
    phone: str | None = None
    company: str | None = None
    source: str
    tags: list[Any] = Field(default_factory=list)
    created_at: datetime


class CustomerIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    company: str | None = Field(default=None, max_length=200)
    notes: str | None = None


class CustomerOut(BaseModel):
    id: UUID
    name: str
    email: str | None = None
    phone: str | None = None
    company: str | None = None
    notes: str | None = None
    status: str
    created_at: datetime


class JobIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    schedule: str = Field(min_length=2, max_length=120)
    workflow_id: UUID | None = None
    interval_minutes: int | None = Field(default=None, ge=5, le=43200)


class JobOut(BaseModel):
    id: UUID
    workflow_id: UUID | None = None
    name: str
    schedule: str
    interval_minutes: int | None = None
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    enabled: bool
    created_at: datetime


class JobToggleIn(BaseModel):
    enabled: bool


class MetricIn(BaseModel):
    metric_key: str = Field(min_length=1, max_length=80)
    value: float
    metric_date: date | None = None


class MetricOut(BaseModel):
    id: int
    metric_key: str
    metric_date: date
    value: float
    created_at: datetime


class IntegrationIn(BaseModel):
    provider: str
    status: str = "configured"
    display_name: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class IntegrationOut(BaseModel):
    id: UUID
    provider: str
    display_name: str | None = None
    status: str
    config: dict[str, Any] = Field(default_factory=dict)
    last_checked_at: datetime | None = None
    created_at: datetime


class CredentialIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    secret: str = Field(min_length=1)
    connection_id: UUID | None = None


class CredentialOut(BaseModel):
    id: UUID
    connection_id: UUID | None = None
    name: str
    key_version: int
    created_at: datetime


class RetentionIn(BaseModel):
    entity: str
    retention_days: int = Field(ge=1, le=3650)
    action: str = "delete"
    enabled: bool = True


class RetentionOut(BaseModel):
    id: UUID
    entity: str
    retention_days: int
    action: str
    enabled: bool
    updated_at: datetime


class InboxItemOut(BaseModel):
    kind: str
    id: UUID
    channel: str
    status: str
    subject: str | None = None
    last_message: str | None = None
    last_role: str | None = None
    updated_at: datetime
