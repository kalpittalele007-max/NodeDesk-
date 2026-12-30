# NodeDesk — final compliance audit against the master prompt

Date: 2026-12-30 · repo: `nodedesk` (Phase 0–10 + compliance close-out)

## Result at a glance

| Check | Result |
| --- | --- |
| Backend tests | **159 passed** (`cd apps/api && python -m pytest`) |
| API surface | 100+ paths; OpenAPI builds |
| Web screens | 16 of 16 nav items built and enabled |
| Migrations | 0001 … 0012, applied clean on a fresh database |
| Tables | 74 tables + 2 views (the prompt's list, complete) |
| Android APK | `NodeDesk-1.1.0-debug.apk` — built, v2/v3 signed, badging verified |
| RLS | every business table has a policy; isolation tests per module |

## What the close-out added (this pass)

The prompt's database list named eight tables that did not exist yet, and two
nav screens were still placeholders. Both are now closed.

| Prompt name | Now |
| --- | --- |
| `roles` | seeded reference table (owner, admin, member, manager, operator, viewer) |
| `contacts` | workspace-scoped, API + list |
| `customers` | workspace-scoped, API + list |
| `scheduled_jobs` | table, API, toggle; linked to `workflows` |
| `performance_metrics` | per-workspace daily metric, upsert on (workspace, key, date) |
| `integration_connections` | provider + status + non-secret config per workspace |
| `encrypted_credentials` | Fernet-encrypted secret; the API never returns ciphertext or plaintext |
| `data_retention_policies` | per-workspace entity → retention days + action |
| `conversations` / `messages` | `security_invoker` views over `support_*` and `lead_*` (RLS still applies) |
| Unified Inbox screen | `/inbox` — support and lead conversations, newest first |
| Integrations screen | `/integrations` — record provider status per workspace |

## The prompt's database list — all present

Organisation and access: organizations, workspaces, organization_members,
workspace_members, roles, permissions, invitations ✓
Core operations: contacts, customers, documents, invoice_lines, conversations
(view), messages (view), appointments, tickets, call_logs ✓
Knowledge: knowledge_sources, knowledge_documents, knowledge_chunks,
knowledge_versions ✓
Automation: workflows, workflow_versions, workflow_runs, workflow_steps,
workflow_simulations, scheduled_jobs ✓
Approvals: approval_requests, approval_decisions, approval_execution_records ✓
Monitoring: monitor_sources, monitor_snapshots, monitor_changes, alerts ✓
Platform intelligence: business_facts, business_fact_versions, exceptions,
client_health_snapshots, performance_metrics ✓
Reliability: webhook_events, outbox_events, idempotency_records, job_events,
dead_letter_records ✓
Usage and billing: usage_ledger, usage_summaries, subscription_plans,
workspace_entitlements ✓
Security: audit_logs, integration_connections, encrypted_credentials,
data_retention_policies ✓

## The prompt's navigation list — 16 of 16

Agency Command Center · Client Workspaces · Approval Queue · Unified Inbox ·
Invoices & Documents · Leads & Appointments · Support & Knowledge Base ·
Monitor & Alerts · Voice Receptionist · Business Brain · Workflow Builder ·
Workflow Simulator · Exception Intelligence · Performance & ROI · Integrations ·
Settings & Usage — all `ready: true`, all backed by real endpoints.

## Acceptance examples from the prompt → the test that proves each

| Prompt example | Test |
| --- | --- |
| Duplicate WhatsApp events do not create duplicate messages | `test_webhook_is_stored_and_deduplicated`, `test_webhook_rejects_bad_signature` |
| Redis downtime does not silently lose accepted events | outbox tests (`test_enqueue_is_idempotent_by_dedupe_key`, …) |
| Calendar conflicts prevent double bookings | `test_booking_prevents_double_booking_and_is_idempotent` |
| Invoice arithmetic validation catches mismatches | `test_total_mismatch_is_an_error`, `test_line_arithmetic_mismatch_is_an_error` |
| Support responses cite actual tenant-specific sources | `test_test_query_endpoint_returns_citations_and_retrieved`, `test_citations_to_unretrieved_chunks_are_dropped` |
| Unauthorized users cannot approve actions | `test_viewer_cannot_approve`, `test_owner_can_approve_and_execution_is_recorded_separately` |
| Simulation never triggers production actions | `test_simulator_runs_all_scenarios_and_creates_no_production_run` |
| Replay does not duplicate external actions | `test_replay_is_isolated_and_never_repeats_an_action` |
| Usage limits are enforced | `test_workspace_limit_is_enforced`, `test_conversation_limit_is_enforced`, `test_ai_budget_is_enforced_at_the_gateway` |
| Client data remains isolated | isolation tests in every module (`*_is_tenant_isolated`) |

## What is NOT perfect — stated plainly

1. **The design reference was never inspected.** `https://kalpit-i4b3xktf.manus.space`
   is unreachable from this sandbox (JS-rendered, egress blocked), so the design
   tokens are provisional — derived from your logo (ink `#0E0E10`, signal
   `#FF4D1C`, paper `#F7F6F2`). The prompt says to stop and ask for screenshots;
   this remains the one open item that needs you.
2. **The voice worker has never run.** `apps/voice/agent.py` is written for
   livekit-agents but needs LiveKit Cloud, a SIP trunk and STT/TTS keys.
3. **WhatsApp is tested against a fake client**, not Meta's Cloud API.
4. **LLM adapters (OpenAI / Anthropic) are written but unexercised** — they need
   your key; embeddings default to the offline stub.
5. **Billing is a generic HMAC webhook** — no Razorpay/Stripe SDK mapping.
6. **The APK is a WebView shell, debug-signed, never launched on a device** —
   verified structurally (badging, v2/v3 signature, dex listing).
7. **`scheduled_jobs` is stored and editable but no scheduler loop runs it**;
   `data_retention_policies` is stored but no purge job runs yet.
8. **Custom-domain routing for the client portal** is deployment work; the
   domain is stored and shown only.
9. **No compliance certification** (DPDP / GDPR) — the design supports it; no
   certification is claimed.
