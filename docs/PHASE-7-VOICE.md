# NodeDesk — Phase 7: Module 5 — AI Voice Receptionist

Status: **built and tested** (the API half). 119 tests pass (108 from Phases 1–6
+ 11 new). The Next.js build is clean and `/voice` ships with the module.
The LiveKit worker in `apps/voice/` is written but **not executed** in the build
sandbox — it needs a LiveKit project, a SIP trunk and STT/TTS credentials.

---

## How it fits together

```
caller ──SIP──► LiveKit room ──► apps/voice/agent.py  (VAD → STT → LLM → TTS)
                                     │  one HTTPS call per caller utterance
                                     ▼
   POST /workspaces/{ws}/voice/calls            → greeting (with recording disclosure) + call id
   POST /workspaces/{ws}/voice/calls/{id}/turns → reply  (FAQ or booking)
   POST /workspaces/{ws}/voice/calls/{id}/end   → outcome + duration
                                     │
        reuses Module 3 support.answer_question (knowledge base, citations, escalation)
        reuses Module 2 leads.handle_lead_message + calendar (slots, booking, qualification)
```

The voice channel is just another channel: it answers from the **same**
knowledge base as the support agent and books into the **same** calendar as the
chat/WhatsApp qualifier. Nothing is duplicated.

## Files

| File | Purpose |
| --- | --- |
| `migrations/0007_voice.sql` | `voice_settings`, `call_logs`, `call_transcripts` + RLS + system-context policies + `app.workspace_organization()` |
| `app/services/voice.py` | settings, call lifecycle, the turn router, consent, metrics (p50/p95) |
| `app/routers/voice.py` | settings, calls, transcript, metrics (user) + worker endpoints (service token) |
| `app/schemas_voice.py` | API models |
| `app/deps.py` | `require_service_token`, `get_service_workspace` (X-Service-Token → system context for one workspace) |
| `apps/voice/agent.py` | LiveKit Agents 1.8.x worker: silero VAD, STT, NodeDesk turn LLM, TTS, barge-in |
| `apps/voice/requirements.txt`, `Dockerfile` | worker image |
| `apps/web/app/(app)/voice/page.tsx` | settings, metrics cards, call logs, transcript viewer |
| `tests/test_voice.py` (11) | the Phase 7 proof |

## What the API does

- **Settings per workspace:** enabled, greeting, voice, language, recording
  disclosure, require_consent, transfer number, max call seconds.
- **Start call** (worker, service token): refuses with 409 when the receptionist
  is disabled; returns the greeting with the recording disclosure appended and
  `consent: "pending"` (or `not_required` when consent is off).
- **Turn:** stores the caller utterance, routes it:
  - a request for a human → handoff reply (`handoff: true`);
  - a booking request (or an existing lead conversation on this call) →
    `leads.handle_lead_message(channel="voice")` — real slots, real booking,
    same qualification criteria, outcome `booked` when the appointment is made;
  - anything else → `support.answer_question` — grounded answer with citations,
    escalation → handoff.
  Then stores the assistant reply, records `ttfa_ms` / `turn_ms`, and updates
  the call outcome.
- **Consent:** `consent: "granted"` records it; `"declined"` ends the call
  immediately with outcome `consent_declined` (further turns → 409).
- **End call:** outcome (`answered | booked | handoff | missed | failed |
  consent_declined`), duration, optional error.
- **Metrics:** calls, answered, booked, handoff, failed, missed,
  consent_declined, booking completion rate, TTFA p50/p95, turn latency
  p50/p95. Sub-800 ms time-to-first-audio is a target, not a guarantee — the
  number is measured, not promised (`VOICE_TTFA_TARGET_MS=800`).

## Access model

The worker has no user session. It authenticates with `X-Service-Token`
(`VOICE_SERVICE_TOKEN`) and passes the workspace id; the API resolves the
organisation with a definer function and sets `app.system_workspace_id` for the
transaction only — the same mechanism the WhatsApp webhook uses. User endpoints
(`/voice/calls/{id}`, settings, metrics) still use the normal JWT + RLS.

## The LiveKit worker (`apps/voice/agent.py`)

- `AgentSession(vad=silero.VAD.load(), stt=..., llm=NodeDeskTurnLLM(...), tts=...,
  allow_interruptions=True)` — VAD → STT → LLM → TTS, with barge-in.
- `NodeDeskTurnLLM` implements `llm.LLM.chat()`: it posts the caller's utterance
  to the turn endpoint and streams the reply back; on any error it returns a
  safe "let me transfer you" line instead of silence.
- Job metadata (set by the SIP dispatch rule) carries
  `{workspace_id, from_number, provider_call_id}`.
- On disconnect it reports the outcome and duration.

**Not verified:** the exact `livekit-agents` 1.8.x imports/plugin names and the
SIP dispatch rule setup. Run it against LiveKit Cloud before trusting it.

## What the tests prove

- Settings default to disabled; updating greeting/voice/enabled works.
- Calls need the service token (401 without / wrong) and a 409 when the
  receptionist is disabled.
- Start call returns a greeting that contains the recording disclosure and
  `consent: pending`.
- A FAQ turn answers from the knowledge base (with the citation), stores a
  three-part transcript, records `ttfa_ms`.
- A booking turn offers real slots through the shared calendar; the follow-up
  picks an offered slot and the appointment is created (`outcome: booked`,
  `appointment_id` set, appointment phone = caller number).
- "Can I speak to a human" → handoff; ending the call records handoff + duration.
- Declining consent ends the call (`consent_declined`) and blocks further turns
  with 409; granting consent is recorded.
- Metrics: p50 = 700 ms, p95 = 900 ms from TTFA samples 600/700/900; counts and
  booking rate come from the call log.
- Tenant isolation: another user gets 404 and zero rows in SQL.

## Honest limitations

- No real telephony: nothing here dials, records audio or talks to LiveKit —
  the worker file is unexecuted and needs your LiveKit/SIP/STT/TTS accounts.
- Time to first audio depends on STT/TTS/network; the API measures the LLM turn
  it can see (`ttfa_ms` is whatever the worker reports), and the sub-800 ms
  figure is a target, not a guarantee.
- The turn router is keyword-based for "book" and "human" before falling back
  to the knowledge answer — a caller who phrases a booking oddly lands in FAQ.
- Call audio itself is not stored; only the transcript.
- Handoff sets `handoff: true` and a transfer number in settings; actually
  transferring the SIP call is the worker's job (`ctx.room` / SIP transfer),
  left for when LiveKit is connected.
