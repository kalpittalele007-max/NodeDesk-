# NodeDesk — The AI Operations OS for Agencies

Phases 1–10 + the compliance close-out: the full plan — foundation, shared
platform core, all five AI modules, agency intelligence, advanced automation and
commercial readiness —
Invoice & Document Processor (M1), Lead Qualifier & Appointment Booker with the
official Meta WhatsApp Cloud API (M2), Smart Support Agent + Knowledge Base
(M3), Review & Competitor Monitor (M4) and the AI Voice Receptionist (M5).
Auth, organisations, client workspaces, row-level security, the LLM gateway,
usage ledger, outbox, webhook inbox, approval queue, Business Brain, exceptions,
object storage, invoice extraction, hybrid support answers, lead qualification,
real calendar booking, WhatsApp, change monitoring, voice call handling, and an
agency portfolio dashboard (client health, profitability, ROI), and the
natural-language workflow builder with a simulator, replay and templates, plus
plans, enforced usage limits, billing events, white-label branding, the client
portal, onboarding, deep health and backups.

**Nothing in this repo pretends to be more than it is.** The five AI modules
(invoice processing, lead qualification, support agent, monitoring, voice
receptionist) are *not* built yet; the UI lists them as "Not built yet — Phase N".
There are no fake charts, no fake integrations and no buttons that do nothing.

## What works right now

| Area | State |
| --- | --- |
| Signup / login / session (JWT) | Working, tested |
| Organisations with owner membership | Working, tested |
| Client workspaces (create, list, pause/activate) | Working, tested |
| Workspace membership and roles | Working, tested |
| Row-level security, cross-tenant isolation | Enforced in Postgres, tested (negative tests) |
| Non-owner runtime DB role | Enforced, tested |
| Audit log (append-only) | Working, tested |
| LLM gateway (structured output, retries, metering) | Working, tested against the stub provider |
| Usage ledger + daily rollups | Working, tested |
| Transactional outbox + dead letters | Working, tested |
| Webhook inbox (HMAC, dedupe) | Working, tested |
| Shared approval queue (state machine) | Working, tested |
| Business Brain (facts, versions, conflicts) | Working, tested |
| Exception intelligence | Working, tested |
| Object storage + signed download links | Working (local backend), tested |
| Celery worker + beat (outbox, rollup, webhooks) | Wired |
| Next.js app shell, auth, dashboard, approvals, brain, exceptions | Working, builds cleanly |
| Demo seed (two [DEMO] presets) | `scripts/seed_demo.py` |
| Module 1 — Invoice & Document Processor | Working, tested (text PDF, scan, photo paths) |
| Knowledge base — chunking, embeddings, hybrid retrieval | Working, tested |
| Module 3 — Smart Support Agent (citations, escalation, takeover) | Working, tested |
| Module 2 — Lead Qualifier & Appointment Booker | Working, tested (widget + WhatsApp webhook) |
| Calendar: availability, booking, reschedule, cancel | Working, tested (no double-booking at DB level) |
| WhatsApp Cloud API webhook (verify, HMAC, dedupe, 24h window, templates, consent) | Working, tested with a fake client |
| Module 4 — Review & Competitor Monitor (snapshots, diff, alerts, reply approval gate) | Working, tested |
| Module 5 — AI Voice Receptionist (call lifecycle, FAQ + booking turns, consent, metrics) | Working, tested (API) |
| LiveKit voice worker (VAD → STT → LLM → TTS, SIP) | Written, not executed — needs LiveKit + SIP |
| Phase 8 — Agency Intelligence (portfolio, client health, ROI, profitability, exception summary, intelligence graph) | Working, tested |
| Android APK — WebView shell (apps/android, built without Gradle) | Built, signed, verified; not run on a device |
| Phase 9 — Advanced Automation (NL workflow builder, simulator, replay, templates) | Working, tested |
| Phase 10 — Commercial readiness (plans, enforced limits, billing webhook, branding, portal, onboarding, health, backups) | Working, tested |

## Repository layout

