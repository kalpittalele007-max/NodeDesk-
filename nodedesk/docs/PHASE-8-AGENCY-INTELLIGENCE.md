# NodeDesk — Phase 8: Agency Intelligence (+ Android APK)

Status: **built and tested.** 127 tests pass (119 from Phases 1–7 + 8 new).
The Next.js build is clean and `/performance` ships with the module.
An Android APK (`NodeDesk-1.0.0-debug.apk`) is built, aligned, signed and
verified.

---

## What Phase 8 adds

Everything is **computed from the tables the modules already write** — no new
data pipeline, no invented numbers. The agency owner (org admin) sees every
workspace in their organisation through the same RLS that protects everyone
else (`can_access_workspace` is true for org admins). Only **aggregate**
indicators cross a client boundary.

| Piece | Endpoint | What it does |
| --- | --- | --- |
| Portfolio | `GET /organizations/{id}/portfolio` | one card per client: health + score + reasons, active modules, invoices, appointments, conversations, approvals pending, open exceptions, AI cost, monthly fee, last activity |
| Portfolio summary | `GET /organizations/{id}/portfolio/summary` | clients, active clients, health counts, totals, total AI cost |
| Client health | `GET /workspaces/{id}/health` | healthy / needs_attention / critical / paused with the reasons |
| Cross-client exceptions | `GET /organizations/{id}/exceptions/summary` | open exceptions grouped by category, how many clients affected |
| Client intelligence graph | `GET /organizations/{id}/intelligence-graph` | nodes = clients, edges = two clients sharing an open exception category |
| Profitability | `GET /organizations/{id}/profitability`, `GET /workspaces/{id}/profitability` | fee, AI cost, margin — only when a fee and a USD rate are recorded |
| ROI | `GET /workspaces/{id}/roi` | measured outcomes, and estimates kept clearly separate |
| Contract | `GET/PUT /workspaces/{id}/contract` | monthly fee, currency, usd_rate, service limits, ROI assumptions |
| Health snapshots | `POST/GET /organizations/{id}/health-snapshots` | store/read the health score over time |

### Client health is explainable

Score starts at 100 and every point lost has a reason string:

| Signal | Penalty |
| --- | --- |
| each high/critical open exception | −25 (max −50) |
| each other open exception | −5 (max −20) |
| more than 5 approvals waiting | −10 |
| AI cost over `service_limits.ai_cost_usd_per_month` | −30 |
| each failed call | −5 (max −10) |
| no activity in 14 days | −10 |
| workspace paused/archived | status `paused`, score 0 |

`≤ 40` critical · `≤ 75` needs_attention · otherwise healthy.

### Profitability never invents a number

- No monthly fee recorded → `margin: null` and a note saying margin is unknown.
- Fee in INR but no `usd_rate` → `margin: null` with a note telling you to record one.
- Fee + `usd_rate` → `margin = fee − ai_cost_usd × usd_rate`.

### ROI: measured vs estimated

`measured`: invoices processed, appointments booked, conversations handled,
tickets resolved, approvals pending, human interventions (approval decisions),
calls, failed calls, automation failure rate, AI cost, AI requests.

`estimated`: minutes saved = counts × assumptions (invoice 5 min, appointment
10 min, conversation 6 min by default, editable per workspace), hours saved, and
cost saved **only** when `hourly_rate` is set. The response carries the note
that these are estimates, not measured outcomes — and no revenue is claimed.

### Client intelligence graph

Nodes carry only aggregate indicators (health, score, open exception count, AI
cost, active modules). An edge joins two clients that share an open exception
category, labelled with the category — so "three clients have a rise in
appointment failures" is visible without any client's private records crossing
over.

## Files

| File | Purpose |
| --- | --- |
| `migrations/0008_agency_intelligence.sql` | `workspace_contracts`, `client_health_snapshots` + RLS |
| `app/services/agency.py` | metrics, health rules, portfolio, graph, ROI, profitability, snapshots |
| `app/routers/agency.py` | the endpoints above |
| `app/schemas_agency.py` | API models |
| `apps/web/app/(app)/performance/page.tsx` | portfolio table, health, exceptions, profitability, ROI |
| `tests/test_agency_intelligence.py` (8) | the Phase 8 proof |

## What the tests prove

- A fresh portfolio is healthy with score 100 and reasons listed.
- One high-severity exception → that client is `needs_attention` (score 75) with
  a reason; the other client stays healthy; the summary counts one of each.
- A paused workspace reports `paused`.
- Two clients with the same exception category produce a summary row (2 clients)
  and exactly one graph edge labelled with that category; a third client with a
  different category has none.
- No contract → margin unknown; fee in INR without rate → margin unknown with a
  note; fee + rate → margin computed.
- ROI after one support conversation: measured `conversations_handled = 1`, and
  with `conversation_minutes: 10, hourly_rate: 300` → 10 minutes and 50 saved,
  with the "not measured" note.
- Health snapshots capture one row per workspace and keep the status.
- Tenant isolation: another agency gets 404 on everything and only sees its own
  client in its own portfolio.

## Android APK (`apps/android/`)

`NodeDesk-1.0.0-debug.apk` is a WebView shell around the web app:

- first launch asks for the NodeDesk server address and saves it on the device;
- JavaScript + DOM storage, cookies, file chooser (invoice PDFs/photos), CSV
  downloads to the system browser, external links to the browser, back button;
- `package com.nodedesk.app`, minSdk 24, targetSdk 34, INTERNET permission,
  NodeDesk launcher icon (from your logo);
- built **without Gradle** — `aapt2` → `javac` → `d8` → `zipalign` → `apksigner`
  in `apps/android/build.sh`, signed with a debug keystore, verified with
  `apksigner verify` and `aapt2 dump badging`.

Honest limits: it is a shell (the real UI is the web app), it is signed with a
debug key (replace for the Play Store), `usesCleartextTraffic` is on for LAN
setup, and it has **not** been run on a physical device or emulator here — only
compiled and verified.

## Honest limitations (Phase 8)

- "Active modules" is derived from data presence (invoices/documents, knowledge
  documents, leads, monitor sources, voice enabled), because there is no module
  activation table yet — that belongs to Phase 10 (entitlements).
- Profitability compares a fee in one currency with AI cost in USD only through
  an operator-supplied `usd_rate`; it never guesses an exchange rate.
- The intelligence graph is one edge type (shared exception category); it is
  not a learned model.
- Health snapshots are captured on request (`POST …/health-snapshots`); a
  scheduled capture is a Phase 10 monitoring task.
