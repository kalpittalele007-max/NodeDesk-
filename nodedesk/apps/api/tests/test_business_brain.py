from __future__ import annotations

from helpers import auth, create_org, create_workspace, signup


def _setup(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    return s, org, ws


def test_propose_and_verify_fact(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    r = client.post(
        f"/workspaces/{ws['id']}/facts",
        json={"key": "appointment_fee", "value": {"amount": 500, "currency": "INR"},
              "category": "pricing", "source_type": "website"},
        headers=auth(token),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["conflict"] is False
    assert body["fact"]["status"] == "proposed"

    fact_id = body["fact"]["id"]
    verified = client.post(f"/facts/{fact_id}/verify", headers=auth(token))
    assert verified.status_code == 200
    assert verified.json()["status"] == "verified"

    versions = client.get(f"/facts/{fact_id}/versions", headers=auth(token)).json()
    assert [v["status"] for v in versions][:2] == ["verified", "proposed"]


def test_conflicting_proposal_does_not_overwrite_a_verified_fact(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    created = client.post(
        f"/workspaces/{ws['id']}/facts",
        json={"key": "appointment_fee", "value": 500},
        headers=auth(token),
    ).json()["fact"]
    client.post(f"/facts/{created['id']}/verify", headers=auth(token))

    conflict = client.post(
        f"/workspaces/{ws['id']}/facts",
        json={"key": "appointment_fee", "value": 800, "source_type": "whatsapp"},
        headers=auth(token),
    ).json()
    assert conflict["conflict"] is True
    assert conflict["fact"]["value"] == 500  # verified value kept

    exceptions = client.get(f"/workspaces/{ws['id']}/exceptions", headers=auth(token)).json()
    assert any(e["category"] == "business_fact_conflict" for e in exceptions)


def test_facts_are_tenant_isolated(client):
    a, org_a, ws_a = _setup(client)
    b = signup(client)

    client.post(
        f"/workspaces/{ws_a['id']}/facts",
        json={"key": "appointment_fee", "value": 500},
        headers=auth(a["access_token"]),
    )

    assert client.get(f"/workspaces/{ws_a['id']}/facts", headers=auth(b["access_token"])).status_code == 404
