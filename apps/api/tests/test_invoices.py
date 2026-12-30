from __future__ import annotations

import json

from app.services import llm_gateway
from helpers import auth, create_org, create_workspace, signup, tenant_session

PDF_TEXT = (
    "INVOICE Acme Supplies Pvt Ltd INV-1042 Date 2026-01-05 Due 2026-02-05 "
    "GSTIN 27AAPFU0939F1ZV Design work 2 x 400 = 800 Hosting 1 x 200 = 200 "
    "Subtotal 1000 CGST 90 SGST 90 Total 1180 INR"
)

VALID_EXTRACTION = {
    "vendor_name": "Acme Supplies Pvt Ltd",
    "invoice_number": "INV-1042",
    "invoice_date": "2026-01-05",
    "due_date": "2026-02-05",
    "currency": "INR",
    "subtotal": 1000.0,
    "tax_total": 180.0,
    "total": 1180.0,
    "cgst": 90.0,
    "sgst": 90.0,
    "igst": 0.0,
    "gstin": "27AAPFU0939F1ZV",
    "line_items": [
        {"description": "Design work", "hsn_sac": "998314", "quantity": 2, "unit_price": 400,
         "tax_rate": 18, "line_total": 800},
        {"description": "Hosting", "hsn_sac": "998315", "quantity": 1, "unit_price": 200,
         "tax_rate": 18, "line_total": 200},
    ],
    "confidence": {"vendor_name": 0.95, "invoice_number": 0.98, "total": 0.92},
    "evidence": {"vendor_name": "Acme Supplies Pvt Ltd"},
}


def _pdf(text: str = PDF_TEXT) -> bytes:
    import pymupdf as fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=9)
    data = doc.tobytes()
    doc.close()
    return data


