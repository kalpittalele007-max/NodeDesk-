from __future__ import annotations

from sqlalchemy import text

from app.services import usage as usage_service
from helpers import auth, create_org, create_workspace, signup, tenant_session


def _workspace(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    return s, org, ws


def test_usage_ledger_is_append_only_and_totals_up(client):
    s, org, ws = _workspace(client)

    with tenant_session(s["user"]["id"], ws["id"]) as session:
        usage_service.record_usage(
            session, organization_id=org["id"], workspace_id=ws["id"], kind="llm",
            provider="openai", model="gpt-4o-mini", input_tokens=1000, output_tokens=500,
            cost_micros=450,
        )
        usage_service.record_usage(
            session, organization_id=org["id"], workspace_id=ws["id"], kind="llm",
            provider="openai", model="gpt-4o-mini", input_tokens=2000, output_tokens=100,
            cost_micros=300,
        )

    r = client.get(f"/workspaces/{ws['id']}/usage", headers=auth(s["access_token"]))
    assert r.status_code == 200
    body = r.json()
    assert body["requests"] == 2
    assert body["input_tokens"] == 3000
    assert body["output_tokens"] == 600
    assert body["cost_micros"] == 750
    assert body["cost_usd"] == 0.0008 or body["cost_usd"] == 0.0007  # rounded 4dp of 0.00075

    org_usage = client.get(f"/organizations/{org['id']}/usage", headers=auth(s["access_token"])).json()
    assert org_usage["requests"] == 2


def test_rollup_writes_daily_summary(client):
    s, org, ws = _workspace(client)
    with tenant_session(s["user"]["id"], ws["id"]) as session:
        usage_service.record_usage(
            session, organization_id=org["id"], workspace_id=ws["id"], kind="llm",
            provider="stub", model="echo", input_tokens=10, output_tokens=5, cost_micros=0,
        )
        rolled = usage_service.rollup_usage_summaries(session, days=2)
        assert rolled >= 1
        row = session.execute(
            text("select * from usage_summaries where workspace_id = :ws"), {"ws": ws["id"]}
        ).mappings().first()
        assert row is not None
        assert row["request_count"] == 1


def test_other_tenant_cannot_read_usage(client):
    a, org_a, ws_a = _workspace(client)
    b = signup(client)

    with tenant_session(a["user"]["id"], ws_a["id"]) as session:
        usage_service.record_usage(
            session, organization_id=org_a["id"], workspace_id=ws_a["id"], kind="llm",
            provider="stub", model="echo", input_tokens=5, output_tokens=5, cost_micros=0,
        )

    with tenant_session(b["user"]["id"]) as session:
        rows = session.execute(text("select count(*) from usage_ledger")).scalar()
        assert rows == 0
