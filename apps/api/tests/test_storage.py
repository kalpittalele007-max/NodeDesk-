from __future__ import annotations

from sqlalchemy import text

from app.services import storage
from helpers import auth, create_org, create_workspace, signup, tenant_session


def _setup(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    return s, org, ws


def test_store_and_download_through_signed_token(client):
    s, org, ws = _setup(client)
    data = b"hello nodedesk"

    with tenant_session(s["user"]["id"], ws["id"]) as session:
        obj = storage.store_object(
            session, organization_id=org["id"], workspace_id=ws["id"],
            filename="invoice.pdf", data=data, content_type="application/pdf",
            uploaded_by=s["user"]["id"],
        )
        assert obj["size_bytes"] == len(data)
        token = storage.sign_object_token(obj["storage_key"], "application/pdf", expires_in=60)

    r = client.get(f"/files/{token}")
    assert r.status_code == 200
    assert r.content == data
    assert r.headers["content-type"].startswith("application/pdf")


def test_tampered_or_expired_token_is_rejected(client):
    s, org, ws = _setup(client)
    with tenant_session(s["user"]["id"], ws["id"]) as session:
        obj = storage.store_object(
            session, organization_id=org["id"], workspace_id=ws["id"],
            filename="a.txt", data=b"abc", content_type="text/plain",
        )
    token = storage.sign_object_token(obj["storage_key"], "text/plain", expires_in=60)
    assert client.get(f"/files/{token[:-4]}AAAA").status_code == 401

    expired = storage.sign_object_token(obj["storage_key"], "text/plain", expires_in=-10)
    assert client.get(f"/files/{expired}").status_code == 401


def test_stored_object_metadata_is_tenant_isolated(client):
    a, org_a, ws_a = _setup(client)
    b = signup(client)
    with tenant_session(a["user"]["id"], ws_a["id"]) as session:
        storage.store_object(
            session, organization_id=org_a["id"], workspace_id=ws_a["id"],
            filename="a.txt", data=b"abc", content_type="text/plain",
        )
    with tenant_session(b["user"]["id"]) as session:
        assert session.execute(text("select count(*) from stored_objects")).scalar() == 0
