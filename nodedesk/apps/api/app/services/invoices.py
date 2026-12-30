"""Module 1 — Invoice & Document Processor.

Upload -> extract (LLM gateway, schema-validated) -> validate (deterministic
code) -> review (human edits) -> validate or approve -> export.

Nothing here treats the model's confidence as proof: `invoice_validation`
decides whether a document needs a human, and every field stays editable.
"""
from __future__ import annotations

import csv
import io
import json
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from . import approvals as approvals_service
from . import audit, invoice_extraction, invoice_validation, storage


class InvoiceError(Exception):
    pass


class InvoiceNotFound(InvoiceError):
    pass


class InvoiceStateError(InvoiceError):
    pass


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------


def upload_document(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    filename: str,
    content_type: str,
    data: bytes,
    kind: str = "invoice",
    uploaded_by: str | None = None,
) -> dict:
    key = storage.make_key(organization_id, workspace_id, filename)
    storage.get_storage().put(key, data, content_type)

    doc_id = uuid4()
    row = session.execute(
        text(
            "insert into public.documents "
            "(id, organization_id, workspace_id, filename, content_type, size_bytes, storage_key, kind, uploaded_by) "
            "values (:id, :org, :ws, :filename, :ct, :size, :key, :kind, :by) returning *"
        ),
        {
            "id": str(doc_id), "org": str(organization_id), "ws": str(workspace_id),
            "filename": filename, "ct": content_type, "size": len(data),
            "key": key, "kind": kind, "by": str(uploaded_by) if uploaded_by else None,
        },
    ).mappings().one()

    audit.write_audit(
        session, organization_id=organization_id, workspace_id=workspace_id,
        actor_user_id=uploaded_by, action="document.uploaded", entity_type="document",
        entity_id=str(doc_id), metadata={"filename": filename, "size_bytes": len(data)},
    )
    return dict(row)


def get_document(session: Session, document_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.documents where id = :id"), {"id": str(document_id)}
    ).mappings().first()
    return dict(row) if row else None


