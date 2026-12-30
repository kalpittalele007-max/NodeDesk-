from __future__ import annotations

import json

from sqlalchemy import text

from app.services import llm_gateway
from helpers import auth, create_org, create_workspace, signup, tenant_session


def _draft(**overrides) -> str:
    draft = {
        "name": "Consultation booking",
        "summary": "Qualify a lead and book a consultation after staff confirmation.",
        "trigger": "new lead message",
        "trigger_detail": "website chat or WhatsApp",
        "steps": [
            {"name": "Qualify lead", "kind": "ai", "module": "leads", "description": "Score the lead.",
             "requires_approval": False, "on_failure": "Escalate to a ticket"},
            {"name": "Check calendar", "kind": "action", "module": "booking", "description": "Real availability.",
             "requires_approval": False, "on_failure": "Re-offer slots"},
            {"name": "Staff confirmation", "kind": "approval", "module": "approvals", "description": "A person confirms.",
             "requires_approval": True, "on_failure": None},
            {"name": "Confirm appointment", "kind": "action", "module": "booking", "description": "Create the appointment.",
             "requires_approval": False, "on_failure": "Escalate to a ticket"},
        ],
        "approval_gates": ["Staff confirmation"],
        "failure_paths": ["Escalate to a ticket"],
        "required_integrations": ["llm", "calendar"],
        "estimated_cost_per_run_micros": 15000,
    }
    draft.update(overrides)
    return json.dumps(draft)


