"""Invoice extraction: text-layer PDFs, scanned PDFs and photos.

The model only ever returns the `InvoiceExtraction` schema. Whatever it says is
then checked by `invoice_validation` — arithmetic in code, not trust in the AI.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..schemas_invoice import InvoiceExtraction
from . import llm_gateway

MIN_TEXT_CHARS = 40

SYSTEM_PROMPT = (
    "You are a meticulous invoice data extractor. Read only what is printed on the "
    "document. Never invent, guess or calculate a value that is not shown. If a field "
    "is not printed, return null. For every field you fill, put a short verbatim "
    "snippet from the document in `evidence` and your 0-1 certainty in `confidence`. "
    "Return dates as YYYY-MM-DD. Return `currency` as a 3-letter ISO code (INR, USD, "
    "EUR ...). Put line items in `line_items` in printed order, with quantity, unit "
    "price and line total as numbers. Use `gstin`, `hsn_sac`, `cgst`, `sgst` and "
    "`igst` only when they are actually printed."
)


class InvoiceExtractionError(RuntimeError):
    pass


@dataclass
class ExtractionOutcome:
    data: InvoiceExtraction
    input_mode: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_micros: int
    usage_id: int | None
    request_id: str


def extract_pdf_text(data: bytes, max_pages: int = 10) -> str:
    """Text layer of a PDF, or '' when the PDF is a scan (no text layer)."""
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover - dependency is in requirements.txt
        return ""
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "") for page in reader.pages[:max_pages]]
        return "\n".join(pages).strip()
    except Exception:
        return ""


def render_pdf_first_page_png(data: bytes) -> bytes | None:
    """Render page 1 of a scanned PDF to PNG so a vision model can read it."""
    try:
        import pymupdf as fitz  # PyMuPDF
    except ImportError:  # pragma: no cover
        return None
    try:
        doc = fitz.open(stream=data, filetype="pdf")
        if doc.page_count == 0:
            return None
        pix = doc.load_page(0).get_pixmap(dpi=150)
        png = pix.tobytes("png")
        doc.close()
        return png
    except Exception:
        return None


def extract_invoice(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    filename: str,
    content_type: str,
    raw_bytes: bytes,
    model: str | None = None,
) -> ExtractionOutcome:
    is_pdf = content_type == "application/pdf" or filename.lower().endswith(".pdf")
    text = extract_pdf_text(raw_bytes) if is_pdf else ""

    if len(text) >= MIN_TEXT_CHARS:
        result = llm_gateway.generate_structured_output(
            session,
            organization_id=organization_id,
            workspace_id=workspace_id,
            target_schema=InvoiceExtraction,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=f"Document: {filename}\n\nExtracted text:\n{text}",
            model=model,
            metadata={"module": "invoice", "input_mode": "text"},
            max_output_tokens=2000,
        )
        input_mode = "text"
    else:
        # No text layer: it is a scan or a photo. Send the page as an image.
        if is_pdf:
            png = render_pdf_first_page_png(raw_bytes)
            if png is None:
                raise InvoiceExtractionError(
                    "This PDF has no text layer and page 1 could not be rendered. "
                    "Upload a photo or a text-based PDF."
                )
            image_bytes, media_type = png, "image/png"
            input_mode = "pdf_image"
        else:
            image_bytes, media_type = raw_bytes, (content_type or "image/png")
            input_mode = "image"

        result = llm_gateway.generate_structured_output(
            session,
            organization_id=organization_id,
            workspace_id=workspace_id,
            target_schema=InvoiceExtraction,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=f"Document: {filename}\n\nExtract the invoice from this document image.",
            model=model,
            metadata={"module": "invoice", "input_mode": input_mode},
            max_output_tokens=2000,
            images=[(image_bytes, media_type)],
        )

    return ExtractionOutcome(
        data=result.data,  # type: ignore[arg-type]
        input_mode=input_mode,
        provider=result.provider,
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cost_micros=result.cost_micros,
        usage_id=result.usage_id,
        request_id=result.request_id,
    )