```
nodedesk/
├─ apps/
│  ├─ api/                 FastAPI + SQLAlchemy + RLS migrations + pytest suite
│  │  ├─ app/
│  │  │  ├─ main.py        app factory, CORS, structured logging, DB error mapping
│  │  │  ├─ config.py      settings from env (pydantic-settings)
│  │  │  ├─ db.py          engine, session factory, transaction-scoped tenant context
│  │  │  ├─ models.py      SQLAlchemy models
│  │  │  ├─ schemas.py     Pydantic v2 request/response models
│  │  │  ├─ security.py    bcrypt hashing, JWT issue/verify
│  │  │  ├─ deps.py        get_session, get_current_user, get_workspace
│  │  │  ├─ services/      llm_gateway, usage, outbox, webhooks, approvals, business_brain, exceptions, storage, audit, invoices, invoice_extraction, invoice_validation, knowledge, embeddings, support, booking, leads, whatsapp, monitor, voice, agency, workflows, commercial, compliance
│  │  │  └─ routers/       health, auth, organizations, workspaces, approvals, business_brain, exceptions, usage, webhooks, files, audit, invoices, knowledge, support, leads, whatsapp, monitor, voice, agency, workflows, commercial, compliance
│  │  ├─ migrations/       0001_foundation.sql … 0012_conversation_views.sql
│  ├─ voice/               LiveKit Agents 1.8.x worker (agent.py) — not executed in the sandbox
│  │  ├─ scripts/          migrate.py (bootstrap role only), seed_demo.py
│  │  └─ tests/            pytest suite incl. negative cross-tenant tests
│  ├─ worker/              Celery app + heartbeat task
│  └─ web/                 Next.js 15 (App Router) + TypeScript
├─ docs/                   Phase 0 architecture … Phase 10 commercial readiness, FINAL-COMPLIANCE-AUDIT, verification checklist
├─ apps/android/           APK project (AndroidManifest, MainActivity.java, res, build.sh)
├─ docker-compose.yml      db, redis, migrate, api, worker, beat, web
├─ .env.example
└─ Makefile
```

## Run it locally

### Option A — Docker Compose

```bash
cp .env.example .env            # then set JWT_SECRET
docker compose up --build
# web  → http://localhost:3000
# api  → http://localhost:8000/docs
```

Order of operations is handled by Compose: `db` (healthy) → `migrate` (runs the
SQL as the bootstrap role, exits) → `api` → `web`, with `redis`, `worker`, `beat`.

### Option B — without Docker

Requires PostgreSQL 15+ and Redis 7.

```bash
# 1. database + roles (once)
createdb nodedesk
export DATABASE_ADMIN_URL="postgresql+psycopg://postgres:postgres@localhost:5432/nodedesk"

# 2. apply migrations as the bootstrap role
cd apps/api && python scripts/migrate.py

# 3. run the API as the runtime role
export DATABASE_URL="postgresql+psycopg://nodedesk_app:nodedesk_app@localhost:5432/nodedesk"
export JWT_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
uvicorn app.main:app --reload --port 8000

# 4. frontend (new terminal)
cd apps/web && npm install && npm run dev

# 5. worker + beat (new terminals, needs redis)
cd apps/worker && celery -A celery_app worker --loglevel=INFO
cd apps/worker && celery -A celery_app beat --loglevel=INFO
```

## Tests

```bash
cd apps/api && python -m pytest        # 159 tests, ~40 s
```

The suite starts its own embedded PostgreSQL (via `pgserver`), creates a
throwaway database, applies the real migration with the bootstrap role, then
runs the API against the **runtime role** only. No test uses a superuser
connection to read tenant data.

## How tenant isolation works

1. The API connects as `nodedesk_app`: not a superuser, not a table owner,
   no `BYPASSRLS`, no DDL rights.
2. Every request sets a **transaction-local** identity:
   `select set_config('app.current_user_id', :uid, true)`. Because it is
   `SET LOCAL`-style, it vanishes at commit/rollback, so a pooled connection
   can never leak one tenant's context into the next request.
3. Every business table has `ENABLE` + `FORCE ROW LEVEL SECURITY`. Policies read
   `app.current_user_id()` through `SECURITY DEFINER` helpers owned by a
   dedicated `nodedesk_definer` role, which is what avoids policy recursion.
4. Creating an organisation goes through `app.create_organization()`, a definer
   function that inserts the org, its first `owner` membership and an audit
   record atomically — so there is never an org with zero members.

## Known gaps (honest list)

- The reference design template (`https://kalpit-i4b3xktf.manus.space`) could
  not be fetched from the build sandbox, so the visual language is provisional:
  tokens derived from the NodeDesk logo. See `docs/PHASE-0-ARCHITECTURE.md` §A.
- Invitations are modelled in the schema but the invite flow is not built.
- Real provider calls (OpenAI / Anthropic) are written but not exercised by the
  tests — they need your API key.
- Embeddings default to the offline `stub` hashing embedder; real semantic
  search needs `EMBEDDING_PROVIDER=openai` and your key.
- The Meta WhatsApp client is written against the Graph API but tested with a
  fake client — it needs your access token and phone number to go live.
- The monitor fetcher (httpx + robots.txt) is tested with an injected fake
  fetcher; publishing a review reply records the approval but does not call a
  review platform's API yet.
- The voice worker (apps/voice/agent.py) is untested against livekit-agents;
  the API it calls (call lifecycle, turns, consent, metrics) is tested.
- No workflow builder, portfolio analytics, billing, white-label or client
  portal yet (Phases 8–10).
- No billing, no white-label, no client portal (Phase 10).
