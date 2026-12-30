# NodeDesk — Phase 2: Shared Intelligence & Platform Core

Status: **built and tested.** Everything here runs on the Phase 1 foundation
(auth, organisations, workspaces, RLS) and is covered by the test suite.

Run the tests: `cd apps/api && python -m pytest` — **48 passed** (21 Phase 1 +
27 Phase 2).

---

## What Phase 2 adds

| Piece | Where | What it does |
| --- | --- | --- |
| LLM gateway | `app/services/llm_gateway.py` | One function, `generate_structured_output()`, that every AI call must use: provider adapters, Pydantic schema validation, one repair retry, bounded retries, token metering |
| Token metering + usage ledger | `app/services/usage.py`, `usage_ledger` | Append-only row per call: provider, model, input/output tokens, cost in micro-units, request id |
| Usage summaries | `usage_summaries`, `app.rollup_usage_summaries()` | Daily rollup written only by a SECURITY DEFINER function (the runtime role cannot write it) |
| Transactional outbox | `app/services/outbox.py`, `outbox_events` | `enqueue()` in the caller's transaction; dispatcher claims with `FOR UPDATE SKIP LOCKED`, retries with backoff, dead-letters after 5 attempts |
| Webhook inbox | `app/services/webhooks.py`, `webhook_events` | HMAC (compare_digest) verification, durable store, dedupe by (provider, external_event_id), 202 after acceptance |
| Shared approval queue | `app/services/approvals.py`, 3 tables | One state machine for all modules: suggested → validated → needs_approval → approved → executed → verified (+ rejected) |
| Audit infrastructure | `app/services/audit.py` | `write_audit()` appends to the Phase 1 append-only `audit_logs`; `GET /workspaces/{id}/audit-logs` |
| Business Brain | `app/services/business_brain.py`, 2 tables | Verified facts per workspace, provenance, version history, conflict detection that raises an exception instead of overwriting |
| Exception intelligence | `app/services/exceptions.py`, `exceptions` | Deduplicated (occurrence_count) exceptions with explanation + suggested resolution + severity |
| Object storage | `app/services/storage.py`, `stored_objects` | Local filesystem backend for dev, S3-compatible backend via `STORAGE_BACKEND=s3`; signed, expiring download tokens (`GET /files/{token}`) |
| Worker tasks | `apps/worker/tasks.py` | `dispatch_outbox` (10 s beat), `rollup_usage` (10 min), `drain_webhook_events` (30 s), heartbeat |
| Demo seed | `scripts/seed_demo.py` | Two [DEMO] presets: Brightline Digital (5 client workspaces) and AutomateWorks (3), with facts, approvals, exceptions and usage |
| UI | `/approvals`, `/business-brain`, `/exceptions` | Real data only: approve/reject, propose/verify facts, resolve exceptions |

## The pieces that matter most

### The gateway is the only door to an LLM

```python
result = generate_structured_output(
    session,
    organization_id=org_id,
    workspace_id=ws_id,
    target_schema=InvoiceExtraction,   # a Pydantic model
    system_prompt="...",
    user_prompt="...",
    model="openai/gpt-4o-mini",
)
result.data        # validated InvoiceExtraction
result.cost_micros # recorded in usage_ledger
```

- Model strings are `provider/model`. Providers: `stub` (offline, deterministic —
  used by tests), `openai`, `anthropic`.
- A reply that fails Pydantic validation is retried once with the validation
  errors fed back; after `LLM_MAX_ATTEMPTS` the gateway raises `LLMGatewayError`
  and still records the tokens spent.
- Costs come from one table (`MODEL_PRICES`) in micro-units of USD.
- The API key never leaves the server.

### The approval queue is a state machine, not a flag

- `approve` → `approved`; `reject` → `rejected`; `request_changes` → back to
  `needs_approval`; `edit` replaces the proposed action and keeps it pending.
- Only `record_execution()` moves an approved request to `executed`, and only a
  `succeeded` execution does so. A failed execution returns the request to
  `needs_approval`.
- RLS decides who can approve: `app.can_approve_workspace()` = org admin or
  workspace manager. A viewer sees the queue but gets 403 on any decision.
- Every decision writes an `approval_decisions` row and an audit row.

### The Business Brain never silently overwrites a verified fact

- `propose_fact()` → status `proposed`, version row written.
- `verify_fact()` → status `verified` (only a person does this).
- Proposing a different value for a verified key returns `conflict: true`,
  keeps the verified value, and raises an exception
  (`business_fact_conflict`) for a human to resolve.
- Every change is a `business_fact_versions` row.

### The outbox is how nothing gets lost

