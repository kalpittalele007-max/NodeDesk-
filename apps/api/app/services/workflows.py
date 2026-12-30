"""Phase 9 — Advanced Automation.

  * Natural-language workflow builder: a plain-English request becomes a
    proposed workflow (trigger, steps, approval gates, failure paths, required
    integrations, cost estimate). It is created as a DRAFT.
  * Workflow simulator: scenarios against the definition — success, failure,
    missing integration, approval path, high volume. Simulation never calls an
    external system and is stored in its own table.
  * Automation replay: a run's timeline is inspectable step by step; replay
    copies it into an isolated simulation run and never repeats a real action.
  * Reusable templates: built-in (organization_id NULL) + per-agency.

Nothing in this module executes a real-world action. A run records the timeline
and stops at the first approval gate; activation of a workflow itself needs an
approval from the shared queue.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..schemas_workflows import WorkflowDraft
from . import approvals as approvals_service
from . import audit, llm_gateway

INTEGRATION_KEYS = ["llm", "knowledge", "calendar", "whatsapp", "voice", "monitor"]
SCENARIOS = ["success", "failure", "missing_integration", "approval_path", "high_volume"]
HIGH_VOLUME_RUNS = 100

NL_SYSTEM_PROMPT = (
    "You design automation workflows for a small business running on NodeDesk. "
    "Available modules: invoices (invoice extraction + deterministic validation), knowledge (grounded FAQ answers), "
    "support (support conversations), leads (lead qualification), booking (calendar availability + appointments), "
    "whatsapp (Meta Cloud API messages), monitor (page change detection + review replies), voice (phone receptionist). "
    "Return a workflow: name, summary, trigger, trigger_detail, steps (each with name, kind "
    "ai|validation|knowledge|approval|action|notify, module, description, requires_approval, on_failure), "
    "approval_gates, failure_paths, required_integrations (only from: llm, knowledge, calendar, whatsapp, voice, monitor), "
    "estimated_cost_per_run_micros (an integer). Always put an approval gate before any external action. "
    "Reply with JSON only."
)


class WorkflowError(Exception):
    pass


class WorkflowNotFound(WorkflowError):
    pass


# ---------------------------------------------------------------------------
# Integration status (deterministic — never guessed by the model)
# ---------------------------------------------------------------------------


def integration_status(session: Session, workspace_id: str) -> dict[str, bool]:
    row = session.execute(
        text(
            "select true as llm, "
            "  exists(select 1 from public.knowledge_documents where workspace_id = :ws) as knowledge, "
            "  exists(select 1 from public.booking_settings where workspace_id = :ws) as calendar, "
            "  exists(select 1 from public.whatsapp_channels where workspace_id = :ws) as whatsapp, "
            "  coalesce((select enabled from public.voice_settings where workspace_id = :ws), false) as voice, "
            "  exists(select 1 from public.monitor_sources where workspace_id = :ws) as monitor"
        ),
        {"ws": str(workspace_id)},
    ).mappings().one()
    return {k: bool(v) for k, v in dict(row).items()}


def missing_configuration(required: list[str], status: dict[str, bool]) -> list[str]:
    return [f"{key}: not configured" for key in required if not status.get(key, False)]


# ---------------------------------------------------------------------------
# Natural-language builder
# ---------------------------------------------------------------------------


def _workflow_row(session: Session, workflow_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.workflows where id = :id"), {"id": str(workflow_id)}
    ).mappings().first()
    return dict(row) if row else None


def get_workflow(session: Session, workflow_id: str) -> dict | None:
    workflow = _workflow_row(session, workflow_id)
    if workflow is None:
        return None
    rows = session.execute(
        text("select version, note, created_at from public.workflow_versions where workflow_id = :id "
             "order by version desc"),
        {"id": str(workflow_id)},
    ).mappings().all()
    workflow["versions"] = [dict(r) for r in rows]
    return workflow


def list_workflows(session: Session, workspace_id: str) -> list[dict]:
    rows = session.execute(
        text("select * from public.workflows where workspace_id = :ws order by created_at desc"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def propose_workflow(session: Session, *, organization_id: str, workspace_id: str,
                     description: str, actor_user_id: str | None = None) -> dict:
    try:
        result = llm_gateway.generate_structured_output(
            session,
            organization_id=str(organization_id),
            workspace_id=str(workspace_id),
            target_schema=WorkflowDraft,
            system_prompt=NL_SYSTEM_PROMPT,
            user_prompt=f"Business process, in the owner's words:\n{description}",
            metadata={"module": "workflows"},
            max_output_tokens=1500,
        )
        draft: WorkflowDraft = result.data  # type: ignore[assignment]
    except llm_gateway.LLMGatewayError as exc:
        raise WorkflowError(f"could not draft a workflow: {exc}") from exc

    status = integration_status(session, workspace_id)
    required = [k for k in draft.required_integrations if k in INTEGRATION_KEYS]
    missing = missing_configuration(required, status)

    definition: dict[str, Any] = {
        "trigger": draft.trigger,
        "trigger_detail": draft.trigger_detail,
        "summary": draft.summary,
        "steps": [step.model_dump() for step in draft.steps],
        "approval_gates": draft.approval_gates,
        "failure_paths": draft.failure_paths,
        "required_integrations": required,
        "missing_configuration": missing,
        "estimated_cost_per_run_micros": int(draft.estimated_cost_per_run_micros),
    }

    workflow = session.execute(
        text(
            "insert into public.workflows (organization_id, workspace_id, name, description, definition, created_by) "
            "values (:org, :ws, :name, :desc, cast(:def as jsonb), :by) returning *"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "name": draft.name,
         "desc": description, "def": json.dumps(definition),
         "by": str(actor_user_id) if actor_user_id else None},
    ).mappings().one()

    session.execute(
        text("insert into public.workflow_versions (workflow_id, organization_id, workspace_id, version, definition, "
             "note, created_by) values (:wf, :org, :ws, 1, cast(:def as jsonb), :note, :by)"),
        {"wf": str(workflow["id"]), "org": str(organization_id), "ws": str(workspace_id),
         "def": json.dumps(definition), "note": "initial draft from the description",
         "by": str(actor_user_id) if actor_user_id else None},
    )
    audit.write_audit(
        session, organization_id=str(organization_id), workspace_id=str(workspace_id),
        actor_user_id=actor_user_id, action="workflow.proposed", entity_type="workflow",
        entity_id=str(workflow["id"]), metadata={"name": draft.name, "missing": missing},
    )
    return get_workflow(session, str(workflow["id"])) or dict(workflow)


# ---------------------------------------------------------------------------
# Simulator — never touches a real integration
# ---------------------------------------------------------------------------


def _sim_steps(definition: dict, scenario: str, missing: list[str]) -> tuple[list[dict], bool, str]:
    steps = definition.get("steps") or []
    gates = definition.get("approval_gates") or []
    failure_paths = definition.get("failure_paths") or []

    if scenario == "success":
        sim = [{"name": s.get("name", f"step {i}"), "kind": s.get("kind", "action"),
                "status": "pending" if (s.get("kind") == "approval" or s.get("requires_approval")) else "ok",
                "note": "would wait for a person" if (s.get("kind") == "approval" or s.get("requires_approval")) else "would run"}
               for i, s in enumerate(steps)]
        if not steps:
            return [], False, "the workflow has no steps"
        return sim, True, f"{len(steps)} step(s) would run in order"

    if scenario == "failure":
        sim = []
        for i, s in enumerate(steps):
            has_path = bool(s.get("on_failure")) or bool(failure_paths)
            sim.append({"name": s.get("name", f"step {i}"), "kind": s.get("kind", "action"),
                        "status": "ok" if has_path else "failed",
                        "note": s.get("on_failure") or (failure_paths[0] if failure_paths else "no failure path defined")})
        passed = all(item["status"] == "ok" for item in sim)
        summary = "every step has a failure path" if passed else "at least one step has no failure path"
        return sim, passed, summary

    if scenario == "missing_integration":
        if missing:
            return ([{"name": m, "kind": "integration", "status": "failed", "note": "required but not configured"}
                     for m in missing], False, "missing configuration: " + ", ".join(missing))
        return ([{"name": "integrations", "kind": "integration", "status": "ok", "note": "all required integrations configured"}],
                True, "all required integrations are configured")

    if scenario == "approval_path":
        approval_steps = [s for s in steps if s.get("kind") == "approval" or s.get("requires_approval")]
        if approval_steps or gates:
            names = [s.get("name", "approval") for s in approval_steps] or gates
            return ([{"name": n, "kind": "approval", "status": "pending", "note": "a person decides here"} for n in names],
                    True, "an approval checkpoint exists: " + ", ".join(names))
        return ([{"name": "approval", "kind": "approval", "status": "failed",
                  "note": "no approval gate in the definition"}], False, "no approval checkpoint defined")

    if scenario == "high_volume":
        per_run = int(definition.get("estimated_cost_per_run_micros") or 0)
        return ([{"name": f"{HIGH_VOLUME_RUNS} runs", "kind": "volume", "status": "ok",
                  "note": f"estimated ${per_run * HIGH_VOLUME_RUNS / 1_000_000:.4f} for {HIGH_VOLUME_RUNS} runs"}],
                True, f"{HIGH_VOLUME_RUNS} runs estimated at ${per_run * HIGH_VOLUME_RUNS / 1_000_000:.4f}")

    return [], False, f"unknown scenario {scenario!r}"


def simulate_workflow(session: Session, workflow_id: str, *,
                      scenarios: list[str] | None = None) -> list[dict]:
    workflow = _workflow_row(session, workflow_id)
    if workflow is None:
        raise WorkflowNotFound("workflow not found")
    definition = workflow["definition"] or {}
    status = integration_status(session, str(workflow["workspace_id"]))
    missing = missing_configuration([k for k in (definition.get("required_integrations") or []) if k in INTEGRATION_KEYS], status)
    per_run = int(definition.get("estimated_cost_per_run_micros") or 0)

    out: list[dict] = []
    for scenario in (scenarios or SCENARIOS):
        if scenario not in SCENARIOS:
            raise WorkflowError(f"unknown scenario {scenario!r}")
        steps, passed, summary = _sim_steps(definition, scenario, missing)
        cost = per_run * HIGH_VOLUME_RUNS if scenario == "high_volume" else per_run
        row = session.execute(
            text(
                "insert into public.workflow_simulations "
                "(workflow_id, organization_id, workspace_id, scenario, passed, summary, steps, estimated_cost_micros) "
                "values (:wf, :org, :ws, :scenario, :passed, :summary, cast(:steps as jsonb), :cost) returning *"
            ),
            {"wf": str(workflow_id), "org": str(workflow["organization_id"]), "ws": str(workflow["workspace_id"]),
             "scenario": scenario, "passed": bool(passed), "summary": summary,
             "steps": json.dumps(steps), "cost": cost},
        ).mappings().one()
        out.append(dict(row))
    return out


def list_simulations(session: Session, workflow_id: str, limit: int = 100) -> list[dict]:
    rows = session.execute(
        text("select * from public.workflow_simulations where workflow_id = :wf "
             "order by created_at desc limit :limit"),
        {"wf": str(workflow_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Activation — through the shared approval queue
# ---------------------------------------------------------------------------


def request_activation(session: Session, workflow_id: str, *, actor_user_id: str | None = None) -> dict:
    workflow = _workflow_row(session, workflow_id)
    if workflow is None:
        raise WorkflowNotFound("workflow not found")
    if workflow["status"] != "draft":
        raise WorkflowError(f"a {workflow['status']} workflow cannot be sent for activation")

    definition = workflow["definition"] or {}
    missing = definition.get("missing_configuration") or []
    approval = approvals_service.create_approval(
        session,
        organization_id=str(workflow["organization_id"]),
        workspace_id=str(workflow["workspace_id"]),
        module="workflow",
        title=f"Activate workflow: {workflow['name']}",
        summary="A workflow is ready to be activated. Nothing runs until this is approved.",
        proposed_action={"action": "activate_workflow", "workflow_id": str(workflow_id)},
        validation=[{"check": "missing_configuration", "ok": not missing,
                     "detail": ", ".join(missing) if missing else "all configured"}],
        risk_level="high" if missing else "medium",
        priority="high" if missing else "normal",
        requested_by="workflow-builder",
        source_type="workflow",
        source_id=str(workflow_id),
    )
    row = session.execute(
        text("update public.workflows set status = 'pending_approval', activation_approval_id = :a, "
             "updated_at = now() where id = :id returning *"),
        {"a": str(approval["id"]), "id": str(workflow_id)},
    ).mappings().one()
    return dict(row)


def set_status(session: Session, workflow_id: str, status: str) -> dict | None:
    """Used by the approvals hook (activate) and by the pause/resume endpoint."""
    row = session.execute(
        text("update public.workflows set status = :s, updated_at = now() where id = :id returning *"),
        {"s": status, "id": str(workflow_id)},
    ).mappings().first()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Runs and replay
# ---------------------------------------------------------------------------


def _run_row(session: Session, run_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.workflow_runs where id = :id"), {"id": str(run_id)}
    ).mappings().first()
    return dict(row) if row else None


def get_run(session: Session, run_id: str) -> dict | None:
    run = _run_row(session, run_id)
    if run is None:
        return None
    steps = session.execute(
        text("select step_index, name, kind, status, detail, created_at from public.workflow_steps "
             "where run_id = :id order by step_index"),
        {"id": str(run_id)},
    ).mappings().all()
    run["steps"] = [dict(s) for s in steps]
    return run


def record_run(session: Session, workflow_id: str, *, input_data: dict | None = None,
               actor_user_id: str | None = None) -> dict:
    """Record a run timeline. It stops at the first approval gate.

    Phase 9 does not execute external actions: a run prepares the timeline a
    person would approve, and nothing leaves the system.
    """
    workflow = _workflow_row(session, workflow_id)
    if workflow is None:
        raise WorkflowNotFound("workflow not found")
    if workflow["status"] != "active":
        raise WorkflowError("only an active workflow can run — activate it first")

    definition = workflow["definition"] or {}
    steps = definition.get("steps") or []

    run = session.execute(
        text(
            "insert into public.workflow_runs (workflow_id, organization_id, workspace_id, status, trigger, input) "
            "values (:wf, :org, :ws, 'running', cast(:trigger as jsonb), cast(:input as jsonb)) returning *"
        ),
        {"wf": str(workflow_id), "org": str(workflow["organization_id"]), "ws": str(workflow["workspace_id"]),
         "trigger": json.dumps({"trigger": definition.get("trigger"), "detail": definition.get("trigger_detail")}),
         "input": json.dumps(input_data or {})},
    ).mappings().one()

    stopped_at = None
    for index, step in enumerate(steps):
        kind = step.get("kind", "action")
        is_gate = kind == "approval" or bool(step.get("requires_approval"))
        if is_gate:
            session.execute(
                text("insert into public.workflow_steps (run_id, organization_id, workspace_id, step_index, name, kind, "
                     "status, detail) values (:run, :org, :ws, :idx, :name, :kind, 'pending', cast(:detail as jsonb))"),
                {"run": str(run["id"]), "org": str(workflow["organization_id"]), "ws": str(workflow["workspace_id"]),
                 "idx": index, "name": step.get("name", f"step {index}"), "kind": "approval",
                 "detail": json.dumps({"gate": True, "note": "waiting for a person"})},
            )
            stopped_at = index
            break
        session.execute(
            text("insert into public.workflow_steps (run_id, organization_id, workspace_id, step_index, name, kind, "
                 "status, detail) values (:run, :org, :ws, :idx, :name, :kind, 'ok', cast(:detail as jsonb))"),
            {"run": str(run["id"]), "org": str(workflow["organization_id"]), "ws": str(workflow["workspace_id"]),
             "idx": index, "name": step.get("name", f"step {index}"), "kind": kind,
             "detail": json.dumps({"prepared": True})},
        )

    status = "awaiting_approval" if stopped_at is not None else "succeeded"
    result = {
        "steps_recorded": (stopped_at + 1) if stopped_at is not None else len(steps),
        "stopped_at_gate": stopped_at,
        "note": "a run records the timeline; external actions are not executed in Phase 9",
    }
    session.execute(
        text("update public.workflow_runs set status = :s, result = cast(:r as jsonb), finished_at = now() "
             "where id = :id"),
        {"s": status, "r": json.dumps(result), "id": str(run["id"])},
    )
    audit.write_audit(
        session, organization_id=str(workflow["organization_id"]), workspace_id=str(workflow["workspace_id"]),
        actor_user_id=actor_user_id, action="workflow.run_recorded", entity_type="workflow_run",
        entity_id=str(run["id"]), metadata={"workflow_id": str(workflow_id), "status": status},
    )
    return get_run(session, str(run["id"])) or dict(run)


def list_runs(session: Session, workflow_id: str, limit: int = 50) -> list[dict]:
    rows = session.execute(
        text("select * from public.workflow_runs where workflow_id = :wf order by started_at desc limit :limit"),
        {"wf": str(workflow_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


def replay_run(session: Session, run_id: str, *, actor_user_id: str | None = None) -> dict:
    """Copy a run's timeline into an isolated simulation run.

    No external action is repeated: the replay writes only simulation rows.
    """
    original = get_run(session, run_id)
    if original is None:
        raise WorkflowNotFound("run not found")
    if original["is_simulation"]:
        raise WorkflowError("a simulation run cannot be replayed")

    replay = session.execute(
        text(
            "insert into public.workflow_runs (workflow_id, organization_id, workspace_id, status, trigger, input, "
            "result, is_simulation, replay_of) "
            "values (:wf, :org, :ws, 'succeeded', cast(:trigger as jsonb), cast(:input as jsonb), "
            "        cast(:result as jsonb), true, :orig) returning *"
        ),
        {"wf": str(original["workflow_id"]), "org": str(original["organization_id"]),
         "ws": str(original["workspace_id"]),
         "trigger": json.dumps(original.get("trigger") or {}),
         "input": json.dumps(original.get("input") or {}),
         "result": json.dumps({"replay_of": str(run_id),
                               "note": "isolated replay — no external action was repeated"}),
         "orig": str(run_id)},
    ).mappings().one()

    for step in original.get("steps", []):
        session.execute(
            text("insert into public.workflow_steps (run_id, organization_id, workspace_id, step_index, name, kind, "
                 "status, detail) values (:run, :org, :ws, :idx, :name, :kind, :status, cast(:detail as jsonb))"),
            {"run": str(replay["id"]), "org": str(original["organization_id"]), "ws": str(original["workspace_id"]),
             "idx": step["step_index"], "name": step["name"], "kind": step["kind"],
             "status": "ok" if step["status"] != "failed" else "failed",
             "detail": json.dumps({"replayed": True, "original_status": step["status"],
                                   "source_step": step["step_index"]})},
        )

    audit.write_audit(
        session, organization_id=str(original["organization_id"]), workspace_id=str(original["workspace_id"]),
        actor_user_id=actor_user_id, action="workflow.run_replayed", entity_type="workflow_run",
        entity_id=str(replay["id"]), metadata={"replay_of": str(run_id)},
    )
    return get_run(session, str(replay["id"])) or dict(replay)


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


def list_templates(session: Session, organization_id: str) -> list[dict]:
    rows = session.execute(
        text("select * from public.workflow_templates where organization_id is null or organization_id = :org "
             "order by (organization_id is not null), name"),
        {"org": str(organization_id)},
    ).mappings().all()
    out = []
    for r in rows:
        item = dict(r)
        item["is_builtin"] = item.get("organization_id") is None
        out.append(item)
    return out


def clone_template(session: Session, *, template_id: str, workspace_id: str,
                   actor_user_id: str | None = None) -> dict:
    template = session.execute(
        text("select * from public.workflow_templates where id = :id"), {"id": str(template_id)}
    ).mappings().first()
    if template is None:
        raise WorkflowNotFound("template not found")

    workspace = session.execute(
        text("select organization_id from public.workspaces where id = :ws"), {"ws": str(workspace_id)}
    ).mappings().first()
    if workspace is None:
        raise WorkflowNotFound("workspace not found")

    definition = dict(template["definition"] or {})
    status = integration_status(session, workspace_id)
    required = [k for k in (definition.get("required_integrations") or []) if k in INTEGRATION_KEYS]
    definition["required_integrations"] = required
    definition["missing_configuration"] = missing_configuration(required, status)

    workflow = session.execute(
        text(
            "insert into public.workflows (organization_id, workspace_id, name, description, definition, created_by) "
            "values (:org, :ws, :name, :desc, cast(:def as jsonb), :by) returning *"
        ),
        {"org": str(workspace["organization_id"]), "ws": str(workspace_id), "name": template["name"],
         "desc": template["description"], "def": json.dumps(definition),
         "by": str(actor_user_id) if actor_user_id else None},
    ).mappings().one()
    session.execute(
        text("insert into public.workflow_versions (workflow_id, organization_id, workspace_id, version, definition, "
             "note, created_by) values (:wf, :org, :ws, 1, cast(:def as jsonb), :note, :by)"),
        {"wf": str(workflow["id"]), "org": str(workspace["organization_id"]), "ws": str(workspace_id),
         "def": json.dumps(definition), "note": f"cloned from template {template['key']}",
         "by": str(actor_user_id) if actor_user_id else None},
    )
    return get_workflow(session, str(workflow["id"])) or dict(workflow)
