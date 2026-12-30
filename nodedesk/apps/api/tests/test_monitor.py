from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.services import llm_gateway
from app.services import monitor as monitor_service
from helpers import auth, create_org, create_workspace, signup, tenant_session


def _setup(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    return s, org, ws


def _assessment(meaningful: bool, importance: str = "high", summary: str = "New review appeared") -> str:
    return json.dumps({
        "meaningful": meaningful, "importance": importance, "summary": summary,
        "changes": ["a new review"], "recommended_action": None,
    })


def _reply_json(reply: str = "Thank you for the feedback — we are looking into it.",
                escalate: bool = False) -> str:
    return json.dumps({"reply": reply, "tone": "professional",
                       "addresses_issue": True, "escalate": escalate})


class FakeFetcher:
    def __init__(self, content: str):
        self.content = content
        self.calls = 0

    def __call__(self, url: str):
        self.calls += 1
        return self.content, 200, len(self.content)


def _create_source(client, token, ws_id, *, kind="review_page", name="Google reviews", url="https://example.com/reviews"):
    r = client.post(
        f"/workspaces/{ws_id}/monitor/sources",
        json={"kind": kind, "name": name, "url": url, "interval_minutes": 60},
        headers=auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Snapshots, diffs, alerts
# ---------------------------------------------------------------------------


def test_baseline_then_unchanged_then_changed_with_alert(client, monkeypatch):
    s, org, ws = _setup(client)
    token = s["access_token"]
    source = _create_source(client, token, ws["id"])

    fetcher = FakeFetcher("Review: Great service! 5 stars")
    monkeypatch.setattr(monitor_service, "get_fetcher", lambda: fetcher)

    first = client.post(f"/monitor/sources/{source['id']}/run", headers=auth(token))
    assert first.status_code == 200
    assert first.json()["status"] == "baseline"

    same = client.post(f"/monitor/sources/{source['id']}/run", headers=auth(token))
    assert same.json()["status"] == "unchanged"

    snapshots = client.get(f"/monitor/sources/{source['id']}/snapshots", headers=auth(token)).json()
    assert len(snapshots) == 1

    # content changes → a change record + an alert
    fetcher.content = "Review: Great service! 5 stars\nReview: Terrible, never coming back. 1 star"
    llm_gateway.set_stub_response(_assessment(True, "high", "A new 1-star review appeared"))
    try:
        changed = client.post(f"/monitor/sources/{source['id']}/run", headers=auth(token))
    finally:
        llm_gateway.set_stub_response(None)

    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert body["status"] == "changed"
    assert body["meaningful"] is True
    assert body["summary"] == "A new 1-star review appeared"

    changes = client.get(f"/workspaces/{ws['id']}/monitor/changes", headers=auth(token)).json()
    assert len(changes) == 1
    assert changes[0]["importance"] == "high"
    assert changes[0]["source_name"] == "Google reviews"
    assert "new 1-star review" in changes[0]["details"]["diff"] or "Terrible" in changes[0]["details"]["diff"]

    alerts = client.get(f"/workspaces/{ws['id']}/alerts", headers=auth(token)).json()
    assert len(alerts) == 1
    assert alerts[0]["status"] == "open"
    assert alerts[0]["severity"] == "high"

    # acknowledging an alert
    ack = client.post(f"/alerts/{alerts[0]['id']}/acknowledge", headers=auth(token))
    assert ack.status_code == 200
    assert ack.json()["status"] == "acknowledged"

    # the source remembers its last run
    sources = client.get(f"/workspaces/{ws['id']}/monitor/sources", headers=auth(token)).json()
    assert sources[0]["last_status"] == "changed"
    assert sources[0]["last_run_at"] is not None


def test_meaningless_change_records_no_alert(client, monkeypatch):
    s, org, ws = _setup(client)
    token = s["access_token"]
    source = _create_source(client, token, ws["id"])

    fetcher = FakeFetcher("Reviews page — 12 reviews")
    monkeypatch.setattr(monitor_service, "get_fetcher", lambda: fetcher)
    client.post(f"/monitor/sources/{source['id']}/run", headers=auth(token))

    fetcher.content = "Reviews page — 12 reviews. Ad: 20% off today only."
    llm_gateway.set_stub_response(_assessment(False, "low", "Only an advertisement banner changed"))
    try:
        changed = client.post(f"/monitor/sources/{source['id']}/run", headers=auth(token))
    finally:
        llm_gateway.set_stub_response(None)

    assert changed.json()["status"] == "changed"
    assert changed.json()["meaningful"] is False

    changes = client.get(f"/workspaces/{ws['id']}/monitor/changes", headers=auth(token)).json()
    assert len(changes) == 1
    assert changes[0]["meaningful"] is False

    alerts = client.get(f"/workspaces/{ws['id']}/alerts", headers=auth(token)).json()
    assert alerts == []


def test_blocked_and_failed_fetches_are_recorded_not_retried(client, monkeypatch):
    s, org, ws = _setup(client)
    token = s["access_token"]
    source = _create_source(client, token, ws["id"])

    def blocked(url):
        raise monitor_service.FetchBlocked("robots.txt disallows fetching this URL")

    monkeypatch.setattr(monitor_service, "get_fetcher", lambda: blocked)
    blocked_run = client.post(f"/monitor/sources/{source['id']}/run", headers=auth(token))
    assert blocked_run.json()["status"] == "blocked"

    def broken(url):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(monitor_service, "get_fetcher", lambda: broken)
    failed_run = client.post(f"/monitor/sources/{source['id']}/run", headers=auth(token))
    assert failed_run.json()["status"] == "error"

    sources = client.get(f"/workspaces/{ws['id']}/monitor/sources", headers=auth(token)).json()
    assert sources[0]["last_status"] == "error"
    assert sources[0]["last_error"]

    # no snapshot was created by either attempt
    assert client.get(f"/monitor/sources/{source['id']}/snapshots", headers=auth(token)).json() == []


def test_run_due_respects_the_interval(client, monkeypatch):
    s, org, ws = _setup(client)
    token = s["access_token"]
    source = _create_source(client, token, ws["id"])  # interval 60 minutes

    fetcher = FakeFetcher("version one")
    monkeypatch.setattr(monitor_service, "get_fetcher", lambda: fetcher)

    first = client.post(f"/workspaces/{ws['id']}/monitor/run-due", headers=auth(token)).json()
    assert first["ran"] == 1

    second = client.post(f"/workspaces/{ws['id']}/monitor/run-due", headers=auth(token)).json()
    assert second["ran"] == 0  # not due yet

    later = datetime.now(timezone.utc) + timedelta(minutes=61)
    with tenant_session(s["user"]["id"], ws["id"]) as session:
        due = monitor_service.run_due_sources(session, ws["id"], now=later, fetcher=fetcher)
    assert due["ran"] == 1

    # disabled sources never run
    client.patch(f"/monitor/sources/{source['id']}", json={"enabled": False}, headers=auth(token))
    with tenant_session(s["user"]["id"], ws["id"]) as session:
        due = monitor_service.run_due_sources(session, str(ws["id"]), now=later + timedelta(hours=5),
                                              fetcher=fetcher)
    assert due["ran"] == 0


# ---------------------------------------------------------------------------
# Review replies: draft → approval → publish
# ---------------------------------------------------------------------------


def test_review_reply_cannot_be_published_before_approval(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    llm_gateway.set_stub_response(_reply_json("Thank you for the review — we are sorry to hear this."))
    try:
        created = client.post(
            f"/workspaces/{ws['id']}/review-replies",
            json={"review_text": "Service was slow and nobody picked up the phone.", "review_ref": "rev-1"},
            headers=auth(token),
        )
    finally:
        llm_gateway.set_stub_response(None)

    assert created.status_code == 201, created.text
    reply = created.json()
    assert reply["status"] == "pending_approval"
    assert reply["approval_id"] is not None
    assert "sorry" in reply["draft_text"].lower()

    blocked = client.post(f"/review-replies/{reply['id']}/publish", headers=auth(token))
    assert blocked.status_code == 409

    # the approval is in the shared queue
    queue = client.get(f"/workspaces/{ws['id']}/approvals", headers=auth(token)).json()
    assert len(queue) == 1
    assert queue[0]["module"] == "monitor"
    assert queue[0]["source_type"] == "review_reply"

    # editing the draft is allowed while it is pending
    edited = client.patch(
        f"/review-replies/{reply['id']}",
        json={"draft_text": "Thank you for telling us. Our manager will call you today."},
        headers=auth(token),
    )
    assert edited.status_code == 200
    assert edited.json()["draft_text"].startswith("Thank you for telling us")

    # approve → reply becomes approved → publish succeeds
    approved = client.post(
        f"/approvals/{reply['approval_id']}/decisions",
        json={"decision": "approve", "note": "looks good"},
        headers=auth(token),
    )
    assert approved.status_code == 200

    listed = client.get(f"/workspaces/{ws['id']}/review-replies", headers=auth(token)).json()
    assert listed[0]["status"] == "approved"

    published = client.post(f"/review-replies/{reply['id']}/publish", headers=auth(token))
    assert published.status_code == 200
    assert published.json()["status"] == "published"
    assert published.json()["published_at"] is not None

    again = client.post(f"/review-replies/{reply['id']}/publish", headers=auth(token))
    assert again.status_code == 409


def test_rejected_review_reply_cannot_be_published(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    llm_gateway.set_stub_response(_reply_json("Thanks!"))
    try:
        reply = client.post(
            f"/workspaces/{ws['id']}/review-replies",
            json={"review_text": "Not happy at all."},
            headers=auth(token),
        ).json()
    finally:
        llm_gateway.set_stub_response(None)

    rejected = client.post(
        f"/approvals/{reply['approval_id']}/decisions",
        json={"decision": "reject", "note": "we do not reply to this one"},
        headers=auth(token),
    )
    assert rejected.status_code == 200

    listed = client.get(f"/workspaces/{ws['id']}/review-replies", headers=auth(token)).json()
    assert listed[0]["status"] == "rejected"
    assert client.post(f"/review-replies/{reply['id']}/publish", headers=auth(token)).status_code == 409


def test_escalating_review_is_marked_high_risk(client):
    s, org, ws = _setup(client)
    token = s["access_token"]

    llm_gateway.set_stub_response(_reply_json("We have received your message and will respond.", escalate=True))
    try:
        reply = client.post(
            f"/workspaces/{ws['id']}/review-replies",
            json={"review_text": "I am taking legal action."},
            headers=auth(token),
        ).json()
    finally:
        llm_gateway.set_stub_response(None)

    queue = client.get(f"/workspaces/{ws['id']}/approvals", headers=auth(token)).json()
    assert queue[0]["risk_level"] == "high"


# ---------------------------------------------------------------------------
# Isolation and guards
# ---------------------------------------------------------------------------


def test_monitor_is_tenant_isolated(client):
    a, org_a, ws_a = _setup(client)
    b = signup(client)
    source = _create_source(client, a["access_token"], ws_a["id"])

    assert client.get(f"/workspaces/{ws_a['id']}/monitor/sources", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/monitor/sources/{source['id']}/snapshots", headers=auth(b["access_token"])).status_code == 404
    assert client.get(f"/workspaces/{ws_a['id']}/alerts", headers=auth(b["access_token"])).status_code == 404
    assert client.post(f"/monitor/sources/{source['id']}/run", headers=auth(b["access_token"])).status_code == 404

    with tenant_session(b["user"]["id"]) as session:
        from sqlalchemy import text

        for table in ("monitor_sources", "monitor_snapshots", "monitor_changes", "alerts", "review_replies"):
            assert session.execute(text(f"select count(*) from {table}")).scalar() == 0, table


def test_source_url_must_be_http(client):
    s, org, ws = _setup(client)
    r = client.post(
        f"/workspaces/{ws['id']}/monitor/sources",
        json={"kind": "competitor_page", "name": "Bad", "url": "ftp://example.com/x"},
        headers=auth(s["access_token"]),
    )
    assert r.status_code == 422


def test_diff_is_computed_in_code():
    diff = monitor_service.unified_diff("line one\nline two\n", "line one\nline three\n")
    assert "-line two" in diff
    assert "+line three" in diff
