from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# What the model must return (validated by the gateway)
# ---------------------------------------------------------------------------


class ChangeAssessment(BaseModel):
    meaningful: bool
    importance: str = "low"          # low | medium | high
    summary: str
    changes: list[str] = Field(default_factory=list)
    recommended_action: str | None = None


class ReviewReplyDraft(BaseModel):
    reply: str
    tone: str = "professional"
    addresses_issue: bool = True
    escalate: bool = False


# ---------------------------------------------------------------------------
# API models
# ---------------------------------------------------------------------------


class SourceIn(BaseModel):
    kind: str = Field(pattern="^(review_page|competitor_page|feed|api)$")
    name: str = Field(min_length=2, max_length=160)
    url: str = Field(min_length=4, max_length=500)
    interval_minutes: int = Field(default=1440, ge=5, le=43200)


class SourcePatch(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=5, le=43200)
    name: str | None = None


class SourceOut(BaseModel):
    id: UUID
    kind: str
    name: str
    url: str
    enabled: bool
    interval_minutes: int
    last_run_at: datetime | None = None
    last_status: str
    last_error: str | None = None
    created_at: datetime


class SnapshotOut(BaseModel):
    id: int
    source_id: UUID
    content_hash: str
    byte_size: int | None = None
    http_status: int | None = None
    fetched_at: datetime


class ChangeOut(BaseModel):
    id: int
    source_id: UUID
    source_name: str | None = None
    summary: str
    importance: str
    meaningful: bool
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class AlertOut(BaseModel):
    id: UUID
    source_id: UUID | None = None
    change_id: int | None = None
    title: str
    body: str | None = None
    severity: str
    status: str
    created_at: datetime


class ReviewReplyIn(BaseModel):
    review_text: str = Field(min_length=2)
    review_ref: str | None = None
    source_id: UUID | None = None


class ReviewReplyPatch(BaseModel):
    draft_text: str = Field(min_length=2)


class ReviewReplyOut(BaseModel):
    id: UUID
    source_id: UUID | None = None
    review_text: str
    review_ref: str | None = None
    draft_text: str
    tone: str
    status: str
    approval_id: UUID | None = None
    created_at: datetime
    published_at: datetime | None = None


class RunResultOut(BaseModel):
    source_id: UUID
    status: str
    change_id: int | None = None
    meaningful: bool | None = None
    summary: str | None = None
    error: str | None = None


class RunDueOut(BaseModel):
    ran: int
    results: list[RunResultOut]
