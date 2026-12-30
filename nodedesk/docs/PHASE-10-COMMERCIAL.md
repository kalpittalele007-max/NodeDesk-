# NodeDesk — Phase 10: Commercial Readiness

Status: **built and tested.** 150 tests pass (138 from Phases 1–9 + 12 new).
The Next.js build is clean and `/settings` ships.

---

## What Phase 10 adds

| Piece | Where | What it does |
| --- | --- | --- |
| Subscription plans | `GET /platform/plans` | three seeded plans (Starter ₹4,999 · Growth ₹14,999 · Scale ₹39,999) with limits |
| Entitlements | `GET/PUT /organizations/{id}/entitlements` | assign a plan per workspace, optional per-workspace `limit_overrides`, live usage |
| Usage limits | gateway + workspaces + support | AI budget checked before every provider call; workspace count and conversations checked before creation → 402 |
| Billing events | `POST/GET /organizations/{id}/billing-events` | HMAC-verified webhook (no provider SDK), idempotent by (provider, external_id), `payment_failed` → past_due, `payment_succeeded` → active |
| White-label branding | `GET/PUT /organizations/{id}/branding` | display name, logo, primary/accent colour, custom domain, support email, portal flag |
| Client portal | `POST /workspaces/{id}/portal/invite`, `GET /workspaces/{id}/portal` | invite a client contact as a read-only workspace viewer; the portal shows their own counts and pending approvals — no agency cost or margin |
| Onboarding | `GET /workspaces/{id}/onboarding` | 8-step checklist computed from real state (knowledge, criteria, calendar, WhatsApp, monitor, voice, workflow, team) |
| Production monitoring | `GET /health/deep` | database, pgvector extension, applied-migrations count |
| Backup / DR | `scripts/backup.py`, `GET /platform/backups` | `pg_dump` → gzip → sha256 → manifest row; restore command documented |

## Usage limits are enforced, not displayed

| Limit | Where it is checked | On breach |
| --- | --- | --- |
| `ai_cost_usd_per_month` | `llm_gateway.generate_structured_output` **before** the provider call | `LLMUsageLimitError` → the calling endpoint returns 422 with the message |
| `included_conversations` | `POST /workspaces/{id}/support/conversations` | 402 with "conversation limit reached" |
| `max_workspaces` | `POST /organizations/{id}/workspaces` | 402 with "workspace limit reached" |

No entitlement row → no limits (documented default). `limit_overrides` lets a
workspace deviate from the plan's limits without editing the plan.

## Billing events

The webhook verifies `X-Billing-Signature` (HMAC-SHA256 of the raw body with
`BILLING_WEBHOOK_SECRET`) with `hmac.compare_digest`, then calls the definer
function `app.record_billing_event(...)` which inserts idempotently and applies
the status change (`payment_failed` → `past_due`, `payment_succeeded` → `active`).
There is no Razorpay/Stripe SDK: the payload format is generic
(`organization_id`, `provider`, `external_id`, `type`, `amount`, `currency`), so
any provider's webhook can be mapped onto it.

## Client portal

`invite_client_viewer` looks the client up through the definer helper the login
flow uses (users are hidden from everyone else by RLS) and adds them with
`app.add_workspace_member(..., 'viewer')` — the Phase 1 membership helper. A
viewer can read their workspace through the normal RLS, sees the portal summary
(validated invoices, appointments, conversations, pending approvals, knowledge
documents) and **cannot** approve (approval requires manager/admin). A
non-member gets 404.

## Onboarding checklist

Computed each time from the real tables — no stored progress to drift out of
date: knowledge documents, active lead criteria, booking settings, WhatsApp
channel, monitor sources, voice enabled, a workflow, a workspace member.

## Backup and disaster recovery

```bash
DATABASE_ADMIN_URL=... DATABASE_URL=... BACKUP_DIR=/var/backups/nodedesk \
  python apps/api/scripts/backup.py
# → nodedesk-YYYYMMDD-HHMMSS.sql.gz + a backup_runs row (size, sha256, location)

# restore
gunzip -c nodedesk-YYYYMMDD-HHMMSS.sql.gz | psql "$DATABASE_ADMIN_URL"
```

`GET /platform/backups` lists the manifests. The script is a thin wrapper around
`pg_dump`; schedule it with cron and copy the files off-host.

## Files

| File | Purpose |
| --- | --- |
| `migrations/0010_commercial.sql` | plans, entitlements, billing_events, organization_branding, backup_runs + RLS + `app.record_billing_event()` |
| `app/services/commercial.py` | plans, entitlements, usage/limits, billing events, branding, portal, onboarding, health, backups |
| `app/routers/commercial.py` | the endpoints above |
| `app/services/llm_gateway.py` | budget check before the provider call |
| `app/routers/organizations.py`, `app/routers/support.py` | workspace and conversation limit checks |
| `scripts/backup.py` | pg_dump → gzip → sha256 → manifest |
| `apps/web/app/(app)/settings/page.tsx` | onboarding, plan/usage, branding, portal invite |
| `tests/test_commercial.py` (12) | the Phase 10 proof |

## What the tests prove

- Plans are listed with their limits and prices.
- Assigning a plan returns the entitlement with live usage; an unknown plan is 404.
- Starter caps workspaces at 3: the 4th creation is 402.
- A conversation override of 1 lets one conversation through and 402s the next.
- A zero AI budget makes the next gateway call fail with a "budget" error; with
  no plan the same call succeeds.
- Billing webhook: bad signature 401; good 201; duplicate ignored; `payment_failed`
  → past_due; `payment_succeeded` → active; events listed.
- Branding defaults and upsert.
- Portal: unknown email 404; invite → viewer; the viewer opens the portal and
  sees counts without cost; an outsider gets 404.
- Onboarding: 8 steps, knowledge flips to done after a document is added, percent
  moves.
- Deep health: database ok, pgvector ok, migrations ≥ 10, status ok.
- Backup manifest is listed.
- Commercial data is tenant-isolated (branding, entitlements, portal, onboarding → 404).

## Honest limitations

- No payment provider integration: the billing webhook is generic and the plan
  assignment is self-serve by an org admin. Wiring Razorpay/Stripe means mapping
  their event JSON onto the generic payload and pointing their webhook here.
- The client portal is an API + the existing app screens for a viewer; there is
  no separate branded portal domain routing (the `custom_domain` field is stored
  and shown, but DNS/SSL wiring is deployment work).
- `scripts/backup.py` runs `pg_dump`, so it needs a `pg_dump` that matches the
  server version (`PG_DUMP=/path/to/pg_dump` overrides it). It was run once
  end-to-end against the embedded database (22 KB gzip, sha256 recorded); the
  manifest path is also covered by a test.
- Limits are per calendar month for AI cost and conversations; there is no
  rollover, proration or dunning beyond the past_due status.
