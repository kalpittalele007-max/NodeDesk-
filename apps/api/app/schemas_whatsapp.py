from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class ChannelIn(BaseModel):
    phone_number_id: str = Field(min_length=3, max_length=60)
    display_number: str | None = None


class ChannelOut(BaseModel):
    id: UUID
    phone_number_id: str
    display_number: str | None = None
    status: str
    created_at: datetime


class WhatsAppMessageOut(BaseModel):
    id: int
    wa_message_id: str | None = None
    phone: str
    direction: str
    type: str
    body: str | None = None
    template_name: str | None = None
    status: str
    error: str | None = None
    created_at: datetime


class ContactOut(BaseModel):
    id: UUID
    phone: str
    name: str | None = None
    consent: str
    last_inbound_at: datetime | None = None
    created_at: datetime


class ConsentIn(BaseModel):
    consent: str = Field(pattern="^(opted_in|opted_out|unknown)$")


class TemplateIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    language: str = "en"
    category: str = "utility"
    body: str = Field(min_length=2)
    status: str = Field(default="approved", pattern="^(approved|pending|rejected)$")


class TemplateOut(BaseModel):
    id: UUID
    name: str
    language: str
    category: str
    body: str
    status: str
    created_at: datetime


class SendIn(BaseModel):
    phone: str = Field(min_length=6)
    body: str | None = None
    template_name: str | None = None
    conversation_id: UUID | None = None


class SendOut(BaseModel):
    id: int
    phone: str
    direction: str
    type: str
    status: str
    body: str | None = None
    template_name: str | None = None
    wa_message_id: str | None = None
    error: str | None = None
    created_at: datetime


class WebhookResultOut(BaseModel):
    status: str
    processed: int
    duplicates: int
    statuses: int
    errors: list[str] = Field(default_factory=list)
