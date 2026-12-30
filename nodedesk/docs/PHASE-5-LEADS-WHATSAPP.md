# NodeDesk — Phase 5: Module 2 — Lead Qualifier & Appointment Booker + WhatsApp Cloud API

Status: **built and tested.** 98 tests pass (81 from Phases 1–4 + 17 new).
The Next.js build is clean and `/leads` ships with the module.

---

## What it does

```
website chat widget  ─┐
WhatsApp webhook     ──┼─► one inbound message
                      │
                      ▼
        find/create lead → store message → LLM gateway (LeadTurn schema)
                      │
        merge captured details · score against the workspace's criteria
                      │
   wants to book? → REAL slots from the calendar (working hours, holidays,
                    timezone, existing appointments) → offered to the lead
                      │
   lead picks a slot → only an OFFERED slot can be booked → appointment
                    (advisory-lock trigger makes double-booking impossible)
                      │
   uncertain / model failed → escalate: lead + conversation 'escalated', ticket
```

WhatsApp: Meta Cloud API only — GET verification handshake, raw-body
`X-Hub-Signature-256` HMAC, unique message-id dedupe, 24-hour service-window
tracking, approved templates outside the window, consent/opt-out, delivery
status updates.

## Files

| File | Purpose |
| --- | --- |
| `migrations/0005_leads_whatsapp.sql` | 10 tables + the no-overlap trigger + system-context policies |
| `app/services/booking.py` | settings, availability, book / reschedule / cancel |
| `app/services/leads.py` | criteria, leads, conversations, the qualifier turn |
| `app/services/whatsapp.py` | Meta client, signature, parsing, inbox, window, outbound |
| `app/routers/leads.py` | criteria, leads, chat messages, availability, appointments |
| `app/routers/whatsapp.py` | webhook GET/POST, channels, messages, contacts, templates, send |
| `app/schemas_leads.py`, `app/schemas_whatsapp.py` | `LeadTurn` + API models |
| `apps/web/app/(app)/leads/page.tsx` | availability, leads, chat, appointments, WhatsApp log |
| `tests/test_leads_booking.py` (7) · `tests/test_whatsapp.py` (10) | the Phase 5 proof |

## Calendar and booking

- **Settings per workspace** (`booking_settings`): IANA timezone, slot length,
  buffer, lead time, working hours per weekday, holidays.
- **Availability** is computed, not stored: for each day in the window, each
  working-hours range is walked in slot steps, holidays are skipped, past
  times (plus lead time) are skipped, and any slot overlapping a `scheduled` /
  `confirmed` appointment is skipped.
- **Double booking is impossible at the database level.** A `BEFORE INSERT OR
  UPDATE` trigger takes a per-workspace advisory lock, then refuses any
  overlapping range for the same workspace (`23P01`). The API maps that to 409.
  The trigger function is `SECURITY DEFINER` so the check sees the whole
  workspace regardless of who inserts.
- **Duplicate-request protection:** an optional `idempotency_key` on a booking
  returns the existing appointment instead of creating a second one.
- **Reschedule / cancel:** reschedule re-checks the grid and the overlap; a
  cancelled or completed appointment cannot be rescheduled.

## The qualifier

`LeadTurn` (validated by the gateway): `reply`, `name`, `phone`, `email`,
`intent`, `answers{}`, `wants_to_book`, `selected_slot`, `uncertain`.

- **Criteria are yours:** `lead_criteria` rows (key, question, required, weight).
  Score = Σ weight of answered criteria ÷ Σ all weights × 100, computed in code.
  Status: `qualifying` while a required criterion is missing, else `qualified`
  (score ≥ 50) or `unqualified`.
- **The model never invents a slot.** Slots come from `available_slots()` and
  are passed to the model; a `selected_slot` is booked only if it matches (same
  instant) one of the slots we actually offered, and is still free.
- **Escalation:** `uncertain` (or a gateway failure) sets lead and conversation
  to `escalated` and opens a ticket.
- **Verified business facts** from the Business Brain are given to the model as
  authoritative context.

## WhatsApp Cloud API (official only)

