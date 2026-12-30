from __future__ import annotations

import uuid
from contextlib import contextmanager

from fastapi.testclient import TestClient

from app.db import SessionLocal, set_tenant_context


@contextmanager
def tenant_session(user_id: str, workspace_id: str | None = None):
    """A Session with the same transaction-scoped tenant context the API sets."""
    session = SessionLocal()
    try:
        set_tenant_context(
            session,
            user_id=str(user_id),
            workspace_id=str(workspace_id) if workspace_id else None,
        )
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def unique(prefix: str = "t") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def signup(client: TestClient, email: str | None = None, password: str = "Password123!") -> dict:
    email = email or f"{unique('user')}@example.com"
    r = client.post("/auth/signup", json={"email": email, "password": password, "full_name": "Test User"})
    assert r.status_code == 201, r.text
    body = r.json()
    body["email"] = email
    body["password"] = password
    return body


def create_org(client: TestClient, token: str, name: str = "Acme Agency") -> dict:
    slug = unique("org")
    r = client.post("/organizations", json={"name": name, "slug": slug}, headers=auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def create_workspace(client: TestClient, token: str, org_id: str, name: str = "Client One") -> dict:
    slug = unique("ws")
    r = client.post(
        f"/organizations/{org_id}/workspaces",
        json={"name": name, "slug": slug, "kind": "client"},
        headers=auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()
