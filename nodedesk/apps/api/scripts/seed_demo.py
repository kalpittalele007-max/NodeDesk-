"""Seed the two [DEMO] presets from the master prompt.

    Preset A — Digital marketing agency: 5 client workspaces, sample approvals,
               sample exceptions, sample usage.
    Preset B — AI automation agency: 3 client workspaces with invoice and
               support-flavoured data.

Everything created here is prefixed "[DEMO]" and belongs to a dedicated demo
account (demo@nodedesk.example / DemoPassword123!). Demo records are never
mixed with real customer data: they live in their own organisations.

Run from apps/api with DATABASE_URL set:
    python scripts/seed_demo.py
"""
from __future__ import annotations

import pathlib
import sys
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.db import SessionLocal, set_tenant_context  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services import approvals as approvals_service  # noqa: E402
from app.services import business_brain, exceptions as exceptions_service  # noqa: E402
from app.services import usage as usage_service  # noqa: E402

DEMO_EMAIL = "demo@nodedesk.example"
DEMO_PASSWORD = "DemoPassword123!"


def ensure_demo_user(session) -> str:
    row = session.execute(
        text("select id from app.find_user_by_email(:email)"), {"email": DEMO_EMAIL}
    ).first()
    if row:
        return str(row[0])
    user_id = uuid.uuid4()
    session.execute(
        text("insert into public.users (id, email, password_hash, full_name) "
             "values (:id, :email, :password_hash, 'Demo Owner')"),
        {"id": str(user_id), "email": DEMO_EMAIL, "password_hash": hash_password(DEMO_PASSWORD)},
    )
    session.commit()
    return str(user_id)


def ensure_org(session, user_id: str, name: str, slug: str) -> str:
    set_tenant_context(session, user_id=user_id)
    existing = session.execute(
        text("select id from public.organizations where slug = :slug"), {"slug": slug}
    ).first()
    if existing:
        return str(existing[0])
    row = session.execute(
        text("select * from app.create_organization(:name, :slug)"), {"name": name, "slug": slug}
    ).mappings().one()
    session.commit()
    return str(row["id"])


def ensure_workspace(session, user_id: str, org_id: str, name: str, slug: str) -> str:
    set_tenant_context(session, user_id=user_id, workspace_id=None)
    existing = session.execute(
        text("select id from public.workspaces where organization_id = :o and slug = :s"),
        {"o": org_id, "s": slug},
    ).first()
    if existing:
        return str(existing[0])
    ws_id = uuid.uuid4()
    session.execute(
        text("insert into public.workspaces (id, organization_id, name, slug, kind) "
             "values (:id, :org, :name, :slug, 'client')"),
        {"id": str(ws_id), "org": org_id, "name": name, "slug": slug},
    )
    session.execute(
        text("insert into public.workspace_members (organization_id, workspace_id, user_id, role) "
             "values (:org, :ws, :user, 'manager')"),
        {"org": org_id, "ws": str(ws_id), "user": user_id},
    )
    session.commit()
    return str(ws_id)


def seed_workspace_data(session, user_id: str, org_id: str, ws_id: str, *, profile: str) -> None:
    set_tenant_context(session, user_id=user_id, workspace_id=ws_id)

    business_brain.propose_fact(
        session, organization_id=org_id, workspace_id=ws_id,
        key="business_hours", value={"mon_fri": "09:00-18:00", "sat": "10:00-14:00"},
        category="operations", source_type="manual", actor_user_id=user_id,
    )
    fact = business_brain.propose_fact(
        session, organization_id=org_id, workspace_id=ws_id,
        key="appointment_fee", value={"amount": 500, "currency": "INR"},
        category="pricing", source_type="website", actor_user_id=user_id,
    )["fact"]
    business_brain.verify_fact(session, fact["id"], user_id)

    approvals_service.create_approval(
        session, organization_id=org_id, workspace_id=ws_id,
        module="invoice" if profile == "automation" else "lead",
        title=f"[DEMO] Approve reply for {profile} enquiry",
        summary="AI drafted a reply; approval requested before sending.",
        proposed_action={"action": "send_message", "channel": "whatsapp"},
        validation=[{"check": "source_grounded", "ok": True}],
        risk_level="medium", priority="normal", requested_by="demo-seed",
    )
    approved = approvals_service.create_approval(
        session, organization_id=org_id, workspace_id=ws_id,
        module="monitor",
        title="[DEMO] Publish drafted review reply",
        summary="Reply drafted for a 4-star review.",
        proposed_action={"action": "publish_review_reply"},
        risk_level="low", priority="low", requested_by="demo-seed",
    )
    approvals_service.decide(
        session, request_id=approved["id"], actor_user_id=user_id,
        decision="approve", note="Approved in demo seed",
    )

    exceptions_service.raise_exception(
        session, organization_id=org_id, workspace_id=ws_id,
        category="integration_failure",
        title="[DEMO] Sample integration warning",
        explanation="Demo exception: the sample integration token is about to expire.",
        severity="medium",
        suggested_resolution="Reconnect the integration from Settings.",
    )

    for kind, model, tokens in (("llm", "gpt-4o-mini", 1200), ("llm", "gpt-4o-mini", 800)):
        usage_service.record_usage(
            session, organization_id=org_id, workspace_id=ws_id, kind=kind,
            provider="openai", model=model, input_tokens=tokens, output_tokens=tokens // 2,
            cost_micros=tokens * 150 // 1000 + (tokens // 2) * 600 // 1000,
            metadata={"demo": True},
        )
    session.commit()


PRESET_A = [
    ("[DEMO] Sharma Dental Clinic", "demo-sharma-dental"),
    ("[DEMO] Kohli Interiors", "demo-kohli-interiors"),
    ("[DEMO] GreenLeaf Organics", "demo-greenleaf-organics"),
    ("[DEMO] Nair Legal", "demo-nair-legal"),
    ("[DEMO] Urban Threads", "demo-urban-threads"),
]

PRESET_B = [
    ("[DEMO] Rao Logistics", "demo-rao-logistics"),
    ("[DEMO] Mehta Textiles", "demo-mehta-textiles"),
    ("[DEMO] Surya Solar", "demo-surya-solar"),
]


def main() -> int:
    session = SessionLocal()
    try:
        user_id = ensure_demo_user(session)

        org_a = ensure_org(session, user_id, "[DEMO] Brightline Digital", "demo-brightline-digital")
        for name, slug in PRESET_A:
            ws_id = ensure_workspace(session, user_id, org_a, name, slug)
            seed_workspace_data(session, user_id, org_a, ws_id, profile="marketing")

        org_b = ensure_org(session, user_id, "[DEMO] AutomateWorks", "demo-automateworks")
        for name, slug in PRESET_B:
            ws_id = ensure_workspace(session, user_id, org_b, name, slug)
            seed_workspace_data(session, user_id, org_b, ws_id, profile="automation")

        print("Demo seed complete.")
        print(f"  login: {DEMO_EMAIL} / {DEMO_PASSWORD}")
        print("  Preset A: [DEMO] Brightline Digital (5 client workspaces)")
        print("  Preset B: [DEMO] AutomateWorks (3 client workspaces)")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
