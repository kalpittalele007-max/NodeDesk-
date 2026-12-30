from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# What the model must return (validated by the gateway)
# ---------------------------------------------------------------------------


class LeadTurn(BaseModel):
    """One turn of the lead-qualification conversation."""

    reply: str
    name: str | None = None
    phone: str | None = None
    email: str | None = None
    intent: str | None = None
    answers: dict[str, str] = Field(default_factory=dict)
    wants_to_book: bool = False
    selected_slot: str | None = None
    uncertain: bool = False


# ---------------------------------------------------------------------------
# API models
# ---------------------------------------------------------------------------


class CriterionIn(BaseModel):
    key: str = Field(min_length=1, max_length=60)
    question: str = Field(min_length=2, max_length=300)
    required: bool = False
    weight: int = Field(default=1, ge=0, le=100)


class CriterionOut(BaseModel):
    id: UUID
    key: str
    question: str
    required: bool
    weight: int
    active: bool
    created_at: datetime


class LeadOut(BaseModel):
    id: UUID
    name: str | None = None
    phone: str | None = None
    email: str | None = None
    channel: str
    intent: str | None = None
    answers: dict[str, Any]
    score: float
    status: str
    created_at: datetime
    updated_at: datetime


class LeadMessageIn(BaseModel):
    message: str = Field(min_length=1)
    conversation_id: UUID | None = None
    phone: str | None = None
    email: str | None = None
    name: str | None = None


class LeadMessageOut(BaseModel):
    id: int
    role: str
    content: str
    created_at: datetime


class LeadConversationOut(BaseModel):
    id: UUID
    lead_id: UUID
    channel: str
    status: str
    offered_slots: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class LeadConversationDetailOut(LeadConversationOut):
    messages: list[LeadMessageOut] = Field(default_factory=list)


class AppointmentOut(BaseModel):
    id: UUID
    lead_id: UUID | None = None
    conversation_id: UUID | None = None
    contact_name: str | None = None
    contact_phone: str | None = None
    contact_email: str | None = None
    starts_at: datetime
    ends_at: datetime
    timezone: str
    status: str
    notes: str | None = None
    created_at: datetime


class LeadReplyOut(BaseModel):
    conversation: LeadConversationOut
    lead: LeadOut
    reply: str
    offered_slots: list[str]
    appointment: AppointmentOut | None = None


class AppointmentIn(BaseModel):
    starts_at: datetime
    lead_id: UUID | None = None
    conversation_id: UUID | None = None
    contact_name: str | None = None
    contact_phone: str | None = None
    contact_email: str | None = None
    notes: str | None = None
    idempotency_key: str | None = None


class RescheduleIn(BaseModel):
    starts_at: datetime


class BookingSettingsIn(BaseModel):
    timezone: str | None = None
    slot_minutes: int | None = Field(default=None, ge=5, le=240)
    buffer_minutes: int | None = Field(default=None, ge=0, le=120)
    lead_time_minutes: int | None = Field(default=None, ge=0)
    working_hours: dict[str, list[list[str]]] | None = None
    holidays: list[str] | None = None


class BookingSettingsOut(BaseModel):
    timezone: str
    slot_minutes: int
    buffer_minutes: int
    lead_time_minutes: int
    working_hours: dict[str, Any]
    holidays: list[Any]


class AvailabilityOut(BaseModel):
    timezone: str
    slots: list[str]