def _setup(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    return s, org, ws


def _propose(client, token, ws_id, text_value="When a lead asks for a consultation, qualify, check the calendar and get staff approval."):
    llm_gateway.set_stub_response(_draft())
    try:
        r = client.post(
            f"/workspaces/{ws_id}/workflows/from-description",
            json={"description": text_value},
            headers=auth(token),
        )
    finally:
        llm_gateway.set_stub_response(None)
    assert r.status_code == 201, r.text
    return r.json()


def _activate(client, token, workflow_id):
    sent = client.post(f"/workflows/{workflow_id}/request-activation", headers=auth(token))
    assert sent.status_code == 200, sent.text
    approval_id = sent.json()["activation_approval_id"]
    approved = client.post(
        f"/approvals/{approval_id}/decisions",
        json={"decision": "approve", "note": "go live"},
        headers=auth(token),
    )
    assert approved.status_code == 200, approved.text
    return client.get(f"/workflows/{workflow_id}", headers=auth(token)).json()


# ---------------------------------------------------------------------------
# Natural-language builder
# ---------------------------------------------------------------------------


def test_from_description_creates_a_draft_workflow(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    wf = _propose(client, token, ws["id"])
    assert wf["status"] == "draft"
    assert wf["version"] == 1
    assert wf["name"] == "Consultation booking"
    assert wf["definition"]["trigger"] == "new lead message"
    assert len(wf["definition"]["steps"]) == 4
    assert wf["definition"]["approval_gates"] == ["Staff confirmation"]
    # the calendar is not configured in a fresh workspace → reported, not guessed
    assert wf["definition"]["missing_configuration"] == ["calendar: not configured"]
    assert len(wf["versions"]) == 1

    listed = client.get(f"/workspaces/{ws['id']}/workflows", headers=auth(token)).json()
    assert [w["id"] for w in listed] == [wf["id"]]


def test_missing_configuration_clears_when_the_integration_exists(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    # configure the calendar (booking settings) → the same workflow is fully configured
    r = client.put(
        f"/workspaces/{ws['id']}/booking-settings",
        json={"timezone": "Asia/Kolkata", "slot_minutes": 30},
        headers=auth(token),
    )
    assert r.status_code == 200, r.text

    wf = _propose(client, token, ws["id"])
    assert wf["definition"]["missing_configuration"] == []


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


def test_simulator_runs_all_scenarios_and_creates_no_production_run(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    wf = _propose(client, token, ws["id"])

    sims = client.post(f"/workflows/{wf['id']}/simulate", headers=auth(token))
    assert sims.status_code == 200, sims.text
    rows = sims.json()
    by_scenario = {r["scenario"]: r for r in rows}
    assert set(by_scenario) == {"success", "failure", "missing_integration", "approval_path", "high_volume"}

    assert by_scenario["success"]["passed"] is True
    assert by_scenario["approval_path"]["passed"] is True
    assert by_scenario["failure"]["passed"] is True
    # the calendar is missing → the missing-integration test fails as it should
    assert by_scenario["missing_integration"]["passed"] is False
    assert "calendar" in by_scenario["missing_integration"]["summary"]

    # high volume: 100 runs × 15,000 micros = 1,500,000 micros
    assert by_scenario["high_volume"]["estimated_cost_micros"] == 1_500_000

    # simulations are kept separately — no production run was created
    runs = client.get(f"/workflows/{wf['id']}/runs", headers=auth(token)).json()
    assert runs == []

    stored = client.get(f"/workflows/{wf['id']}/simulations", headers=auth(token)).json()
    assert len(stored) == 5


def test_simulator_rejects_an_unknown_scenario(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    wf = _propose(client, token, ws["id"])
    r = client.post(
        f"/workflows/{wf['id']}/simulate", json={"scenarios": ["nonsense"]}, headers=auth(token)
    )
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# Activation
# ---------------------------------------------------------------------------


def test_activation_requires_approval(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    wf = _propose(client, token, ws["id"])

    sent = client.post(f"/workflows/{wf['id']}/request-activation", headers=auth(token))
    assert sent.status_code == 200
    assert sent.json()["status"] == "pending_approval"
    approval_id = sent.json()["activation_approval_id"]
    assert approval_id

    queue = client.get(f"/workspaces/{ws['id']}/approvals", headers=auth(token)).json()
    assert any(a["module"] == "workflow" and a["source_type"] == "workflow" for a in queue)

    # approving the queue item activates the workflow
    client.post(
        f"/approvals/{approval_id}/decisions", json={"decision": "approve"}, headers=auth(token)
    )
    after = client.get(f"/workflows/{wf['id']}", headers=auth(token)).json()
    assert after["status"] == "active"


def test_rejected_activation_returns_the_workflow_to_draft(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    wf = _propose(client, token, ws["id"])

    sent = client.post(f"/workflows/{wf['id']}/request-activation", headers=auth(token)).json()
    client.post(
        f"/approvals/{sent['activation_approval_id']}/decisions",
        json={"decision": "reject", "note": "not yet"},
        headers=auth(token),
    )
    after = client.get(f"/workflows/{wf['id']}", headers=auth(token)).json()
    assert after["status"] == "draft"


# ---------------------------------------------------------------------------
# Runs and replay
# ---------------------------------------------------------------------------


def test_a_draft_workflow_cannot_run_but_an_active_one_can(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    wf = _propose(client, token, ws["id"])

    blocked = client.post(f"/workflows/{wf['id']}/runs", json={"input": {"lead": "Asha"}}, headers=auth(token))
    assert blocked.status_code == 409

    _activate(client, token, wf["id"])
    run = client.post(f"/workflows/{wf['id']}/runs", json={"input": {"lead": "Asha"}}, headers=auth(token))
    assert run.status_code == 201, run.text
    body = run.json()
    # the run stops at the approval gate — nothing external is executed
    assert body["status"] == "awaiting_approval"
    assert body["is_simulation"] is False
    kinds = [(s_["kind"], s_["status"]) for s_ in body["steps"]]
    assert kinds == [("ai", "ok"), ("action", "ok"), ("approval", "pending")]
    assert body["steps"][-1]["name"] == "Staff confirmation"


def test_replay_is_isolated_and_never_repeats_an_action(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    wf = _propose(client, token, ws["id"])
    _activate(client, token, wf["id"])
    run = client.post(f"/workflows/{wf['id']}/runs", json={"input": {"lead": "Asha"}}, headers=auth(token)).json()

    replay = client.post(f"/workflow-runs/{run['id']}/replay", headers=auth(token))
    assert replay.status_code == 200, replay.text
    body = replay.json()
    assert body["is_simulation"] is True
    assert body["replay_of"] == run["id"]
    assert body["status"] == "succeeded"
    assert len(body["steps"]) == len(run["steps"])
    assert all(step["detail"].get("replayed") is True for step in body["steps"])
    assert "no external action was repeated" in body["result"]["note"]

    # the original run is untouched
    original = client.get(f"/workflow-runs/{run['id']}", headers=auth(token)).json()
    assert original["status"] == "awaiting_approval"
    assert all(not s_.get("detail", {}).get("replayed") for s_ in original["steps"])

    # a replay cannot itself be replayed
    again = client.post(f"/workflow-runs/{body['id']}/replay", headers=auth(token))
    assert again.status_code == 409


def test_pause_and_resume(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    wf = _propose(client, token, ws["id"])
    _activate(client, token, wf["id"])

    paused = client.post(f"/workflows/{wf['id']}/pause", headers=auth(token))
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"
    # a paused workflow cannot run
    assert client.post(f"/workflows/{wf['id']}/runs", json={"input": {}}, headers=auth(token)).status_code == 409

    resumed = client.post(f"/workflows/{wf['id']}/resume", headers=auth(token))
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "active"


# ---------------------------------------------------------------------------
# Templates and isolation
# ---------------------------------------------------------------------------


def test_builtin_templates_are_listed_and_cloneable(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    templates = client.get(f"/organizations/{org['id']}/workflow-templates", headers=auth(token)).json()
    keys = {t["key"] for t in templates}
    assert {"invoice_intake", "lead_to_appointment", "review_response"} <= keys
    assert all(t["is_builtin"] for t in templates)

    template = next(t for t in templates if t["key"] == "invoice_intake")
    cloned = client.post(
        f"/workflow-templates/{template['id']}/clone",
        json={"workspace_id": ws["id"]},
        headers=auth(token),
    )
    assert cloned.status_code == 201, cloned.text
    body = cloned.json()
    assert body["status"] == "draft"
    assert body["name"] == "Invoice intake & approval"
    assert len(body["definition"]["steps"]) == 4
    # the fresh workspace has no knowledge/calendar; invoice template needs only llm
    assert body["definition"]["missing_configuration"] == []


def test_workflows_are_tenant_isolated(client):
    a, org_a, ws_a = _setup(client)
    wf = _propose(client, a["access_token"], ws_a["id"])
    b = signup(client)

    assert client.get(f"/workflows/{wf['id']}", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a['id']}/workflows", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/organizations/{org_a['id']}/workflow-templates", headers=auth(b["access_token"])).status_code == 404
    assert client.post(f"/workflows/{wf['id']}/simulate", headers=auth(b["access_token"])).status_code == 404

    with tenant_session(b["user"]["id"]) as session:
        for table in ("workflows", "workflow_versions", "workflow_runs", "workflow_steps", "workflow_simulations"):
            assert session.execute(text(f"select count(*) from {table}")).scalar() == 0, table


def test_gateway_extracts_json_from_a_fenced_reply():
    from app.services.llm_gateway import _extract_json

    assert _extract_json('{"ok": true}') == '{"ok": true}'
    assert _extract_json('```json\n{"ok": true}\n```') == '{"ok": true}'
    assert _extract_json('Here you go:\n{"ok": true}') == '{"ok": true}'