- `enqueue()` runs inside the same transaction as the state change.
- `dispatch_pending()` (API service, used in tests) and `worker.dispatch_outbox`
  (Celery beat, every 10 s) claim rows with `FOR UPDATE SKIP LOCKED`.
- A failed send increments `attempts`, pushes `available_at` out with exponential
  backoff, and after 5 attempts marks the row `dead` and copies it to
  `dead_letter_records`.
- `dedupe_key` makes enqueue idempotent (`ON CONFLICT DO NOTHING`).

### Webhooks: accept only after storing

- `POST /webhooks/{provider}` verifies the HMAC signature (if a secret is
  configured for that provider), stores the raw body hash + payload, dedupes on
  `(provider, external_event_id)` and returns 202.
- Processing is the worker's job (`worker.drain_webhook_events`). Phase 2 moves
  events to `processing`; the Meta WhatsApp handler arrives in Phase 5.

## New API surface

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/workspaces/{id}/approvals?status=` | list the queue |
| POST | `/workspaces/{id}/approvals` | create a request (modules do this) |
| GET | `/approvals/{id}` | one request |
| POST | `/approvals/{id}/decisions` | approve / reject / request_changes / edit |
| GET | `/workspaces/{id}/facts` | Business Brain facts |
| POST | `/workspaces/{id}/facts` | propose a fact (returns `conflict`) |
| POST | `/facts/{id}/verify` | verify a fact |
| GET | `/facts/{id}/versions` | version history |
| GET | `/workspaces/{id}/exceptions` | exception list |
| POST | `/workspaces/{id}/exceptions` | raise an exception (dedupes) |
| POST | `/exceptions/{id}/status` | acknowledged / resolved / dismissed |
| GET | `/workspaces/{id}/usage?days=30` | usage totals + by model |
| GET | `/organizations/{id}/usage?days=30` | organisation totals |
| GET | `/workspaces/{id}/audit-logs?limit=` | audit trail |
| POST | `/webhooks/{provider}` | durable webhook inbox |
| GET | `/files/{token}` | signed, expiring object download |

## Schema added (migration `0002_platform_core.sql`)

Tenant tables, all with `ENABLE` + `FORCE ROW LEVEL SECURITY`:
`usage_ledger`, `usage_summaries`, `approval_requests`, `approval_decisions`,
`approval_execution_records`, `business_facts`, `business_fact_versions`,
`exceptions`, `stored_objects`.

Platform infrastructure tables (no RLS; never exposed by the API; the worker and
the outbox/webhook services own them): `outbox_events`, `webhook_events`,
`dead_letter_records`, `job_events`.

New definer helpers: `app.can_access_scope(org, ws)`,
`app.can_approve_workspace(ws)`, `app.rollup_usage_summaries(days)`.

## Tests added (27)

| File | Proves |
| --- | --- |
| `test_llm_gateway.py` (5) | schema validation, repair retry, usage recorded on failure, cost table, bad model string |
| `test_usage.py` (3) | ledger totals via API, rollup writes summary, other tenant sees zero rows |
| `test_outbox.py` (2) | dedupe by key, dispatch → dispatched, failure → dead-letter |
| `test_webhooks.py` (3) | HMAC verify, store + dedupe + 202, bad signature → 401 |
| `test_approvals.py` (5) | create/list, approve → approved then execution → executed, double-decide 409, viewer 403, other tenant 404 |
| `test_business_brain.py` (3) | propose/verify/versions, conflict keeps verified value + raises exception, tenant isolation |
| `test_exceptions.py` (3) | dedupe bumps occurrence_count, status change, tenant isolation |
| `test_storage.py` (3) | store + signed download, tampered/expired token 401, tenant isolation |

## Run it

```bash
# migrations (adds 0002 on top of 0001)
cd apps/api && DATABASE_ADMIN_URL=... python scripts/migrate.py

# demo data (idempotent; login demo@nodedesk.example / DemoPassword123!)
DATABASE_URL=... python scripts/seed_demo.py

# worker (needs redis)
cd apps/worker && celery -A celery_app worker --loglevel=INFO
cd apps/worker && celery -A celery_app beat --loglevel=INFO
```

## Still not built (honest list)

- The five AI modules (Phases 3–7) — the gateway, queue, brain and outbox are
  the foundation they plug into.
- Workflow builder / simulator (Phase 9), portfolio analytics (Phase 8),
  billing and white-label (Phase 10).
- Real provider calls (OpenAI / Anthropic) are written but not exercised by the
  test suite — they need your API key.
- The Meta WhatsApp handler for webhook events (Phase 5).
- Design tokens remain provisional until the reference screenshots arrive.