| Requirement | Implementation |
| --- | --- |
| Webhook GET verification | `GET /webhooks/whatsapp` echoes `hub.challenge` for our verify token |
| Raw-body HMAC verification | `X-Hub-Signature-256` checked with `hmac.compare_digest` on the raw bytes |
| Unique message ID storage | `whatsapp_messages.wa_message_id` unique; `ON CONFLICT DO NOTHING` → duplicate ignored |
| Immediate processing | webhook acks after durable storage; the lead flow runs in the same request and the event is recorded in the outbox |
| 24-hour service window | `service_window_open()` looks at the last inbound message; free-form text only inside it |
| Approved templates outside it | `whatsapp_templates` (status must be `approved`); otherwise 409 |
| Consent and opt-out | `whatsapp_contacts.consent`; an opted-out contact is never messaged; an inbound message consents unless they opted out |
| Delivery / failure tracking | `status` on each message; Meta `statuses` webhooks update `delivered` / `read` / `failed` |
| Tenant resolution | `phone_number_id` → `whatsapp_channels` → one workspace (definer function) |

**System context for webhooks.** A webhook has no logged-in user. After the
signature check, the handler sets `app.system_workspace_id` to the one workspace
the phone number resolves to (transaction-local). Phase 5 policies accept
`can_access_workspace(workspace_id) OR workspace_id = app.system_workspace_id()`,
and the four existing tables the flow touches (`usage_ledger`, `audit_logs`,
`tickets`, `business_facts`) were widened the same way. A normal API request
never sets that setting.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET/POST | `/webhooks/whatsapp` | Meta verification + inbound events |
| GET/POST | `/workspaces/{id}/whatsapp/channels` | phone_number_id → workspace |
| GET | `/workspaces/{id}/whatsapp/messages?phone=` | message log (both directions, status) |
| GET | `/workspaces/{id}/whatsapp/contacts` | consent state |
| POST | `/workspaces/{id}/whatsapp/contacts/{phone}/consent` | opt in / opt out |
| GET/POST | `/workspaces/{id}/whatsapp/templates` | approved templates |
| POST | `/workspaces/{id}/whatsapp/send` | send text (in window) or template (outside) |
| GET/POST | `/workspaces/{id}/lead-criteria` · DELETE `/lead-criteria/{id}` | qualification criteria |
| POST | `/workspaces/{id}/leads/message` | website chat: one message in, qualifier reply out |
| GET | `/workspaces/{id}/leads` · `/leads/{id}` | leads |
| GET | `/workspaces/{id}/lead-conversations` · `/lead-conversations/{id}` | transcripts |
| GET/PUT | `/workspaces/{id}/booking-settings` | timezone, slots, working hours, holidays |
| GET | `/workspaces/{id}/availability?days=7&limit=10` | real open slots |
| GET/POST | `/workspaces/{id}/appointments` | list / book |
| POST | `/appointments/{id}/reschedule` · `/appointments/{id}/cancel` | move / cancel |

## Data model (new tables)

`leads`, `lead_criteria`, `lead_conversations`, `lead_messages`,
`appointments`, `booking_settings`, `whatsapp_channels`, `whatsapp_contacts`,
`whatsapp_messages`, `whatsapp_templates` — all with `ENABLE` + `FORCE ROW
LEVEL SECURITY`.

## What the tests prove

- Availability respects working hours exactly (09:00–11:00 → 09:00, 09:30, 10:00,
  10:30 in Asia/Kolkata), and a holiday removes the day.
- A slot can be booked once; a second request → 409; the same idempotency key →
  the same appointment; a raw overlapping INSERT is refused by the database.
- Reschedule moves the appointment, clashes return 409, cancel works and a
  cancelled appointment cannot be rescheduled.
- The qualifier captures details, scores against criteria (50.0), offers real
  slots, and books the offered slot on the next message → lead `booked`.
- A `selected_slot` that was never offered is not booked; real slots are
  re-offered instead.
- An uncertain turn escalates and opens a ticket.
- WhatsApp: GET verification (right/wrong token), bad signature → 401, inbound
  message → lead created + reply sent via the (fake) Cloud API client + both
  directions logged, duplicate message id ignored, delivery status recorded,
  outside-window text refused, template accepted, opted-out contact never
  messaged (and not re-consented by an inbound), unknown phone_number_id ignored.
- Tenant isolation: another user gets 404 everywhere and zero rows in SQL.

## Honest limitations

- The Meta client (`send_text` / `send_template`) is written against the Graph
  API but the tests use a fake client; it is not exercised against Meta without
  your access token and a real phone number.
- Media messages (images, audio, documents) are stored as type `image`/`audio`
  with no body; downloading temporary media in a worker is not implemented yet.
- Inbound processing runs in the webhook request right after durable storage
  (idempotent by message status). The outbox event is recorded for the worker;
  moving the work fully into the Celery worker is a config change for Phase 7.
- Only the website chat widget and WhatsApp are wired; other messaging channels
  are not.
- The qualifier's reply quality depends on the model; with the stub provider the
  conversation text is canned while all the booking/scoring logic is real.
