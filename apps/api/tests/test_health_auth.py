from __future__ import annotations

from helpers import signup, auth


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"


def test_signup_login_me(client):
    s = signup(client)
    token = s["access_token"]

    me = client.get("/auth/me", headers=auth(token))
    assert me.status_code == 200
    assert me.json()["user"]["email"] == s["email"]
    assert me.json()["memberships"] == []

    login = client.post("/auth/login", json={"email": s["email"], "password": s["password"]})
    assert login.status_code == 200
    assert login.json()["user"]["id"] == s["user"]["id"]


def test_duplicate_signup_rejected(client):
    s = signup(client)
    again = client.post("/auth/signup", json={"email": s["email"], "password": "Password123!"})
    assert again.status_code == 409


def test_wrong_password_rejected(client):
    s = signup(client)
    bad = client.post("/auth/login", json={"email": s["email"], "password": "not-the-password"})
    assert bad.status_code == 401


def test_protected_route_requires_token(client):
    assert client.get("/auth/me").status_code == 401
    assert client.get("/organizations", headers={"Authorization": "Bearer nonsense"}).status_code == 401
