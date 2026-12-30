"""Deterministic invoice validation.

Every check here is plain code — no model involved. The model's own confidence
score is only one more signal; it is never proof that the numbers are right.
An `error` check means the record cannot be validated as-is.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

TOLERANCE = 0.02  # one cent / two paise of rounding slack
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

LOW_CONFIDENCE_THRESHOLD = 0.60
REQUIRED_FIELDS = ("vendor_name", "invoice_number", "invoice_date", "total", "currency")


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= TOLERANCE


def _check(code: str, ok: bool, severity: str, message: str) -> dict[str, Any]:
    return {"code": code, "ok": bool(ok), "severity": severity, "message": message}


def parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def validate_invoice(
    invoice: dict[str, Any],
    lines: list[dict[str, Any]],
    *,
    today: date | None = None,
    existing_numbers: set[str] | None = None,
    confidence: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    today = today or date.today()
    checks: list[dict[str, Any]] = []

    # 1. Required fields present ------------------------------------------------
    missing = [f for f in REQUIRED_FIELDS if invoice.get(f) in (None, "")]
    checks.append(_check(
        "required_fields", not missing, "error",
        "All required fields are present." if not missing
        else f"Missing required field(s): {', '.join(missing)}.",
    ))

    # 2. Currency looks like an ISO code ---------------------------------------
    currency = invoice.get("currency")
    if currency:
        checks.append(_check(
            "currency_format", bool(CURRENCY_RE.match(str(currency))), "warning",
            "Currency is a 3-letter code." if CURRENCY_RE.match(str(currency))
            else f"Currency {currency!r} is not a 3-letter ISO code.",
        ))

    # 3. Line items present -----------------------------------------------------
    checks.append(_check(
        "line_items_present", bool(lines), "warning",
        f"{len(lines)} line item(s) extracted." if lines else "No line items were extracted.",
    ))

    # 4. Each line: quantity x unit_price == line_total ------------------------
    bad_lines = []
    for i, line in enumerate(lines, start=1):
        qty = _num(line.get("quantity"))
        price = _num(line.get("unit_price"))
        total = _num(line.get("line_total"))
        if qty is None or price is None or total is None:
            continue
        if not _close(qty * price, total):
            bad_lines.append(f"line {i}: {qty} x {price} != {total}")
    if bad_lines:
        checks.append(_check("line_arithmetic", False, "error",
                             "Line arithmetic does not add up: " + "; ".join(bad_lines[:5]) + "."))
    else:
        checks.append(_check("line_arithmetic", True, "info", "Line arithmetic checks out."))

    # 5. Sum of line totals == subtotal ----------------------------------------
    line_totals = [_num(line.get("line_total")) for line in lines]
    line_totals = [t for t in line_totals if t is not None]
    subtotal = _num(invoice.get("subtotal"))
    if subtotal is not None and line_totals:
        s = sum(line_totals)
        checks.append(_check(
            "lines_sum_matches_subtotal", _close(s, subtotal), "error",
            f"Line items sum to {s:.2f}, subtotal says {subtotal:.2f}.",
        ))

    # 6. subtotal + tax == total ------------------------------------------------
    tax_total = _num(invoice.get("tax_total"))
    total = _num(invoice.get("total"))
    if subtotal is not None and tax_total is not None and total is not None:
        expected = subtotal + tax_total
        checks.append(_check(
            "subtotal_plus_tax_equals_total", _close(expected, total), "error",
            f"subtotal {subtotal:.2f} + tax {tax_total:.2f} = {expected:.2f}, but total says {total:.2f}.",
        ))

    # 7. CGST + SGST + IGST == tax_total ---------------------------------------
    components = [_num(invoice.get(k)) for k in ("cgst", "sgst", "igst")]
    components = [c for c in components if c is not None]
    if components and tax_total is not None:
        s = sum(components)
        checks.append(_check(
            "tax_components_sum", _close(s, tax_total), "error",
            f"Tax components sum to {s:.2f}, tax_total says {tax_total:.2f}.",
        ))

    # 8. GSTIN format ------------------------------------------------------------
    gstin = invoice.get("gstin")
    if gstin:
        valid = bool(GSTIN_RE.match(str(gstin).strip().upper()))
        checks.append(_check(
            "gstin_format", valid, "error",
            "GSTIN format is valid." if valid else f"GSTIN {gstin!r} is not a valid 15-character GSTIN.",
        ))

    # 9. Date order ----------------------------------------------------------------
    inv_date = parse_date(invoice.get("invoice_date"))
    due_date = parse_date(invoice.get("due_date"))
    if inv_date and due_date and due_date < inv_date:
        checks.append(_check("due_date_after_invoice_date", False, "warning",
                             "Due date is earlier than the invoice date."))

    # 10. Invoice date not in the future -----------------------------------------
    if inv_date and inv_date > today:
        checks.append(_check("invoice_date_not_future", False, "warning",
                             f"Invoice date {inv_date.isoformat()} is in the future."))

    # 11. No negative amounts ------------------------------------------------------
    negatives = [k for k in ("subtotal", "tax_total", "total", "cgst", "sgst", "igst")
                 if (_num(invoice.get(k)) or 0) < 0]
    negatives += [f"line {i} total" for i, t in enumerate(line_totals, start=1) if t < 0]
    checks.append(_check(
        "no_negative_amounts", not negatives, "error",
        "No negative amounts." if not negatives else f"Negative amount(s): {', '.join(negatives)}.",
    ))

    # 12. Total is positive ---------------------------------------------------------
    if total is not None:
        checks.append(_check("total_positive", total > 0, "warning",
                             f"Total is {total:.2f}."))

    # 13. Duplicate invoice number in this workspace -------------------------------
    number = invoice.get("invoice_number")
    if number and existing_numbers and str(number).strip().lower() in existing_numbers:
        checks.append(_check("duplicate_invoice_number", False, "warning",
                             f"Invoice number {number!r} already exists in this workspace."))

    # 14. Low model confidence (a signal, not a verdict) ---------------------------
    if confidence:
        low = [k for k, v in confidence.items() if v is not None and v < LOW_CONFIDENCE_THRESHOLD]
        if low:
            checks.append(_check(
                "low_confidence", False, "warning",
                f"Low extraction confidence for: {', '.join(sorted(low)[:8])}.",
            ))

    return checks


def summarise(checks: list[dict[str, Any]]) -> str:
    """'passed' when nothing failed, 'issues' when any check failed."""
    if any(not c["ok"] for c in checks):
        return "issues"
    return "passed"


def has_errors(checks: list[dict[str, Any]]) -> bool:
    return any((not c["ok"]) and c["severity"] == "error" for c in checks)


def has_failures(checks: list[dict[str, Any]]) -> bool:
    return any(not c["ok"] for c in checks)
