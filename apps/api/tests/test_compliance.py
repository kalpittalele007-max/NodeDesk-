from __future__ import annotations

from sqlalchemy import text

from app.services import compliance as compliance_service
from helpers import auth, create_org, create_workspace, signup, tenant_session


def _setup(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    return s, org, ws


def test_roles_are_listed(client):
    s, org, ws = _setup(client)
    roles = client.get("/platform/roles", headers=auth(s["access_token"])).json()
    keys = {r["key"] for r in roles}
    assert {"owner", "admin", "member", "manager", "operator", "viewer"} <= keys
    assert any(r["scope"] == "workspace" for r in roles)


def test_contacts_and_customers(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    contact = client.post(
        f"/workspaces/{ws['id']}/contacts",
        json={"name": "Asha Rao", "email": "asha@example.com", "phone": "9876543210", "tags": ["lead"]},
        headers=auth(token),
    )
    assert contact.status_code == 201, contact.text
    assert contact.json()["name"] == "Asha Rao"
    assert client.get(f"/workspaces/{ws['id']}/contacts", headers=auth(token)).json()[0]["email"] == "asha@example.com"

    customer = client.post(
        f"/workspaces/{ws['id']}/customers",
        json={"name": "Kohli Interiors", "company": "Kohli Interiors Pvt Ltd"},
        headers=auth(token),
    )
    assert customer.status_code == 201
    assert client.get(f"/workspaces/{ws['id']}/customers", headers=auth(token)).json()[0]["name"] == "Kohli Interiors"


def test_scheduled_jobs(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    job = client.post(
        f"/workspaces/{ws['id']}/scheduled-jobs",
        json={"name": "Nightly invoice sweep", "schedule": "daily 02:00", "interval_minutes": 60},
        headers=auth(token),
    )
    assert job.status_code == 201, job.text
    body = job.json()
    assert body["enabled"] is True
    assert body["next_run_at"] is not None

    toggled = client.patch(f"/scheduled-jobs/{body['id']}", json={"enabled": False}, headers=auth(token))
    assert toggled.status_code == 200
    assert toggled.json()["enabled"] is False


def test_performance_metrics_upsert(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    first = client.post(
        f"/workspaces/{ws['id']}/performance-metrics",
        json={"metric_key": "invoices_processed", "value": 12, "metric_date": "2026-12-01"},
        headers=auth(token),
    )
    assert first.status_code == 201
    assert first.json()["value"] == 12.0

    second = client.post(
        f"/workspaces/{ws['id']}/performance-metrics",
        json={"metric_key": "invoices_processed", "value": 15, "metric_date": "2026-12-01"},
        headers=auth(token),
    )
    assert second.json()["value"] == 15.0

    rows = client.get(f"/workspaces/{ws['id']}/performance-metrics", headers=auth(token)).json()
    assert len(rows) == 1
    assert rows[0]["value"] == 15.0


def test_integrations_and_credentials_are_encrypted(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    upsert = client.put(
        f"/workspaces/{ws['id']}/integrations",
        json={"provider": "openai", "status": "configured", "display_name": "OpenAI", "config": {"model": "gpt-4o-mini"}},
        headers=auth(token),
    )
    assert upsert.status_code == 200, upsert.text
    assert upsert.json()["status"] == "configured"

    bad = client.put(
        f"/workspaces/{ws['id']}/integrations", json={"provider": "nope"}, headers=auth(token)
    )
    assert bad.status_code == 422

    stored = client.post(
        f"/workspaces/{ws['id']}/credentials",
        json={"name": "OpenAI key", "secret": "sk-test-12345"},
        headers=auth(token),
    )
    assert stored.status_code == 201, stored.text
    cred = stored.json()
    assert "secret" not in cred
    assert "ciphertext" not in cred

    # the ciphertext is stored, not the plaintext
    with tenant_session(s["user"]["id"], ws["id"]) as session:
        cipher = session.execute(
            text("select ciphertext from public.encrypted_credentials where id = :id"), {"id": cred["id"]}
        ).scalar()
        assert cipher and "sk-test-12345" not in cipher
        assert compliance_service.decrypt_credential(session, cred["id"]) == "sk-test-12345"

    listed = client.get(f"/workspaces/{ws['id']}/credentials", headers=auth(token)).json()
    assert listed[0]["name"] == "OpenAI key"
    assert "ciphertext" not in listed[0]


def test_retention_policies(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    saved = client.put(
        f"/workspaces/{ws['id']}/retention",
        json={"entity": "call_transcripts", "retention_days": 90, "action": "delete"},
        headers=auth(token),
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["retention_days"] == 90

    bad = client.put(
        f"/workspaces/{ws['id']}/retention", json={"entity": "nope", "retention_days": 30}, headers=auth(token)
    )
    assert bad.status_code == 422

    rows = client.get(f"/workspaces/{ws['id']}/retention", headers=auth(token)).json()
    assert rows[0]["entity"] == "call_transcripts"


def test_unified_inbox_joins_support_and_leads(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    client.post(
        f"/workspaces/{ws['id']}/support/conversations",
        json={"channel": "widget", "message": "hello support"},
        headers=auth(token),
    )
    client.post(
        f"/workspaces/{ws['id']}/leads/message",
        json={"message": "I want to book", "phone": "9999999999"},
        headers=auth(token),
    )

    inbox = client.get(f"/workspaces/{ws['id']}/inbox", headers=auth(token)).json()
    kinds = {item["kind"] for item in inbox}
    assert kinds == {"support", "lead"}
    assert all(item["last_message"] for item in inbox)


def test_compliance_tables_are_tenant_isolated(client):
    a, org_a, ws_a = _setup(client)
    b = signup(client)

    for path in ("contacts", "customers", "scheduled-jobs", "performance-metrics",
                 "integrations", "credentials", "retention", "inbox"):
        assert client.get(f"/workspaces/{ws_a['id']}/{path}", headers=auth(b["access_token"])).status_code == 404, path

    with tenant_session(b["user"]["id"]) as session:
        for table in ("contacts", "customers", "scheduled_jobs", "performance_metrics",
                      "integration_connections", "encrypted_credentials", "data_retention_policies"):
            assert session.execute(text(f"select count(*) from {table}")).scalar() == 0, table


def test_conversation_views_exist_and_respect_rls(client):
    a, org_a, ws_a = _setup(client)
    client.post(
        f"/workspaces/{ws_a['id']}/support/conversations",
        json={"channel": "widget", "message": "hello view"},
        headers=auth(a["access_token"]),
    )
    with tenant_session(a["user"]["id"], ws_a["id"]) as session:
        assert session.execute(text("select count(*) from public.conversations")).scalar() >= 1
        assert session.execute(text("select count(*) from public.messages")).scalar() >= 1

    b = signup(client)
    with tenant_session(b["user"]["id"]) as session:
        assert session.execute(text("select count(*) from public.conversations")).scalar() == 0
        assert session.execute(text("select count(*) from public.messages")).scalar() == 0
