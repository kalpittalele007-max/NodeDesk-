# NodeDesk — Phase 3: Module 1 — Invoice & Document Processor

Status: **built and tested.** 68 tests pass (48 from Phases 1–2 + 20 new).
The Next.js build is clean and the new `/invoices` split-pane review screen ships
with the module.

---

## What it does

```
upload (PDF / photo)
   → text layer? (pypdf)
        yes → LLM gateway, text prompt, InvoiceExtraction schema
        no  → render page 1 to PNG (PyMuPDF) → LLM gateway, vision prompt
   → store invoice + lines + extraction history
   → deterministic validation in code (14 checks)
   → clean?  → status 'extracted' (waiting in the review screen)
     issues? → status 'needs_review' + one entry in the shared Approval Queue
   → human edits fields / line items → re-validated
   → Validate (or approve in the queue) → 'validated'
   → export validated records as CSV
```

Nothing here trusts the model: `invoice_validation` re-adds every number in
plain Python. The model's `confidence` is one more warning signal, never proof.

## Files

| File | Purpose |
| --- | --- |
| `migrations/0003_invoices.sql` | `documents`, `invoices`, `invoice_lines`, `invoice_extractions` + RLS |
| `app/schemas_invoice.py` | `InvoiceExtraction` (what the model must return) + API models |
| `app/services/invoice_extraction.py` | text-layer detection (pypdf), scanned-page render (PyMuPDF), gateway call |
| `app/services/invoice_validation.py` | the 14 deterministic checks |
| `app/services/invoices.py` | upload, process, edit, validate, reject, export |
| `app/routers/invoices.py` | HTTP endpoints |
| `app/services/llm_gateway.py` | now accepts `images=[(bytes, media_type)]` for the vision path |
| `app/routers/approvals.py` | approving an invoice approval validates that invoice; rejecting rejects it |
| `apps/web/app/(app)/invoices/page.tsx` | upload, list, split-pane review (document left, fields + checks + lines right) |
| `tests/test_invoice_validation.py` | 13 pure unit tests of the checks |
| `tests/test_invoices.py` | 7 API flow tests with a real text-layer PDF built in the test |

## The 14 deterministic checks

| Code | Severity | Rule |
| --- | --- | --- |
| `required_fields` | error | vendor, invoice number, invoice date, total, currency present |
| `line_arithmetic` | error | quantity × unit_price == line_total on every line |
| `lines_sum_matches_subtotal` | error | Σ line totals == subtotal |
| `subtotal_plus_tax_equals_total` | error | subtotal + tax_total == total |
| `tax_components_sum` | error | cgst + sgst + igst == tax_total |
| `gstin_format` | error | 15-character GSTIN pattern |
| `no_negative_amounts` | error | no negative money values |
| `currency_format` | warning | 3-letter ISO code |
| `line_items_present` | warning | at least one line item |
| `due_date_after_invoice_date` | warning | due date not before invoice date |
| `invoice_date_not_future` | warning | invoice date not in the future |
| `total_positive` | warning | total > 0 |
| `duplicate_invoice_number` | warning | number not already used in this workspace |
| `low_confidence` | warning | any model confidence < 0.60 |

Tolerance is 0.02 currency units (rounding slack). `error` blocks validation;
any failed check sends the invoice to the Approval Queue.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/workspaces/{id}/documents` | upload a PDF or photo (multipart, ≤15 MB, pdf/png/jpeg/webp) |
| GET | `/workspaces/{id}/documents` | uploaded documents and their status |
| POST | `/documents/{id}/extract` | run extraction → invoice + lines + validation + (maybe) approval |
| GET | `/workspaces/{id}/invoices?status=` | invoice list |
| GET | `/invoices/{id}` | invoice with lines, validation, confidence, evidence, history, signed document URL |
| PATCH | `/invoices/{id}` | human edit of fields and line items → re-validated |
| POST | `/invoices/{id}/validate` | validate (409 if error-level checks still fail) |
| POST | `/invoices/{id}/reject` | reject the invoice |
| GET | `/workspaces/{id}/invoices/export.csv` | validated invoices as CSV |

## Data model (new tables)

- `documents` — the uploaded source file: filename, content type, size, storage
  key, status (`uploaded → processing → extracted / needs_review → validated`, or `failed`).
- `invoices` — one per document: vendor, number, dates, currency, subtotal, tax,
  total, cgst/sgst/igst, gstin, `confidence`, `evidence`, `validation`,
  `validation_status`, `status`, `approval_id`, reviewer.
- `invoice_lines` — description, hsn_sac, quantity, unit_price, tax_rate, line_total.
- `invoice_extractions` — append-only processing history: one row per attempt
  with provider, model, input mode (text / image / pdf_image), the raw model
  output, confidence and validation at that moment, plus failures with the error.

All four have `ENABLE` + `FORCE ROW LEVEL SECURITY` on `can_access_workspace(workspace_id)`.
`invoice_extractions` is append-only (SELECT + INSERT policies only).

## What the tests prove

- A text-layer PDF is uploaded, extracted with a schema-valid stub, and the
  invoice lands `extracted / passed` with 2 lines, a signed document URL and a
  metered LLM call in `usage_ledger`.
- A total that doesn't equal subtotal + tax produces `needs_review`, a
  high-risk `invoice` approval in the shared queue, and approving that approval
  flips the invoice to `validated`.
- Missing required fields and a bad GSTIN are both caught.
- Editing the total in the API re-validates to `passed`; validating while an
  error check still fails returns 409; a validated invoice exports in CSV.
- A second invoice with the same number is flagged as a duplicate.
- Another tenant sees 404 on the invoice, the list, the documents and zero rows
  in SQL.
- An extraction that returns invalid JSON records a `failed` attempt, sets the
  document to `failed`, and returns 422.

## Honest limitations

- OCR is model-based: text-layer PDFs go as text, scans/photos go as an image to
  a vision model (`openai/gpt-4o-mini` or `anthropic/claude-sonnet-4-5`). With
  `LLM_DEFAULT_MODEL=stub/echo` the pipeline is exercised end to end but the
  text it "reads" is the stub's canned answer. Real accuracy needs your key.
- Only page 1 of a scanned PDF is rendered for vision extraction.
- Email attachments and Google Drive sync (listed as inputs in the master
  prompt) are not wired yet — they need OAuth credentials.
- Confidence values are whatever the model returns; the code never uses them to
  approve anything on its own.
- HSN/SAC is extracted and stored but not validated against a rate table.
