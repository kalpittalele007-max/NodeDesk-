# NodeDesk — Phase 6: Module 4 — Review & Competitor Monitor

Status: **built and tested.** 108 tests pass (98 from Phases 1–5 + 10 new).
The Next.js build is clean and `/monitor` ships with the module.

---

## What it does

```
source (review page / competitor page / feed / api)
   → robots.txt check → one polite GET (User-Agent: NodeDeskMonitor/1.0)
   → 401/403/429/503 or robots disallow → status 'blocked' (no retry, no bypass)
   → snapshot: sha256 of the page text, stored with the previous snapshot
   → same hash → 'unchanged' (no snapshot, no change, no alert)
   → different hash → unified diff → LLM gateway (ChangeAssessment)
        meaningful=false → change recorded, NO alert
        meaningful=true  → change recorded + alert raised
   → change history, last-run status, scheduling interval

review text → LLM gateway (ReviewReplyDraft) → review_replies (pending_approval)
            → shared Approval Queue → human approves → publish
```

## Files

| File | Purpose |
| --- | --- |
| `migrations/0006_monitor.sql` | `monitor_sources`, `monitor_snapshots`, `monitor_changes`, `alerts`, `review_replies` + RLS |
| `app/services/monitor.py` | fetch + robots, snapshots, diff, change assessment, alerts, reply drafting, publish gate |
| `app/routers/monitor.py` | watchlist, run / run-due, snapshots, changes, alerts, review replies |
| `app/schemas_monitor.py` | `ChangeAssessment`, `ReviewReplyDraft` + API models |
| `app/routers/approvals.py` | approving a `review_reply` approval marks the reply approved; rejecting marks it rejected |
| `apps/web/app/(app)/monitor/page.tsx` | watchlist, alerts, change history, reply drafting + publish |
| `tests/test_monitor.py` (10) | the Phase 6 proof |

## Fetching rules (respected, not bypassed)

- `robots_allows(url)` reads the site's `robots.txt` and checks our user agent
  before any request; a disallow raises `FetchBlocked`.
- A response of 401, 403, 429 or 503 is treated as a block — recorded as
  `last_status='blocked'` and not retried harder. There is no CAPTCHA solving,
  no proxy rotation, no header spoofing.
- The fetcher is injectable (`monitor.get_fetcher()`), which is how the tests
  run offline.
- Feeds and permitted APIs use the same snapshot/diff path (fetch → text → hash).

## Change detection

- Snapshot = the full page text plus its sha256, http status and byte size.
- Unchanged hash → nothing is stored; `last_status='ok'`, `last_run_at` moves.
- Changed → a unified diff (in code, `difflib`) plus the two versions are sent
  to the gateway with a `ChangeAssessment` schema: `meaningful`, `importance`
  (low/medium/high), `summary`, `changes[]`, `recommended_action`.
- If the gateway fails, the change is **still recorded** with
  `meaningful=true, importance=medium` and a fallback summary — a change is
  never lost because the summariser was down.
- An alert is created **only** when `meaningful=true`; its severity follows
  importance. Alerts can be acknowledged or dismissed.
- The first run of a source is a baseline: snapshot stored, no change, no alert.

## Scheduling

Each source has `interval_minutes` (5–43200) and `last_run_at`.
`POST /workspaces/{id}/monitor/run-due` runs every enabled source whose interval
has elapsed, and skips the rest. A single source can be run on demand with
`POST /monitor/sources/{id}/run`.

## Review replies: approval is a hard gate

1. `POST /workspaces/{id}/review-replies` → the model drafts a reply
   (`ReviewReplyDraft`: reply, tone, addresses_issue, escalate).
2. The reply is stored as `pending_approval` and an approval request is created
   in the shared queue (`module='monitor'`, `source_type='review_reply'`,
   high risk when the model flagged escalation).
3. The draft can be edited while pending (`PATCH /review-replies/{id}`).
4. Approving the queue item sets the reply to `approved`; rejecting sets it to
   `rejected`.
5. `POST /review-replies/{id}/publish` succeeds **only** when the reply is
   `approved`; otherwise 409. Publishing records the action in the audit log.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| POST/GET | `/workspaces/{id}/monitor/sources` | watchlist |
| PATCH/DELETE | `/monitor/sources/{id}` | enable/disable, interval, remove |
| POST | `/monitor/sources/{id}/run` | run one source now |
| POST | `/workspaces/{id}/monitor/run-due` | run every due source |
| GET | `/monitor/sources/{id}/snapshots` | snapshot history (hash, size, status) |
| GET | `/workspaces/{id}/monitor/changes` | change history with summary + importance |
| GET | `/workspaces/{id}/alerts?status=` | alerts |
| POST | `/alerts/{id}/acknowledge` · `/alerts/{id}/dismiss` | alert status |
| POST/GET | `/workspaces/{id}/review-replies` | draft a reply / list replies |
| PATCH | `/review-replies/{id}` | edit the draft |
| POST | `/review-replies/{id}/publish` | publish an approved reply |

## What the tests prove

- Baseline → unchanged → changed: one snapshot while unchanged; a new snapshot,
  a change record and an alert once the content differs; the alert carries the
  model's importance; acknowledging it works; `last_status` is `changed`.
- A change the model calls not meaningful is recorded with `meaningful=false`
  and produces **no** alert.
- A robots block and a connection failure are recorded as `blocked` / `error`
  with `last_error`, and create no snapshot.
- `run-due` runs a source once, skips it before its interval elapses, runs it
  again when time has passed, and skips disabled sources.
- A drafted reply starts `pending_approval`; publishing before approval → 409;
  editing works while pending; approving in the shared queue flips it to
  `approved`; publish then succeeds and stamps `published_at`; a second publish
  → 409; a rejected reply can never be published.
- A reply the model flagged as escalation lands in the queue as high risk.
- Tenant isolation: another user gets 404 everywhere and zero rows in SQL.
- A non-http(s) URL is rejected; the diff is computed in code.

## Honest limitations

- The default fetcher (`httpx` + `robots.txt`) is not exercised in the test
  suite — tests inject a fake fetcher, so no real network is touched. It runs
  against real sites only when you add a source.
- No HTML-to-text extraction: the page's raw HTML is what gets hashed and
  diffed, so template noise (ads, counters) is filtered by the model's
  "meaningful" judgement, not by a parser.
- Publishing a review reply records the approval and the publication in NodeDesk
  but does not call Google Business Profile or any review platform API — that
  needs the platform's OAuth credentials (not part of this phase).
- `run-due` is a workspace-scoped endpoint. Wiring Celery beat to call it for
  every workspace is a Phase 7 worker task; the scheduling data (interval,
  last_run_at) is already there.
- Feeds/APIs are snapshotted as text; there is no per-item structured diff yet.
