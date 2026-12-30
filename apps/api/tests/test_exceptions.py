from __future__ import annotations

from helpers import auth, create_org, create_workspace, signup


def _setup(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    return s, org, ws


def test_duplicate_exception_bumps_occurrence_count(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    payload = {
        "category": "integration_failure",
        "title": "WhatsApp connection failing",
        "explanation": "Three sends failed in the last hour because the token expired.",
        "severity": "high",
        "suggested_resolution": "Reconnect the WhatsApp integration in Settings.",
    }

    first = client.post(f"/workspaces/{ws['id']}/exceptions", json=payload, headers=auth(token))
    assert first.status_code == 201, first.text
    assert first.json()["occurrence_count"] == 1

    second = client.post(f"/workspaces/{ws['id']}/exceptions", json=payload, headers=auth(token))
    assert second.status_code == 201
    assert second.json()["occurrence_count"] == 2
    assert second.json()["id"] == first.json()["id"]

    listed = client.get(f"/workspaces/{ws['id']}/exceptions", headers=auth(token)).json()
    assert len(listed) == 1


def test_exception_status_can_be_changed(client):
    s, org, ws = _setup(client)
    token = s["access_token"]
    created = client.post(
        f"/workspaces/{ws['id']}/exceptions",
        json={"category": "invoice_anomaly", "title": "Unusual invoice total",
              "explanation": "Invoice total is 10x the usual amount."},
        headers=auth(token),
    ).json()

    resolved = client.post(
        f"/exceptions/{created['id']}/status", json={"status": "resolved"}, headers=auth(token)
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"


def test_exceptions_are_tenant_isolated(client):
    a, org_a, ws_a = _setup(client)
    b = signup(client)
    client.post(
        f"/workspaces/{ws_a['id']}/exceptions",
        json={"category": "x", "title": "A problem", "explanation": "details"},
        headers=auth(a["access_token"]),
    )
    assert client.get(f"/workspaces/{ws_a['id']}/exceptions", headers=auth(b["access_token"])).status_code == 404
