# NodeDesk — Phase 9: Advanced Automation

Status: **built and tested.** 138 tests pass (127 from Phases 1–8 + 11 new).
The Next.js build is clean; `/workflow-builder` and `/simulator` ship.

---

## What Phase 9 adds

| Piece | Where | What it does |
| --- | --- | --- |
| Natural-language workflow builder | `POST /workspaces/{id}/workflows/from-description` | plain English → a proposed workflow (trigger, steps, approval gates, failure paths, required integrations, cost estimate) as a **draft** |
| Workflow simulator | `POST /workflows/{id}/simulate` | five scenarios — success, failure, missing integration, approval path, high volume (100 runs) — stored in their own table, never touching production |
| Automation replay | `POST /workflow-runs/{id}/replay` | copies a run's timeline into an isolated simulation run; never repeats a real action |
| Reusable templates | `GET /organizations/{id}/workflow-templates`, `POST /workflow-templates/{id}/clone` | three built-in templates (invoice intake, lead → appointment, review response) + per-agency templates |
| Runs and timeline | `POST /workflows/{id}/runs`, `GET /workflow-runs/{id}` | an inspectable timeline of steps; the run stops at the first approval gate |
| Activation gate | `POST /workflows/{id}/request-activation` | activating a workflow goes through the shared approval queue |

## The builder

`WorkflowDraft` (validated by the gateway): `name`, `summary`, `trigger`,
`trigger_detail`, `steps[]` (`name`, `kind` ai|validation|knowledge|approval|action|notify,
`module`, `description`, `requires_approval`, `on_failure`), `approval_gates`,
`failure_paths`, `required_integrations`, `estimated_cost_per_run_micros`.

**Missing configuration is computed, not guessed.** After the model answers,
the service checks the workspace's real state:

| integration | configured when |
| --- | --- |
| llm | always (the gateway) |
| knowledge | a knowledge document exists |
| calendar | booking settings exist |
| whatsapp | a WhatsApp channel exists |
| voice | voice settings are enabled |
| monitor | a monitor source exists |

Anything required but absent appears in `definition.missing_configuration` and
shows as a warning on the workflow.

## The simulator

Each scenario returns `passed`, a `summary` and `steps` (name, kind, status, note):

- **success** — every step would run in order; approval steps show `pending`.
- **failure** — passes only when every step has a failure path.
- **missing_integration** — fails while `missing_configuration` is non-empty.
- **approval_path** — passes only when the definition has an approval gate.
- **high_volume** — 100 runs, cost = per-run estimate × 100.

Simulations live in `workflow_simulations`; they never create a `workflow_runs`
row, and `workflow_runs.is_simulation` separates replays from real runs.

## Runs, replay and the audit timeline

A run is only allowed on an **active** workflow. It records steps
(`workflow_steps`) — kind, status, detail — and **stops at the first approval
gate** (`status: awaiting_approval`). Phase 9 does not execute external actions:
the run prepares the timeline a person would approve.

`replay` copies the timeline into a new run with `is_simulation = true`,
`replay_of = <original>`, every step marked `replayed: true`, and result
`"isolated replay — no external action was repeated"`. The original is
untouched, and a replay cannot itself be replayed (409).

## Activation

`request-activation` creates an approval (`module='workflow'`,
`source_type='workflow'`, high risk when configuration is missing). Approving it
in the shared queue sets the workflow `active`; rejecting returns it to `draft`.
`pause` / `resume` move between `active` and `paused`; a paused workflow cannot
run.

## Files

| File | Purpose |
| --- | --- |
| `migrations/0009_workflows.sql` | workflows, workflow_versions, workflow_runs, workflow_steps, workflow_simulations, workflow_templates + RLS + 3 built-in templates |
| `app/services/workflows.py` | builder, integration status, simulator, activation, runs, replay, templates |
| `app/routers/workflows.py` | the endpoints above |
| `app/schemas_workflows.py` | `WorkflowDraft` + API models |
| `app/routers/approvals.py` | approving a `workflow` approval activates it; rejecting returns it to draft |
| `apps/web/app/(app)/workflow-builder/page.tsx`, `.../simulator/page.tsx` | builder, step timeline, simulation table, runs + replay, templates |
| `tests/test_workflows.py` (11) | the Phase 9 proof |

## What the tests prove

- A description becomes a draft workflow: 4 steps, a gate, `missing_configuration`
  = `calendar: not configured` on a fresh workspace — and it clears once booking
  settings exist.
- The simulator runs all five scenarios; success/approval_path/failure pass,
  missing_integration fails with the missing item named, high_volume costs
  1,500,000 micros for 100 runs; **no production run is created**; an unknown
  scenario is 422.
- Activation requires approval: request → pending_approval → approve → active;
  reject → back to draft.
- A draft workflow cannot run (409); an active one records a run that stops at
  the gate (`awaiting_approval`, steps `ai ok`, `action ok`, `approval pending`).
- Replay is isolated (`is_simulation`, `replay_of`, every step `replayed: true`),
  the original is untouched, a replay cannot be replayed.
- Pause/resume work and a paused workflow cannot run.
- Built-in templates are listed and clone into a draft workflow; cloning the
  invoice template on a fresh workspace needs only `llm` → no missing config.
- Tenant isolation: another user gets 404 everywhere and zero rows in SQL.

## Honest limitations

- No executor: a run records the timeline and stops at the approval gate. It
  does not call WhatsApp, the calendar, or any external API — that wiring is the
  next step after Phase 9.
- Workflow versions are stored (v1 at creation); there is no edit endpoint that
  bumps the version yet.
- `estimated_cost_per_run_micros` comes from the model's answer and is labelled
  as an estimate; the simulator's high-volume figure is that number × 100.
- Templates are built-in (three) plus nothing custom yet — creating a new
  template from a workflow is not implemented.
