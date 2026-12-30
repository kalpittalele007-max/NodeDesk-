from __future__ import annotations

from helpers import auth, create_org, create_workspace, signup


def _setup(client, workspaces: int = 2):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = [create_workspace(client, s["access_token"], org["id"], name=f"Client {i}") for i in range(workspaces)]
    return s, org, ws


def _raise(client, token, ws_id, *, category="integration_failure", severity="high", title="Integration down"):
    r = client.post(
        f"/workspaces/{ws_id}/exceptions",
        json={"category": category, "title": title, "explanation": "Something failed.", "severity": severity},
        headers=auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_portfolio_lists_workspaces_with_health(client):
    s, org, ws = _setup(client, workspaces=3)
    token = s["access_token"]

    cards = client.get(f"/organizations/{org['id']}/portfolio", headers=auth(token)).json()
    assert len(cards) == 3
    for card in cards:
        assert card["health"]["status"] == "healthy"
        assert card["health"]["score"] == 100
        assert card["health"]["reasons"]

    summary = client.get(f"/organizations/{org['id']}/portfolio/summary", headers=auth(token)).json()
    assert summary["clients"] == 3
    assert summary["health"]["healthy"] == 3
    assert summary["active_clients"] == 3


def test_high_exception_moves_a_client_to_needs_attention_with_a_reason(client):
    s, org, ws = _setup(client, workspaces=2)
    token = s["access_token"]
    _raise(client, token, ws[0]["id"], severity="high", title="WhatsApp token expired")

    cards = client.get(f"/organizations/{org['id']}/portfolio", headers=auth(token)).json()
    by_id = {c["workspace_id"]: c for c in cards}

    flagged = by_id[ws[0]["id"]]
    assert flagged["health"]["status"] == "needs_attention"
    assert flagged["health"]["score"] == 75
    assert any("high-severity" in r for r in flagged["health"]["reasons"])
    assert flagged["open_exceptions"] == 1

    assert by_id[ws[1]["id"]]["health"]["status"] == "healthy"

    summary = client.get(f"/organizations/{org['id']}/portfolio/summary", headers=auth(token)).json()
    assert summary["health"]["needs_attention"] == 1
    assert summary["health"]["healthy"] == 1
    assert summary["open_exceptions"] == 1


def test_paused_workspace_is_reported_as_paused(client):
    s, org, ws = _setup(client, workspaces=1)
    token = s["access_token"]
    client.patch(f"/workspaces/{ws[0]['id']}", json={"status": "paused"}, headers=auth(token))

    cards = client.get(f"/organizations/{org['id']}/portfolio", headers=auth(token)).json()
    assert cards[0]["health"]["status"] == "paused"
    assert "paused" in cards[0]["health"]["reasons"][0].lower()


def test_cross_client_exception_summary_and_graph(client):
    s, org, ws = _setup(client, workspaces=3)
    token = s["access_token"]

    _raise(client, token, ws[0]["id"], category="integration_failure", title="Issue A")
    _raise(client, token, ws[1]["id"], category="integration_failure", title="Issue B")
    _raise(client, token, ws[2]["id"], category="invoice_anomaly", severity="medium", title="Issue C")

    summary = client.get(f"/organizations/{org['id']}/exceptions/summary", headers=auth(token)).json()
    by_cat = {row["category"]: row for row in summary}
    assert by_cat["integration_failure"]["clients"] == 2
    assert by_cat["integration_failure"]["exceptions"] == 2
    assert by_cat["integration_failure"]["has_high_severity"] is True
    assert len(by_cat["integration_failure"]["client_names"]) == 2
    assert by_cat["invoice_anomaly"]["clients"] == 1

    graph = client.get(f"/organizations/{org['id']}/intelligence-graph", headers=auth(token)).json()
    assert len(graph["nodes"]) == 3
    assert len(graph["edges"]) == 1
    edge = graph["edges"][0]
    assert edge["label"] == "integration_failure"
    assert {edge["source"], edge["target"]} == {ws[0]["id"], ws[1]["id"]}


def test_contract_and_profitability_never_invent_a_margin(client):
    s, org, ws = _setup(client, workspaces=1)
    token = s["access_token"]
    ws_id = ws[0]["id"]

    # no contract → margin unknown, with a reason
    profit = client.get(f"/workspaces/{ws_id}/profitability", headers=auth(token)).json()
    assert profit["monthly_fee"] is None
    assert profit["margin"] is None
    assert "unknown" in profit["margin_note"].lower()

    # a fee in INR without a usd_rate → margin still unknown
    client.put(
        f"/workspaces/{ws_id}/contract",
        json={"monthly_fee": 15000, "currency": "INR"},
        headers=auth(token),
    )
    profit = client.get(f"/workspaces/{ws_id}/profitability", headers=auth(token)).json()
    assert profit["monthly_fee"] == 15000
    assert profit["margin"] is None
    assert "usd_rate" in profit["margin_note"]

    # fee + rate → margin computed
    saved = client.put(
        f"/workspaces/{ws_id}/contract",
        json={"monthly_fee": 15000, "currency": "INR", "usd_rate": 85},
        headers=auth(token),
    ).json()
    assert saved["monthly_fee"] == 15000
    profit = client.get(f"/workspaces/{ws_id}/profitability", headers=auth(token)).json()
    assert profit["ai_cost_local"] == 0.0
    assert profit["margin"] == 15000.0


def test_roi_separates_measured_from_estimated(client):
    s, org, ws = _setup(client, workspaces=1)
    token = s["access_token"]
    ws_id = ws[0]["id"]

    # one support conversation (no knowledge → escalates, opens a ticket)
    conv = client.post(
        f"/workspaces/{ws_id}/support/conversations",
        json={"channel": "widget", "message": "hello"},
        headers=auth(token),
    )
    assert conv.status_code == 201

    client.put(
        f"/workspaces/{ws_id}/contract",
        json={"roi_assumptions": {"conversation_minutes": 10, "hourly_rate": 300}},
        headers=auth(token),
    )

    roi = client.get(f"/workspaces/{ws_id}/roi", headers=auth(token)).json()
    assert roi["measured"]["conversations_handled"] == 1
    assert roi["measured"]["ai_cost_usd"] == 0.0
    assert roi["measured"]["automation_failure_rate"] == 0.0

    assert roi["estimated"]["assumptions"]["conversation_minutes"] == 10
    assert roi["estimated"]["estimated_minutes_saved"] == 10
    assert roi["estimated"]["estimated_cost_saved"] == 50.0
    assert "not measured" in roi["estimated"]["note"]


def test_health_snapshots_can_be_captured(client):
    s, org, ws = _setup(client, workspaces=2)
    token = s["access_token"]
    _raise(client, token, ws[0]["id"], severity="high", title="Issue X")

    captured = client.post(f"/organizations/{org['id']}/health-snapshots", headers=auth(token))
    assert captured.status_code == 200
    assert captured.json()["captured"] == 2

    snapshots = client.get(f"/organizations/{org['id']}/health-snapshots", headers=auth(token)).json()
    assert len(snapshots) == 2
    by_ws = {sn["workspace_id"]: sn for sn in snapshots}
    assert by_ws[ws[0]["id"]]["status"] == "needs_attention"
    assert by_ws[ws[1]["id"]]["status"] == "healthy"


def test_agency_intelligence_is_tenant_isolated(client):
    a, org_a, ws_a = _setup(client, workspaces=2)
    b = signup(client)

    assert client.get(f"/organizations/{org_a['id']}/portfolio", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/organizations/{org_a['id']}/portfolio/summary", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/organizations/{org_a['id']}/intelligence-graph", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a[0]['id']}/roi", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a[0]['id']}/profitability", headers=auth(b["access_token"])).status_code == 404

    # a second agency only sees its own clients
    org_b = create_org(client, b["access_token"], name="Other Agency")
    create_workspace(client, b["access_token"], org_b["id"], name="Their client")
    cards_b = client.get(f"/organizations/{org_b['id']}/portfolio", headers=auth(b["access_token"])).json()
    assert [c["name"] for c in cards_b] == ["Their client"]
