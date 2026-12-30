from __future__ import annotations

from datetime import date

from app.services.invoice_validation import (
    has_errors,
    has_failures,
    summarise,
    validate_invoice,
)

TODAY = date(2026, 12, 28)

GOOD_INVOICE = {
    "vendor_name": "Acme Supplies Pvt Ltd",
    "invoice_number": "INV-1042",
    "invoice_date": date(2026, 1, 5),
    "due_date": date(2026, 2, 5),
    "currency": "INR",
    "subtotal": 1000.0,
    "tax_total": 180.0,
    "total": 1180.0,
    "cgst": 90.0,
    "sgst": 90.0,
    "igst": 0.0,
    "gstin": "27AAPFU0939F1ZV",
}

GOOD_LINES = [
    {"description": "Design work", "quantity": 2, "unit_price": 400.0, "line_total": 800.0},
    {"description": "Hosting", "quantity": 1, "unit_price": 200.0, "line_total": 200.0},
]


def _codes(checks):
    return {c["code"]: c["ok"] for c in checks}


def test_clean_invoice_passes():
    checks = validate_invoice(GOOD_INVOICE, GOOD_LINES, today=TODAY)
    assert summarise(checks) == "passed"
    assert not has_failures(checks)
    assert not has_errors(checks)


def test_total_mismatch_is_an_error():
    invoice = {**GOOD_INVOICE, "total": 1300.0}
    checks = validate_invoice(invoice, GOOD_LINES, today=TODAY)
    codes = _codes(checks)
    assert codes["subtotal_plus_tax_equals_total"] is False
    assert has_errors(checks) is True


def test_line_arithmetic_mismatch_is_an_error():
    lines = [{"quantity": 3, "unit_price": 400.0, "line_total": 800.0}]
    checks = validate_invoice(GOOD_INVOICE, lines, today=TODAY)
    assert _codes(checks)["line_arithmetic"] is False


def test_lines_sum_mismatch_is_an_error():
    lines = [{"quantity": 1, "unit_price": 500.0, "line_total": 500.0}]
    checks = validate_invoice(GOOD_INVOICE, lines, today=TODAY)
    assert _codes(checks)["lines_sum_matches_subtotal"] is False


def test_missing_required_fields_is_an_error():
    invoice = {**GOOD_INVOICE, "vendor_name": None, "invoice_number": None}
    checks = validate_invoice(invoice, GOOD_LINES, today=TODAY)
    codes = _codes(checks)
    assert codes["required_fields"] is False
    assert has_errors(checks) is True


def test_invalid_gstin_is_an_error():
    invoice = {**GOOD_INVOICE, "gstin": "NOT-A-GSTIN"}
    checks = validate_invoice(invoice, GOOD_LINES, today=TODAY)
    assert _codes(checks)["gstin_format"] is False


def test_negative_amount_is_an_error():
    invoice = {**GOOD_INVOICE, "subtotal": -1000.0}
    checks = validate_invoice(invoice, GOOD_LINES, today=TODAY)
    assert _codes(checks)["no_negative_amounts"] is False


def test_due_date_before_invoice_date_is_a_warning():
    invoice = {**GOOD_INVOICE, "due_date": date(2025, 12, 1)}
    checks = validate_invoice(invoice, GOOD_LINES, today=TODAY)
    codes = _codes(checks)
    assert codes["due_date_after_invoice_date"] is False
    # warnings still fail the summary, but they are not error-level
    assert has_failures(checks) is True
    assert has_errors(checks) is False


def test_future_invoice_date_is_a_warning():
    invoice = {**GOOD_INVOICE, "invoice_date": date(2027, 1, 1), "due_date": date(2027, 2, 1)}
    checks = validate_invoice(invoice, GOOD_LINES, today=TODAY)
    assert _codes(checks)["invoice_date_not_future"] is False


def test_tax_components_must_sum_to_tax_total():
    invoice = {**GOOD_INVOICE, "cgst": 50.0, "sgst": 50.0}
    checks = validate_invoice(invoice, GOOD_LINES, today=TODAY)
    assert _codes(checks)["tax_components_sum"] is False


def test_duplicate_invoice_number_is_a_warning():
    checks = validate_invoice(GOOD_INVOICE, GOOD_LINES, today=TODAY,
                              existing_numbers={"inv-1042"})
    assert _codes(checks)["duplicate_invoice_number"] is False


def test_low_confidence_is_a_warning_not_a_pass():
    checks = validate_invoice(GOOD_INVOICE, GOOD_LINES, today=TODAY,
                              confidence={"total": 0.2, "vendor_name": 0.95})
    assert _codes(checks)["low_confidence"] is False
    assert has_failures(checks) is True


def test_missing_line_items_is_a_warning():
    checks = validate_invoice(GOOD_INVOICE, [], today=TODAY)
    assert _codes(checks)["line_items_present"] is False
