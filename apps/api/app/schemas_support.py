from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# What the model must return (validated by the gateway)
# ---------------------------------------------------------------------------


class Citation(BaseModel):
    chunk_id: int
    quote: str | None = None


class SupportAnswer(BaseModel):
    """Structured support reply. Citations must be chunk ids from the context."""

    answer: str
    supported: bool = True
    citations: list[Citation] = Field(default_factory=list)
    escalate: bool = False
    escalation_reason: str | None = None
    category: str = "general"
    confidence: float = 0.0


# ---------------------------------------------------------------------------
# API models — knowledge base
# ---------------------------------------------------------------------------


class SourceCreate(BaseModel):
    kind: str = "faq"
    title: str = Field(min_length=2, max_length=160)


class SourceOut(BaseModel):
    id: UUID
    kind: str
    title: str
    status: str
    created_at: datetime


class KnowledgeDocumentOut(BaseModel):
    id: UUID
    source_id: UUID | None = None
    title: str
    content_type: str
    status: str
    version: int
    chunk_count: int
    error: str | None = None
    created_at: datetime


class TextDocumentIn(BaseModel):
    source_id: UUID | None = None
    title: str = Field(min_length=2, max_length=200)
    text: str = Field(min_length=1)


class RetrievedChunkOut(BaseModel):
    chunk_id: int
    document_id: UUID
    document_title: str
    chunk_index: int
    content: str
    source_kind: str | None = None
    score: float
    similarity: float | None = None
    keyword_rank: int | None = None
    vector_rank: int | None = None


class CitationOut(BaseModel):
    chunk_id: int
    document_title: str | None = None
    chunk_index: int | None = None
    quote: str | None = None


class TestQueryIn(BaseModel):
    question: str = Field(min_length=2)
    limit: int | None = Field(default=None, ge=1, le=20)


class TestQueryOut(BaseModel):
    question: str
    answer: str
    supported: bool
    escalate: bool
    escalation_reason: str | None = None
    category: str
    confidence: float
    citations: list[CitationOut]
    retrieved: list[RetrievedChunkOut]


# ---------------------------------------------------------------------------
# API models — support conversations
# ---------------------------------------------------------------------------


class ConversationCreate(BaseModel):
    channel: str = "widget"
    customer_ref: str | None = None
    subject: str | None = None
    message: str = Field(min_length=1)


class MessageIn(BaseModel):
    message: str = Field(min_length=1)


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    citations: list[Any]
    grounded: bool | None = None
    confidence: float | None = None
    created_at: datetime


class ConversationOut(BaseModel):
    id: UUID
    channel: str
    customer_ref: str | None = None
    subject: str | None = None
    status: str
    assigned_to: UUID | None = None
    created_at: datetime
    updated_at: datetime


class ConversationDetailOut(ConversationOut):
    messages: list[MessageOut] = Field(default_factory=list)


class ConversationReplyOut(BaseModel):
    conversation: ConversationOut
    messages: list[MessageOut]
