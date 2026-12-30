from __future__ import annotations

from sqlalchemy import text

from app.services import outbox
from helpers import create_org, create_workspace, signup, tenant_session


def test_enqueue_is_idempotent_by_dedupe_key(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])

    with tenant_session(s["user"]["id"], ws["id"]) as session:
        first = outbox.enqueue(
            session, event_type="workspace.created", organization_id=org["id"],
            workspace_id=ws["id"], payload={"a": 1}, dedupe_key="ws-created-1",
        )
        second = outbox.enqueue(
            session, event_type="workspace.created", organization_id=org["id"],
            workspace_id=ws["id"], payload={"a": 1}, dedupe_key="ws-created-1",
        )
        assert first is not None
        assert second is None

        count = session.execute(
            text("select count(*) from outbox_events where dedupe_key = 'ws-created-1'")
        ).scalar()
        assert count == 1

        # Drain it so later tests start from a clean outbox.
        outbox.dispatch_pending(session, lambda event: None)


def test_dispatch_marks_dispatched_and_retries_failures(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])

    sent: list[dict] = []

    with tenant_session(s["user"]["id"], ws["id"]) as session:
        outbox.enqueue(session, event_type="test.ok", organization_id=org["id"],
                       workspace_id=ws["id"], payload={"n": 1})
        result = outbox.dispatch_pending(session, lambda ev: sent.append(ev))
        assert result["dispatched"] >= 1
        assert any(ev["event_type"] == "test.ok" for ev in sent)
        status = session.execute(
            text("select status from outbox_events where event_type = 'test.ok'")
        ).scalar()
        assert status == "dispatched"

    def broken_sender(event):
        raise RuntimeError("queue down")

    with tenant_session(s["user"]["id"], ws["id"]) as session:
        outbox.enqueue(session, event_type="test.fail", organization_id=org["id"],
                       workspace_id=ws["id"], payload={"n": 2})
        result = outbox.dispatch_pending(session, broken_sender, max_attempts=1)
        assert result["dead"] == 1
        row = session.execute(
            text("select status, attempts from outbox_events where event_type = 'test.fail'")
        ).mappings().one()
        assert row["status"] == "dead"
        assert row["attempts"] == 1
        dead = session.execute(
            text("select count(*) from dead_letter_records where source = 'outbox'")
        ).scalar()
        assert dead >= 1
