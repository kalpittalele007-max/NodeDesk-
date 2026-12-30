from __future__ import annotations

import hashlib
import hmac
import json

from app.services import commercial as commercial_service
from helpers import auth, create_org, create_workspace, signup, tenant_session

BILLING_SECRET = "test-billing-secret"


def _setup(client, workspaces: int = 1):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = [create_workspace(client, s["access_token"], org["id"], name=f"Client {i}") for i in range(workspaces)]
    return s, org, ws


def _assign(client, token, org_id, ws_id, plan_key="starter", overrides=None):
    body = {"workspace_id": ws_id, "plan_key": plan_key}
    if overrides is not None:
        body["limit_overrides"] = overrides
    r = client.put(f"/organizations/{org_id}/entitlements", json=body, headers=auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _sign(body: bytes) -> str:
    return hmac.new(BILLING_SECRET.encode(), body, hashlib.sha256).hexdigest()


def _post_billing(client, org_id, payload: dict, signature: str | None = None):
    body = json.dumps(payload).encode()
    headers = {"content-type": "application/json",
               "x-billing-signature": signature if signature is not None else _sign(body)}
    return client.post(f"/organizations/{org_id}/billing-events", content=body, headers=headers)


# ---------------------------------------------------------------------------
# Plans and entitlements
# ---------------------------------------------------------------------------


def test_plans_are_listed(client):
    s, org, ws = _setup(client)
    plans = client.get("/platform/plans", headers=auth(s["access_token"])).json()
    keys = {p["key"] for p in plans}
    assert {"starter", "growth", "scale"} <= keys
    starter = next(p for p in plans if p["key"] == "starter")
    assert starter["limits"]["max_workspaces"] == 3
    assert starter["monthly_price"] == 4999


def test_assign_plan_and_read_entitlements(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    assigned = _assign(client, token, org["id"], ws[0]["id"], "growth")
    assert assigned["plan_key"] == "growth"
    assert assigned["status"] == "active"
    assert assigned["limits"]["max_workspaces"] == 10
    assert assigned["usage"]["conversations"] == 0

    rows = client.get(f"/organizations/{org['id']}/entitlements", headers=auth(token)).json()
    assert rows[0]["plan_key"] == "growth"

    missing = client.put(
        f"/organizations/{org['id']}/entitlements",
        json={"workspace_id": ws[0]["id"], "plan_key": "does-not-exist"},
        headers=auth(token),
    )
    assert missing.status_code == 404


def test_workspace_limit_is_enforced(client):
    s, org, ws = _setup(client, workspaces=1)
    token = s["access_token"]
    _assign(client, token, org["id"], ws[0]["id"], "starter")  # max_workspaces: 3

    for i in range(2):
        r = client.post(
            f"/organizations/{org['id']}/workspaces",
            json={"name": f"Extra {i}", "slug": f"extra-{i}-{org['id'][:6]}"},
            headers=auth(token),
        )
        assert r.status_code == 201, r.text

    over = client.post(
        f"/organizations/{org['id']}/workspaces",
        json={"name": "One too many", "slug": f"over-{org['id'][:6]}"},
        headers=auth(token),
    )
    assert over.status_code == 402
    assert "workspace limit" in over.json()["detail"].lower()


def test_conversation_limit_is_enforced(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    _assign(client, token, org["id"], ws[0]["id"], "starter", overrides={"included_conversations": 1})

    first = client.post(
        f"/workspaces/{ws[0]['id']}/support/conversations",
        json={"channel": "widget", "message": "hello"},
        headers=auth(token),
    )
    assert first.status_code == 201, first.text

    second = client.post(
        f"/workspaces/{ws[0]['id']}/support/conversations",
        json={"channel": "widget", "message": "hello again"},
        headers=auth(token),
    )
    assert second.status_code == 402
    assert "conversation limit" in second.json()["detail"].lower()


def test_ai_budget_is_enforced_at_the_gateway(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    # no plan assigned → no limit → the builder works
    from app.services import llm_gateway

    llm_gateway.set_stub_response(json.dumps({
        "name": "Tiny", "summary": "x", "trigger": "new lead message", "trigger_detail": None,
        "steps": [], "approval_gates": [], "failure_paths": [], "required_integrations": [],
        "estimated_cost_per_run_micros": 0,
    }))
    try:
        ok = client.post(
            f"/workspaces/{ws[0]['id']}/workflows/from-description",
            json={"description": "When a lead writes in, say hello and log it for review."},
            headers=auth(token),
        )
    finally:
        llm_gateway.set_stub_response(None)
    assert ok.status_code == 201, ok.text

    # a zero AI budget → the next AI call is refused
    _assign(client, token, org["id"], ws[0]["id"], "starter", overrides={"ai_cost_usd_per_month": 0})

    llm_gateway.set_stub_response(json.dumps({
        "name": "Tiny", "summary": "x", "trigger": "new lead message", "trigger_detail": None,
        "steps": [], "approval_gates": [], "failure_paths": [], "required_integrations": [],
        "estimated_cost_per_run_micros": 0,
    }))
    try:
        blocked = client.post(
            f"/workspaces/{ws[0]['id']}/workflows/from-description",
            json={"description": "When a lead writes in, say hello and log it for review."},
            headers=auth(token),
        )
    finally:
        llm_gateway.set_stub_response(None)
    assert blocked.status_code == 422
    assert "budget" in blocked.json()["detail"].lower()


# ---------------------------------------------------------------------------
# Billing webhook
# ---------------------------------------------------------------------------


def test_billing_webhook_verifies_signature_and_changes_status(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    _assign(client, token, org["id"], ws[0]["id"], "growth")

    event = {"organization_id": org["id"], "provider": "razorpay", "external_id": "evt_1",
             "type": "payment_failed", "amount": 14999, "currency": "INR"}

    bad = _post_billing(client, org["id"], event, signature="deadbeef")
    assert bad.status_code == 401

    ok = _post_billing(client, org["id"], event)
    assert ok.status_code == 201, ok.text
    assert ok.json()["event_id"] is not None
    assert ok.json()["duplicate"] is False

    # duplicate delivery is ignored
    again = _post_billing(client, org["id"], event)
    assert again.json()["duplicate"] is True
    assert again.json()["event_id"] is None

    # a failed payment moves the entitlement to past_due
    rows = client.get(f"/organizations/{org['id']}/entitlements", headers=auth(token)).json()
    assert rows[0]["status"] == "past_due"

    paid = dict(event, external_id="evt_2", type="payment_succeeded")
    assert _post_billing(client, org["id"], paid).status_code == 201
    rows = client.get(f"/organizations/{org['id']}/entitlements", headers=auth(token)).json()
    assert rows[0]["status"] == "active"

    events = client.get(f"/organizations/{org['id']}/billing-events", headers=auth(token)).json()
    assert {e["external_id"] for e in events} == {"evt_1", "evt_2"}


# ---------------------------------------------------------------------------
# White-label branding
# ---------------------------------------------------------------------------


def test_branding_upsert(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    defaults = client.get(f"/organizations/{org['id']}/branding", headers=auth(token)).json()
    assert defaults["primary_color"] == "#0E0E10"
    assert defaults["portal_enabled"] is False

    updated = client.put(
        f"/organizations/{org['id']}/branding",
        json={"display_name": "Brightline Digital", "accent_color": "#0FA36B",
              "custom_domain": "portal.brightline.in", "portal_enabled": True},
        headers=auth(token),
    )
    assert updated.status_code == 200
    assert updated.json()["display_name"] == "Brightline Digital"
    assert updated.json()["accent_color"] == "#0FA36B"
    assert updated.json()["portal_enabled"] is True


# ---------------------------------------------------------------------------
# Client portal
# ---------------------------------------------------------------------------


def test_client_portal_invite_and_summary(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    # the client must already have a NodeDesk account
    unknown = client.post(
        f"/workspaces/{ws[0]['id']}/portal/invite",
        json={"email": "nobody@example.com"},
        headers=auth(token),
    )
    assert unknown.status_code == 404

    client_user = signup(client)
    invited = client.post(
        f"/workspaces/{ws[0]['id']}/portal/invite",
        json={"email": client_user["email"]},
        headers=auth(token),
    )
    assert invited.status_code == 200, invited.text
    assert invited.json()["role"] == "viewer"

    portal = client.get(f"/workspaces/{ws[0]['id']}/portal", headers=auth(client_user["access_token"]))
    assert portal.status_code == 200, portal.text
    body = portal.json()
    assert "counts" in body
    assert body["counts"]["approvals_pending"] == 0
    # the client sees their own activity, not the agency's cost or margin
    assert "ai_cost_usd" not in json.dumps(body)

    # someone outside the workspace cannot open the portal
    outsider = signup(client)
    assert client.get(
        f"/workspaces/{ws[0]['id']}/portal", headers=auth(outsider["access_token"])
    ).status_code == 404


# ---------------------------------------------------------------------------
# Onboarding, health, backups, isolation
# ---------------------------------------------------------------------------


def test_onboarding_checklist_reflects_state(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    before = client.get(f"/workspaces/{ws[0]['id']}/onboarding", headers=auth(token)).json()
    assert before["total"] == 8
    assert any(step["key"] == "knowledge" and step["done"] is False for step in before["steps"])

    client.post(
        f"/workspaces/{ws[0]['id']}/knowledge/documents",
        json={"title": "Refund policy", "text": "Refunds within 30 days."},
        headers=auth(token),
    )
    after = client.get(f"/workspaces/{ws[0]['id']}/onboarding", headers=auth(token)).json()
    assert any(step["key"] == "knowledge" and step["done"] is True for step in after["steps"])
    assert after["completed"] > before["completed"]
    assert 0 <= after["percent"] <= 100


def test_deep_health_reports_components(client):
    r = client.get("/health/deep")
    assert r.status_code == 200
    body = r.json()
    assert body["checks"]["database"]["ok"] is True
    assert body["checks"]["pgvector"]["ok"] is True
    assert body["checks"]["migrations"]["value"] >= 10
    assert body["status"] == "ok"


def test_backup_manifest_is_listed(client):
    s, org, ws = _setup(client)
    with tenant_session(s["user"]["id"]) as session:
        commercial_service.record_backup(
            session, status="succeeded", size_bytes=1024, checksum="abc123", location="/tmp/nodedesk-backups/x.sql.gz"
        )
    rows = client.get("/platform/backups", headers=auth(s["access_token"])).json()
    assert any(r["checksum_sha256"] == "abc123" for r in rows)


def test_commercial_data_is_tenant_isolated(client):
    a, org_a, ws_a = _setup(client)
    b = signup(client)

    assert client.get(f"/organizations/{org_a['id']}/branding", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/organizations/{org_a['id']}/entitlements", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a[0]['id']}/portal", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a[0]['id']}/onboarding", headers=auth(b["access_token"])).status_code == 404