def list_documents(session: Session, workspace_id: str, limit: int = 100) -> list[dict]:
    rows = session.execute(
        text("select * from public.documents where workspace_id = :ws order by created_at desc limit :limit"),
        {"ws": str(workspace_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Reading invoices
# ---------------------------------------------------------------------------


def _lines(session: Session, invoice_id: str) -> list[dict]:
    rows = session.execute(
        text("select line_no, description, hsn_sac, quantity, unit_price, tax_rate, line_total "
             "from public.invoice_lines where invoice_id = :id order by line_no"),
        {"id": str(invoice_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def _history(session: Session, invoice_id: str) -> list[dict]:
    rows = session.execute(
        text("select id, attempt, provider, model, input_mode, status, error, created_at "
             "from public.invoice_extractions where invoice_id = :id order by attempt desc"),
        {"id": str(invoice_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def get_invoice(session: Session, invoice_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.invoices where id = :id"), {"id": str(invoice_id)}
    ).mappings().first()
    if row is None:
        return None
    invoice = dict(row)
    invoice["lines"] = _lines(session, invoice_id)
    doc = get_document(session, invoice["document_id"]) if invoice["document_id"] else None
    invoice["document"] = doc
    invoice["document_url"] = (
        f"/files/{storage.sign_object_token(doc['storage_key'], doc['content_type'])}" if doc else None
    )
    invoice["history"] = _history(session, invoice_id)
    return invoice


def list_invoices(session: Session, workspace_id: str, status: str | None = None,
                  limit: int = 100) -> list[dict]:
    if status:
        rows = session.execute(
            text("select * from public.invoices where workspace_id = :ws and status = :status "
                 "order by created_at desc limit :limit"),
            {"ws": str(workspace_id), "status": status, "limit": limit},
        ).mappings().all()
    else:
        rows = session.execute(
            text("select * from public.invoices where workspace_id = :ws order by created_at desc limit :limit"),
            {"ws": str(workspace_id), "limit": limit},
        ).mappings().all()
    return [dict(r) for r in rows]


def _existing_numbers(session: Session, workspace_id: str, exclude_invoice_id: str | None = None) -> set[str]:
    rows = session.execute(
        text("select invoice_number from public.invoices "
             "where workspace_id = :ws and invoice_number is not null and id <> :exclude"),
        {"ws": str(workspace_id), "exclude": str(exclude_invoice_id) if exclude_invoice_id else "00000000-0000-0000-0000-000000000000"},
    ).all()
    return {str(r[0]).strip().lower() for r in rows if r[0]}


# ---------------------------------------------------------------------------
# Processing
# ---------------------------------------------------------------------------


def _insert_lines(session: Session, invoice_id: str, organization_id: str, workspace_id: str,
                  lines: list[dict]) -> None:
    for i, line in enumerate(lines, start=1):
        session.execute(
            text(
                "insert into public.invoice_lines "
                "(invoice_id, organization_id, workspace_id, line_no, description, hsn_sac, "
                " quantity, unit_price, tax_rate, line_total) "
                "values (:inv, :org, :ws, :n, :desc, :hsn, :qty, :price, :rate, :total)"
            ),
            {
                "inv": str(invoice_id), "org": str(organization_id), "ws": str(workspace_id),
                "n": i, "desc": line.get("description"), "hsn": line.get("hsn_sac"),
                "qty": line.get("quantity"), "price": line.get("unit_price"),
                "rate": line.get("tax_rate"), "total": line.get("line_total"),
            },
        )


def _replace_lines(session: Session, invoice_id: str, organization_id: str, workspace_id: str,
                   lines: list[dict]) -> None:
    session.execute(text("delete from public.invoice_lines where invoice_id = :id"), {"id": str(invoice_id)})
    _insert_lines(session, invoice_id, organization_id, workspace_id, lines)


def _record_attempt(session: Session, *, invoice_id: str | None, document_id: str | None,
                    organization_id: str, workspace_id: str, attempt: int,
                    input_mode: str, status: str, provider: str | None = None,
                    model: str | None = None, raw_output: dict | None = None,
                    confidence: dict | None = None, validation: list | None = None,
                    error: str | None = None) -> None:
    session.execute(
        text(
            "insert into public.invoice_extractions "
            "(invoice_id, document_id, organization_id, workspace_id, attempt, provider, model, "
            " input_mode, raw_output, confidence, validation, status, error) "
            "values (:inv, :doc, :org, :ws, :attempt, :provider, :model, :mode, "
            " cast(:raw as jsonb), cast(:conf as jsonb), cast(:val as jsonb), :status, :error)"
        ),
        {
            "inv": str(invoice_id) if invoice_id else None,
            "doc": str(document_id) if document_id else None,
            "org": str(organization_id), "ws": str(workspace_id), "attempt": attempt,
            "provider": provider, "model": model, "mode": input_mode,
            "raw": json.dumps(raw_output) if raw_output is not None else None,
            "conf": json.dumps(confidence) if confidence is not None else None,
            "val": json.dumps(validation) if validation is not None else None,
            "status": status, "error": error,
        },
    )


def process_document(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    document_id: str,
    actor_user_id: str | None = None,
    model: str | None = None,
) -> dict:
    """Run the extraction pipeline for one uploaded document.

    Creates the invoice, its lines, a processing-history row and — when the
    deterministic checks fail — an entry in the shared approval queue.
    """
    doc = get_document(session, document_id)
    if doc is None:
        raise InvoiceNotFound("document not found")

    raw_bytes = storage.get_storage().get(doc["storage_key"])
    attempt = int(session.execute(
        text("select count(*) from public.invoice_extractions where document_id = :d"),
        {"d": str(document_id)},
    ).scalar()) + 1

    session.execute(
        text("update public.documents set status = 'processing', updated_at = now() where id = :id"),
        {"id": str(document_id)},
    )

    try:
        outcome = invoice_extraction.extract_invoice(
            session,
            organization_id=organization_id,
            workspace_id=workspace_id,
            filename=doc["filename"],
            content_type=doc["content_type"],
            raw_bytes=raw_bytes,
            model=model,
        )
    except Exception as exc:
        _record_attempt(
            session, invoice_id=None, document_id=document_id, organization_id=organization_id,
            workspace_id=workspace_id, attempt=attempt, input_mode="text", status="failed",
            error=str(exc)[:1000],
        )
        session.execute(
            text("update public.documents set status = 'failed', updated_at = now() where id = :id"),
            {"id": str(document_id)},
        )
        raise InvoiceError(f"extraction failed: {exc}") from exc

    data = outcome.data
    invoice_id = str(uuid4())
    invoice_date = invoice_validation.parse_date(data.invoice_date)
    due_date = invoice_validation.parse_date(data.due_date)

    session.execute(
        text(
            "insert into public.invoices "
            "(id, organization_id, workspace_id, document_id, vendor_name, invoice_number, "
            " invoice_date, due_date, currency, subtotal, tax_total, total, cgst, sgst, igst, gstin, "
            " confidence, evidence) "
            "values (:id, :org, :ws, :doc, :vendor, :number, :inv_date, :due_date, :currency, "
            " :subtotal, :tax_total, :total, :cgst, :sgst, :igst, :gstin, "
            " cast(:confidence as jsonb), cast(:evidence as jsonb))"
        ),
        {
            "id": invoice_id, "org": str(organization_id), "ws": str(workspace_id),
            "doc": str(document_id), "vendor": data.vendor_name, "number": data.invoice_number,
            "inv_date": invoice_date, "due_date": due_date, "currency": data.currency,
            "subtotal": data.subtotal, "tax_total": data.tax_total, "total": data.total,
            "cgst": data.cgst, "sgst": data.sgst, "igst": data.igst, "gstin": data.gstin,
            "confidence": json.dumps(data.confidence), "evidence": json.dumps(data.evidence),
        },
    )

    lines = [item.model_dump() for item in data.line_items]
    _insert_lines(session, invoice_id, organization_id, workspace_id, lines)

    invoice_dict = {
        "vendor_name": data.vendor_name, "invoice_number": data.invoice_number,
        "invoice_date": invoice_date, "due_date": due_date, "currency": data.currency,
        "subtotal": data.subtotal, "tax_total": data.tax_total, "total": data.total,
        "cgst": data.cgst, "sgst": data.sgst, "igst": data.igst, "gstin": data.gstin,
    }
    checks = invoice_validation.validate_invoice(
        invoice_dict, lines,
        existing_numbers=_existing_numbers(session, workspace_id, exclude_invoice_id=invoice_id),
        confidence=data.confidence,
    )
    validation_status = invoice_validation.summarise(checks)
    needs_review = invoice_validation.has_failures(checks)
    status = "needs_review" if needs_review else "extracted"

    session.execute(
        text(
            "update public.invoices set validation = cast(:val as jsonb), validation_status = :vs, "
            "status = :status, updated_at = now() where id = :id"
        ),
        {"val": json.dumps(checks), "vs": validation_status, "status": status, "id": invoice_id},
    )

    _record_attempt(
        session, invoice_id=invoice_id, document_id=document_id, organization_id=organization_id,
        workspace_id=workspace_id, attempt=attempt, input_mode=outcome.input_mode,
        status="succeeded", provider=outcome.provider, model=outcome.model,
        raw_output=data.model_dump(mode="json"), confidence=data.confidence, validation=checks,
    )

    approval_id = None
    if needs_review:
        errors = invoice_validation.has_errors(checks)
        failed = [c["message"] for c in checks if not c["ok"]][:3]
        approval = approvals_service.create_approval(
            session,
            organization_id=organization_id,
            workspace_id=workspace_id,
            module="invoice",
            title=f"Review invoice {data.invoice_number or data.vendor_name or doc['filename']}",
            summary=" ".join(failed) if failed else "Extraction needs a human check.",
            proposed_action={
                "action": "accept_invoice",
                "invoice_id": invoice_id,
                "document_id": str(document_id),
            },
            validation=checks,
            risk_level="high" if errors else "medium",
            priority="high" if errors else "normal",
            requested_by="invoice-processor",
            source_type="invoice",
            source_id=invoice_id,
        )
        approval_id = approval["id"]
        session.execute(
            text("update public.invoices set approval_id = :a where id = :id"),
            {"a": str(approval_id), "id": invoice_id},
        )

    session.execute(
        text("update public.documents set status = :status, updated_at = now() where id = :id"),
        {"status": "needs_review" if needs_review else "extracted", "id": str(document_id)},
    )
    audit.write_audit(
        session, organization_id=organization_id, workspace_id=workspace_id,
        actor_user_id=actor_user_id, action="invoice.extracted", entity_type="invoice",
        entity_id=invoice_id,
        metadata={"validation_status": validation_status, "status": status,
                  "attempt": attempt, "input_mode": outcome.input_mode},
    )

    invoice = get_invoice(session, invoice_id)
    assert invoice is not None
    return invoice


# ---------------------------------------------------------------------------
# Human review: edit, validate, reject
# ---------------------------------------------------------------------------


def update_invoice(session: Session, invoice_id: str, changes: dict[str, Any],
                   actor_user_id: str | None = None) -> dict:
    invoice = get_invoice(session, invoice_id)
    if invoice is None:
        raise InvoiceNotFound("invoice not found")
    if invoice["status"] == "validated":
        raise InvoiceStateError("a validated invoice cannot be edited; reject it and re-extract instead")

    fields = ("vendor_name", "invoice_number", "invoice_date", "due_date", "currency",
              "subtotal", "tax_total", "total", "cgst", "sgst", "igst", "gstin")
    updates = {k: changes[k] for k in fields if k in changes and changes[k] is not None}
    if "invoice_date" in updates:
        updates["invoice_date"] = invoice_validation.parse_date(updates["invoice_date"])
    if "due_date" in updates:
        updates["due_date"] = invoice_validation.parse_date(updates["due_date"])

    if updates:
        sets = ", ".join(f"{k} = :{k}" for k in updates)
        session.execute(
            text(f"update public.invoices set {sets}, updated_at = now() where id = :id"),
            {**updates, "id": str(invoice_id)},
        )

    if changes.get("lines") is not None:
        _replace_lines(session, invoice_id, invoice["organization_id"], invoice["workspace_id"],
                       changes["lines"])

    invoice = get_invoice(session, invoice_id)
    assert invoice is not None
    checks = invoice_validation.validate_invoice(
        invoice, invoice["lines"],
        existing_numbers=_existing_numbers(session, invoice["workspace_id"], exclude_invoice_id=invoice_id),
        confidence=invoice["confidence"] or {},
    )
    validation_status = invoice_validation.summarise(checks)
    status = "needs_review" if invoice_validation.has_failures(checks) else "extracted"

    session.execute(
        text("update public.invoices set validation = cast(:val as jsonb), validation_status = :vs, "
             "status = :status, updated_at = now() where id = :id"),
        {"val": json.dumps(checks), "vs": validation_status, "status": status, "id": str(invoice_id)},
    )
    audit.write_audit(
        session, organization_id=invoice["organization_id"], workspace_id=invoice["workspace_id"],
        actor_user_id=actor_user_id, action="invoice.edited", entity_type="invoice",
        entity_id=invoice_id, metadata={"fields": sorted(updates)},
    )

    updated = get_invoice(session, invoice_id)
    assert updated is not None
    return updated


def mark_validated(session: Session, invoice_id: str, actor_user_id: str | None,
                   force: bool = False) -> dict:
    invoice = get_invoice(session, invoice_id)
    if invoice is None:
        raise InvoiceNotFound("invoice not found")
    if invoice["status"] == "rejected":
        raise InvoiceStateError("a rejected invoice cannot be validated")
    if not force and invoice_validation.has_errors(invoice["validation"] or []):
        raise InvoiceStateError(
            "the invoice still has failed error-level checks; fix them or approve it from the queue"
        )

    session.execute(
        text("update public.invoices set status = 'validated', reviewed_by = :by, "
             "reviewed_at = now(), updated_at = now() where id = :id"),
        {"by": str(actor_user_id) if actor_user_id else None, "id": str(invoice_id)},
    )
    if invoice["document_id"]:
        session.execute(
            text("update public.documents set status = 'validated', updated_at = now() where id = :id"),
            {"id": str(invoice["document_id"])},
        )

    if invoice["approval_id"]:
        approval = approvals_service.get_request(session, str(invoice["approval_id"]))
        if approval and approval["status"] in approvals_service.APPROVABLE_STATUSES:
            approvals_service.decide(
                session, request_id=str(invoice["approval_id"]), actor_user_id=actor_user_id,
                decision="approve", note="Validated from the invoice review screen",
            )

    audit.write_audit(
        session, organization_id=invoice["organization_id"], workspace_id=invoice["workspace_id"],
        actor_user_id=actor_user_id, action="invoice.validated", entity_type="invoice",
        entity_id=invoice_id,
    )
    updated = get_invoice(session, invoice_id)
    assert updated is not None
    return updated


def reject_invoice(session: Session, invoice_id: str, actor_user_id: str | None,
                   reason: str | None = None) -> dict:
    invoice = get_invoice(session, invoice_id)
    if invoice is None:
        raise InvoiceNotFound("invoice not found")
    session.execute(
        text("update public.invoices set status = 'rejected', reviewed_by = :by, "
             "reviewed_at = now(), updated_at = now() where id = :id"),
        {"by": str(actor_user_id) if actor_user_id else None, "id": str(invoice_id)},
    )
    if invoice["approval_id"]:
        approval = approvals_service.get_request(session, str(invoice["approval_id"]))
        if approval and approval["status"] in approvals_service.APPROVABLE_STATUSES:
            approvals_service.decide(
                session, request_id=str(invoice["approval_id"]), actor_user_id=actor_user_id,
                decision="reject", note=reason or "Rejected from the invoice review screen",
            )
    audit.write_audit(
        session, organization_id=invoice["organization_id"], workspace_id=invoice["workspace_id"],
        actor_user_id=actor_user_id, action="invoice.rejected", entity_type="invoice",
        entity_id=invoice_id, metadata={"reason": reason},
    )
    updated = get_invoice(session, invoice_id)
    assert updated is not None
    return updated


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


def export_validated_csv(session: Session, workspace_id: str) -> str:
    rows = session.execute(
        text(
            "select invoice_number, vendor_name, invoice_date, due_date, currency, subtotal, "
            "tax_total, total, cgst, sgst, igst, gstin, reviewed_at "
            "from public.invoices where workspace_id = :ws and status = 'validated' "
            "order by invoice_date nulls last, created_at"
        ),
        {"ws": str(workspace_id)},
    ).mappings().all()

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["invoice_number", "vendor_name", "invoice_date", "due_date", "currency",
                     "subtotal", "tax_total", "total", "cgst", "sgst", "igst", "gstin", "validated_at"])
    for row in rows:
        writer.writerow([
            row["invoice_number"], row["vendor_name"],
            row["invoice_date"].isoformat() if row["invoice_date"] else "",
            row["due_date"].isoformat() if row["due_date"] else "",
            row["currency"], row["subtotal"], row["tax_total"], row["total"],
            row["cgst"], row["sgst"], row["igst"], row["gstin"],
            row["reviewed_at"].isoformat() if row["reviewed_at"] else "",
        ])
    return buffer.getvalue()