def _setup(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    return s, org, ws


def _upload(client, token, ws_id, data: bytes | None = None, filename: str = "invoice.pdf"):
    r = client.post(
        f"/workspaces/{ws_id}/documents",
        files={"file": (filename, data or _pdf(), "application/pdf")},
        headers=auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _extract(client, token, document_id: str, extraction: dict):
    llm_gateway.set_stub_response(json.dumps(extraction))
    try:
        return client.post(f"/documents/{document_id}/extract", headers=auth(token))
    finally:
        llm_gateway.set_stub_response(None)


def test_upload_and_extract_clean_invoice(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    doc = _upload(client, token, ws["id"])
    assert doc["status"] == "uploaded"

    r = _extract(client, token, doc["id"], VALID_EXTRACTION)
    assert r.status_code == 201, r.text
    invoice = r.json()

    assert invoice["vendor_name"] == "Acme Supplies Pvt Ltd"
    assert invoice["invoice_number"] == "INV-1042"
    assert invoice["total"] == 1180.0
    assert invoice["validation_status"] == "passed"
    assert invoice["status"] == "extracted"
    assert invoice["approval_id"] is None
    assert len(invoice["lines"]) == 2
    assert invoice["document_url"].startswith("/files/")
    assert invoice["history"][0]["attempt"] == 1
    assert invoice["history"][0]["status"] == "succeeded"
    assert invoice["evidence"]["vendor_name"] == "Acme Supplies Pvt Ltd"

    # the gateway metered the call
    usage = client.get(f"/workspaces/{ws['id']}/usage", headers=auth(token)).json()
    assert usage["requests"] == 1

    # the document moved on
    docs = client.get(f"/workspaces/{ws['id']}/documents", headers=auth(token)).json()
    assert docs[0]["status"] == "extracted"


def test_arithmetic_mismatch_goes_to_approval_queue_and_approval_validates(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    doc = _upload(client, token, ws["id"])

    bad = {**VALID_EXTRACTION, "total": 1300.0}
    r = _extract(client, token, doc["id"], bad)
    assert r.status_code == 201, r.text
    invoice = r.json()

    assert invoice["status"] == "needs_review"
    assert invoice["validation_status"] == "issues"
    assert invoice["approval_id"] is not None

    queue = client.get(f"/workspaces/{ws['id']}/approvals", headers=auth(token)).json()
    assert len(queue) == 1
    assert queue[0]["module"] == "invoice"
    assert queue[0]["source_type"] == "invoice"
    assert queue[0]["risk_level"] == "high"

    decided = client.post(
        f"/approvals/{queue[0]['id']}/decisions",
        json={"decision": "approve", "note": "checked against the PDF"},
        headers=auth(token),
    )
    assert decided.status_code == 200

    invoice_after = client.get(f"/invoices/{invoice['id']}", headers=auth(token)).json()
    assert invoice_after["status"] == "validated"
    assert invoice_after["reviewed_by"] == s["user"]["id"]


def test_missing_fields_and_bad_gstin_are_caught(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    doc = _upload(client, token, ws["id"])

    broken = {
        **VALID_EXTRACTION,
        "vendor_name": None,
        "invoice_number": None,
        "gstin": "NOT-A-GSTIN",
    }
    r = _extract(client, token, doc["id"], broken)
    assert r.status_code == 201
    invoice = r.json()

    failed = {c["code"] for c in invoice["validation"] if not c["ok"]}
    assert "required_fields" in failed
    assert "gstin_format" in failed
    assert invoice["status"] == "needs_review"


def test_human_edit_fixes_validation_then_validate_and_export(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    doc = _upload(client, token, ws["id"])

    bad = {**VALID_EXTRACTION, "total": 1300.0}
    invoice = _extract(client, token, doc["id"], bad).json()
    assert invoice["status"] == "needs_review"

    # cannot validate while an error-level check fails
    blocked = client.post(f"/invoices/{invoice['id']}/validate", headers=auth(token))
    assert blocked.status_code == 409

    edited = client.patch(
        f"/invoices/{invoice['id']}",
        json={"total": 1180.0, "vendor_name": "Acme Supplies Private Limited"},
        headers=auth(token),
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["validation_status"] == "passed"
    assert edited.json()["status"] == "extracted"

    validated = client.post(f"/invoices/{invoice['id']}/validate", headers=auth(token))
    assert validated.status_code == 200
    assert validated.json()["status"] == "validated"

    export = client.get(f"/workspaces/{ws['id']}/invoices/export.csv", headers=auth(token))
    assert export.status_code == 200
    assert "text/csv" in export.headers["content-type"]
    assert "INV-1042" in export.text
    assert "Acme Supplies Private Limited" in export.text


def test_duplicate_invoice_number_is_flagged(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    doc1 = _upload(client, token, ws["id"])
    _extract(client, token, doc1["id"], VALID_EXTRACTION)

    doc2 = _upload(client, token, ws["id"])
    second = _extract(client, token, doc2["id"], VALID_EXTRACTION).json()

    failed = {c["code"] for c in second["validation"] if not c["ok"]}
    assert "duplicate_invoice_number" in failed
    assert second["status"] == "needs_review"


def test_invoices_are_tenant_isolated(client):
    a, org_a, ws_a = _setup(client)
    b = signup(client)

    doc = _upload(client, a["access_token"], ws_a["id"])
    invoice = _extract(client, a["access_token"], doc["id"], VALID_EXTRACTION).json()

    assert client.get(f"/invoices/{invoice['id']}", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a['id']}/invoices", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a['id']}/documents", headers=auth(b["access_token"])).status_code == 404

    with tenant_session(b["user"]["id"]) as session:
        from sqlalchemy import text

        assert session.execute(text("select count(*) from invoices")).scalar() == 0
        assert session.execute(text("select count(*) from documents")).scalar() == 0


def test_failed_extraction_is_recorded(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    doc = _upload(client, token, ws["id"])

    llm_gateway.set_stub_response("this is not json at all")
    try:
        r = client.post(f"/documents/{doc['id']}/extract", headers=auth(token))
    finally:
        llm_gateway.set_stub_response(None)
    assert r.status_code == 422

    docs = client.get(f"/workspaces/{ws['id']}/documents", headers=auth(token)).json()
    assert docs[0]["status"] == "failed"

    with tenant_session(s["user"]["id"], ws["id"]) as session:
        from sqlalchemy import text

        row = session.execute(
            text("select status, error from invoice_extractions where document_id = :d"),
            {"d": doc["id"]},
        ).mappings().one()
        assert row["status"] == "failed"
        assert row["error"]
