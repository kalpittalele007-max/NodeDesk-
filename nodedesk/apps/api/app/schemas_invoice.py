from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# What the model must return (validated by the gateway before we ever see it)
# ---------------------------------------------------------------------------


class ExtractedLineItem(BaseModel):
    description: str | None = None
    hsn_sac: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    tax_rate: float | None = None
    line_total: float | None = None


class InvoiceExtraction(BaseModel):
    """Structured invoice extraction. Every field may be null when not printed.

    `confidence` is the model's own estimate per field; `evidence` is the short
    verbatim snippet the value was read from. Neither is treated as proof —
    deterministic checks in invoice_validation decide what needs review.
    """

    vendor_name: str | None = None
    invoice_number: str | None = None
    invoice_date: str | None = None
    due_date: str | None = None
    currency: str | None = None
    subtotal: float | None = None
    tax_total: float | None = None
    total: float | None = None
    cgst: float | None = None
    sgst: float | None = None
    igst: float | None = None
    gstin: str | None = None
    line_items: list[ExtractedLineItem] = Field(default_factory=list)
    confidence: dict[str, float] = Field(default_factory=dict)
    evidence: dict[str, str] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# API models
# ---------------------------------------------------------------------------


class DocumentOut(BaseModel):
    id: UUID
    workspace_id: UUID
    filename: str
    content_type: str
    size_bytes: int
    kind: str
    status: str
    created_at: datetime


class InvoiceLineOut(BaseModel):
    line_no: int
    description: str | None = None
    hsn_sac: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    tax_rate: float | None = None
    line_total: float | None = None


class InvoiceLineInput(BaseModel):
    description: str | None = None
    hsn_sac: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    tax_rate: float | None = None
    line_total: float | None = None


class InvoiceOut(BaseModel):
    id: UUID
    workspace_id: UUID
    document_id: UUID | None = None
    vendor_name: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    subtotal: float | None = None
    tax_total: float | None = None
    total: float | None = None
    cgst: float | None = None
    sgst: float | None = None
    igst: float | None = None
    gstin: str | None = None
    confidence: dict[str, Any] = Field(default_factory=dict)
    evidence: dict[str, Any] = Field(default_factory=dict)
    validation: list[Any] = Field(default_factory=list)
    validation_status: str
    status: str
    approval_id: UUID | None = None
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    lines: list[InvoiceLineOut] = Field(default_factory=list)
    document: DocumentOut | None = None
    document_url: str | None = None
    history: list["ExtractionHistoryOut"] = Field(default_factory=list)


class InvoiceUpdate(BaseModel):
    vendor_name: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    subtotal: float | None = None
    tax_total: float | None = None
    total: float | None = None
    cgst: float | None = None
    sgst: float | None = None
    igst: float | None = None
    gstin: str | None = None
    lines: list[InvoiceLineInput] | None = None


class ExtractionHistoryOut(BaseModel):
    id: int
    attempt: int
    provider: str | None = None
    model: str | None = None
    input_mode: str
    status: str
    error: str | None = None
    created_at: datetime


InvoiceOut.model_rebuild()
