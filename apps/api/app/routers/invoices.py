from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_invoice import (
    DocumentOut,
    InvoiceOut,
    InvoiceUpdate,
)
from ..services import invoices as invoices_service

router = APIRouter(tags=["invoices"])

MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB
ALLOWED_TYPES = {"application/pdf", "image/png", "image/jpeg", "image/webp", "image/heic"}


@router.post("/workspaces/{workspace_id}/documents", response_model=DocumentOut, status_code=201)
async def upload_document(
    workspace_id: UUID,
    file: UploadFile = File(...),
    kind: str = Form("invoice"),
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> DocumentOut:
    data = await file.read()
    if len(data) == 0:
        raise HTTPException(status_code=422, detail="The uploaded file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File is larger than 15 MB")
    content_type = (file.content_type or "application/octet-stream").lower()
    if content_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=415, detail=f"Unsupported file type: {content_type}")

    doc = invoices_service.upload_document(
        session,
        organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id),
        filename=file.filename or "upload.bin",
        content_type=content_type,
        data=data,
        kind=kind if kind in ("invoice", "receipt", "other") else "invoice",
        uploaded_by=str(user.id),
    )
    return DocumentOut(**doc)


@router.get("/workspaces/{workspace_id}/documents", response_model=list[DocumentOut])
def list_documents(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[DocumentOut]:
    return [DocumentOut(**d) for d in invoices_service.list_documents(session, str(workspace_id))]


@router.post("/documents/{document_id}/extract", response_model=InvoiceOut, status_code=201)
def extract_document(
    document_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> InvoiceOut:
    doc = invoices_service.get_document(session, str(document_id))
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    try:
        invoice = invoices_service.process_document(
            session,
            organization_id=str(doc["organization_id"]),
            workspace_id=str(doc["workspace_id"]),
            document_id=str(document_id),
            actor_user_id=str(user.id),
        )
    except invoices_service.InvoiceError as exc:
        # Keep the failed attempt and the document status on record before
        # answering: the request transaction is rolled back by the dependency.
        session.commit()
        raise HTTPException(status_code=422, detail=str(exc))
    return InvoiceOut(**invoice)


@router.get("/workspaces/{workspace_id}/invoices", response_model=list[InvoiceOut])
def list_invoices(
    workspace_id: UUID,
    status: str | None = Query(default=None),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[InvoiceOut]:
    return [InvoiceOut(**i) for i in invoices_service.list_invoices(session, str(workspace_id), status)]


@router.get("/workspaces/{workspace_id}/invoices/export.csv")
def export_invoices(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> Response:
    csv_text = invoices_service.export_validated_csv(session, str(workspace_id))
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="nodedesk-invoices.csv"'},
    )


@router.get("/invoices/{invoice_id}", response_model=InvoiceOut)
def get_invoice(
    invoice_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> InvoiceOut:
    invoice = invoices_service.get_invoice(session, str(invoice_id))
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return InvoiceOut(**invoice)


@router.patch("/invoices/{invoice_id}", response_model=InvoiceOut)
def update_invoice(
    invoice_id: UUID,
    payload: InvoiceUpdate,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> InvoiceOut:
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("lines") is not None:
        changes["lines"] = [dict(line) for line in changes["lines"]]
    try:
        invoice = invoices_service.update_invoice(session, str(invoice_id), changes, str(user.id))
    except invoices_service.InvoiceNotFound:
        raise HTTPException(status_code=404, detail="Invoice not found")
    except invoices_service.InvoiceStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return InvoiceOut(**invoice)


@router.post("/invoices/{invoice_id}/validate", response_model=InvoiceOut)
def validate_invoice(
    invoice_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> InvoiceOut:
    try:
        invoice = invoices_service.mark_validated(session, str(invoice_id), str(user.id))
    except invoices_service.InvoiceNotFound:
        raise HTTPException(status_code=404, detail="Invoice not found")
    except invoices_service.InvoiceStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return InvoiceOut(**invoice)


@router.post("/invoices/{invoice_id}/reject", response_model=InvoiceOut)
def reject_invoice(
    invoice_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> InvoiceOut:
    try:
        invoice = invoices_service.reject_invoice(session, str(invoice_id), str(user.id))
    except invoices_service.InvoiceNotFound:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return InvoiceOut(**invoice)
