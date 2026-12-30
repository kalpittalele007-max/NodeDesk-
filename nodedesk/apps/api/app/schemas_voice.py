from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class VoiceSettingsIn(BaseModel):
    enabled: bool | None = None
    greeting: str | None = Field(default=None, min_length=2, max_length=600)
    voice: str | None = None
    language: str | None = None
    recording_disclosure: str | None = None
    require_consent: bool | None = None
    transfer_number: str | None = None
    max_call_seconds: int | None = Field(default=None, ge=30, le=3600)


class VoiceSettingsOut(BaseModel):
    enabled: bool
    greeting: str
    voice: str
    language: str
    recording_disclosure: str
    require_consent: bool
    transfer_number: str | None = None
    max_call_seconds: int


class CallOut(BaseModel):
    id: UUID
    provider: str
    provider_call_id: str | None = None
    direction: str
    from_number: str | None = None
    to_number: str | None = None
    started_at: datetime
    ended_at: datetime | None = None
    duration_seconds: int | None = None
    outcome: str
    consent: str
    handoff: bool
    appointment_id: UUID | None = None
    lead_conversation_id: UUID | None = None
    error: str | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)


class TranscriptOut(BaseModel):
    id: int
    role: str
    content: str
    at_ms: int | None = None
    created_at: datetime


class CallDetailOut(CallOut):
    transcript: list[TranscriptOut] = Field(default_factory=list)


class StartCallIn(BaseModel):
    from_number: str | None = None
    to_number: str | None = None
    provider_call_id: str | None = None
    provider: str = "livekit"


class StartCallOut(BaseModel):
    call_id: UUID
    greeting: str
    voice: str
    language: str
    consent: str


class TurnIn(BaseModel):
    caller_text: str = Field(min_length=1)
    ttfa_ms: int | None = Field(default=None, ge=0)
    turn_ms: int | None = Field(default=None, ge=0)
    consent: str | None = Field(default=None, pattern="^(granted|declined)$")


class TurnOut(BaseModel):
    reply: str
    ended: bool
    outcome: str
    handoff: bool
    appointment_id: UUID | None = None


class EndCallIn(BaseModel):
    outcome: str | None = None
    duration_seconds: int | None = Field(default=None, ge=0)
    error: str | None = None


class VoiceMetricsOut(BaseModel):
    days: int
    calls: int
    answered: int
    booked: int
    handoff: int
    failed: int
    missed: int
    consent_declined: int
    booking_completion_rate: float
    ttfa_p50_ms: int | None = None
    ttfa_p95_ms: int | None = None
    turn_p50_ms: int | None = None
    turn_p95_ms: int | None = None
    turns_measured: int
