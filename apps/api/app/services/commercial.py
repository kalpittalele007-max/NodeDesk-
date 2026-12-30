"""Phase 10 — Commercial Readiness.

  * subscription plans and per-workspace entitlements
  * usage limits that are actually enforced (AI budget, conversations, workspaces)
  * billing events (HMAC-verified webhook → status changes), no provider SDK
  * white-label branding per organisation (logo, colours, custom domain)
  * the client portal (a workspace viewer sees a client-safe summary)
  * onboarding checklist computed from real workspace state
  * deep health check and backup manifests

Nothing here invents money: prices and limits come from the plan rows, usage
comes from the usage ledger, and a plan that is not assigned means no limit.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from . import audit

DEFAULT_LIMITS = {"max_workspaces": None, "ai_cost_usd_per_month": None, "included_conversations": None}


class CommercialError(Exception):
    pass


class UsageLimitExceeded(CommercialError):
    """A plan limit was hit — the action is refused, not silently allowed."""


class CommercialNotFound(CommercialError):
    pass


# ---------------------------------------------------------------------------
# Plans and entitlements
# ---------------------------------------------------------------------------


def list_plans(session: Session) -> list[dict]:
    rows = session.execute(
        text("select * from public.subscription_plans where is_active order by monthly_price")
    ).mappings().all()
    return [dict(r) for r in rows]


def get_plan(session: Session, key: str) -> dict | None:
    row = session.execute(
        text("select * from public.subscription_plans where key = :key"), {"key": key}
    ).mappings().first()
    return dict(row) if row else None


def get_entitlement(session: Session, workspace_id: str) -> dict | None:
    row = session.execute(
        text(
            "select e.*, p.key as plan_key, p.name as plan_name, p.limits, p.monthly_price, p.currency "
            "from public.workspace_entitlements e join public.subscription_plans p on p.id = e.plan_id "
            "where e.workspace_id = :ws"
        ),
        {"ws": str(workspace_id)},
    ).mappings().first()
    return dict(row) if row else None


def assign_plan(session: Session, *, organization_id: str, workspace_id: str, plan_key: str,
                status: str = "active", period_end: datetime | None = None,
                overrides: dict | None = None) -> dict:
    plan = get_plan(session, plan_key)
    if plan is None:
        raise CommercialNotFound("plan not found")
    if status not in ("active", "trialing", "past_due", "cancelled"):
        raise CommercialError("unknown entitlement status")
    row = session.execute(
        text(
            "insert into public.workspace_entitlements "
            "(workspace_id, organization_id, plan_id, status, current_period_end, limit_overrides, updated_at) "
            "values (:ws, :org, :plan, :status, :end, cast(:overrides as jsonb), now()) "
            "on conflict (workspace_id) do update set plan_id = excluded.plan_id, status = excluded.status, "
            "  current_period_end = excluded.current_period_end, limit_overrides = excluded.limit_overrides, "
            "  updated_at = now() returning *"
        ),
        {"ws": str(workspace_id), "org": str(organization_id), "plan": str(plan["id"]),
         "status": status, "end": period_end, "overrides": json.dumps(overrides or {})},
    ).mappings().one()
    audit.write_audit(
        session, organization_id=str(organization_id), workspace_id=str(workspace_id),
        action="entitlement.assigned", entity_type="workspace_entitlement",
        entity_id=str(workspace_id), metadata={"plan": plan_key, "status": status},
    )
    return dict(row)


def org_entitlements(session: Session, organization_id: str) -> list[dict]:
    rows = session.execute(
        text(
            "select w.id as workspace_id, w.name, e.status, p.key as plan_key, p.name as plan_name, p.limits "
            "from public.workspaces w "
            "left join public.workspace_entitlements e on e.workspace_id = w.id "
            "left join public.subscription_plans p on p.id = e.plan_id "
            "where w.organization_id = :org order by w.name"
        ),
        {"org": str(organization_id)},
    ).mappings().all()
    out = []
    for r in rows:
        item = dict(r)
        item["usage"] = usage_snapshot(session, str(r["workspace_id"]))
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# Usage and limits
# ---------------------------------------------------------------------------


def _month_start() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def usage_snapshot(session: Session, workspace_id: str) -> dict:
    row = session.execute(
        text(
            "select "
            " (select coalesce(sum(cost_micros), 0) from public.usage_ledger "
            "    where workspace_id = :ws and created_at >= :start) as ai_cost_micros, "
            " (select count(*) from public.support_conversations "
            "    where workspace_id = :ws and created_at >= :start) as conversations"
        ),
        {"ws": str(workspace_id), "start": _month_start()},
    ).mappings().one()
    return {"ai_cost_usd": round(int(row["ai_cost_micros"]) / 1_000_000, 4),
            "conversations": int(row["conversations"])}


def _limits_for(session: Session, workspace_id: str) -> dict:
    entitlement = get_entitlement(session, workspace_id)
    if entitlement is None or entitlement["status"] in ("cancelled",):
        return dict(DEFAULT_LIMITS)
    limits = entitlement.get("limits") or {}
    overrides = entitlement.get("limit_overrides") or {}
    return {**DEFAULT_LIMITS, **limits, **overrides}


def check_llm_budget(session: Session, workspace_id: str | None) -> None:
    """Called by the LLM gateway before a provider call. Raises when over budget."""
    if not workspace_id:
        return
    limits = _limits_for(session, str(workspace_id))
    cap = limits.get("ai_cost_usd_per_month")
    if cap is None:
        return
    usage = usage_snapshot(session, str(workspace_id))
    if usage["ai_cost_usd"] >= float(cap):
        raise UsageLimitExceeded(
            f"AI budget reached for this workspace: ${usage['ai_cost_usd']:.2f} of ${float(cap):.2f} this month"
        )


def check_conversation_limit(session: Session, workspace_id: str) -> None:
    limits = _limits_for(session, str(workspace_id))
    cap = limits.get("included_conversations")
    if cap is None:
        return
    usage = usage_snapshot(session, workspace_id)
    if usage["conversations"] >= int(cap):
        raise UsageLimitExceeded(
            f"conversation limit reached: {usage['conversations']} of {int(cap)} this month"
        )


def check_workspace_limit(session: Session, organization_id: str) -> None:
    """The org's plan (taken from any of its workspaces) caps the number of workspaces."""
    row = session.execute(
        text(
            "select p.limits from public.workspace_entitlements e "
            "join public.subscription_plans p on p.id = e.plan_id "
            "where e.organization_id = :org order by e.updated_at desc limit 1"
        ),
        {"org": str(organization_id)},
    ).mappings().first()
    if row is None:
        return
    cap = (row["limits"] or {}).get("max_workspaces")
    if cap is None:
        return
    count = session.execute(
        text("select count(*) from public.workspaces where organization_id = :org"), {"org": str(organization_id)}
    ).scalar()
    if int(count) >= int(cap):
        raise UsageLimitExceeded(f"workspace limit reached: {count} of {int(cap)} on this plan")


# ---------------------------------------------------------------------------
# Billing events
# ---------------------------------------------------------------------------


def record_billing_event(session: Session, *, organization_id: str, provider: str, external_id: str,
                         event_type: str, amount: float | None = None, currency: str | None = None,
                         payload: dict | None = None) -> int | None:
    """Idempotent by (provider, external_id); a definer function applies the status change."""
    return session.execute(
        text("select app.record_billing_event(:org, :provider, :ext, :type, :amount, :currency, cast(:payload as jsonb))"),
        {"org": str(organization_id), "provider": provider, "ext": external_id, "type": event_type,
         "amount": amount, "currency": currency, "payload": json.dumps(payload or {})},
    ).scalar()


def list_billing_events(session: Session, organization_id: str, limit: int = 100) -> list[dict]:
    rows = session.execute(
        text("select * from public.billing_events where organization_id = :org order by created_at desc limit :limit"),
        {"org": str(organization_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# White-label branding
# ---------------------------------------------------------------------------


def get_branding(session: Session, organization_id: str) -> dict:
    row = session.execute(
        text("select * from public.organization_branding where organization_id = :org"), {"org": str(organization_id)}
    ).mappings().first()
    if row:
        return dict(row)
    return {"organization_id": str(organization_id), "display_name": None, "logo_url": None,
            "primary_color": "#0E0E10", "accent_color": "#FF4D1C", "custom_domain": None,
            "support_email": None, "portal_enabled": False}


def upsert_branding(session: Session, organization_id: str, **changes: Any) -> dict:
    current = get_branding(session, organization_id)
    merged = {**current, **{k: v for k, v in changes.items() if v is not None}}
    row = session.execute(
        text(
            "insert into public.organization_branding "
            "(organization_id, display_name, logo_url, primary_color, accent_color, custom_domain, support_email, portal_enabled, updated_at) "
            "values (:org, :name, :logo, :primary, :accent, :domain, :email, :portal, now()) "
            "on conflict (organization_id) do update set display_name = excluded.display_name, "
            "  logo_url = excluded.logo_url, primary_color = excluded.primary_color, accent_color = excluded.accent_color, "
            "  custom_domain = excluded.custom_domain, support_email = excluded.support_email, "
            "  portal_enabled = excluded.portal_enabled, updated_at = now() returning *"
        ),
        {"org": str(organization_id), "name": merged.get("display_name"), "logo": merged.get("logo_url"),
         "primary": merged.get("primary_color") or "#0E0E10", "accent": merged.get("accent_color") or "#FF4D1C",
         "domain": merged.get("custom_domain"), "email": merged.get("support_email"),
         "portal": bool(merged.get("portal_enabled"))},
    ).mappings().one()
    return dict(row)


# ---------------------------------------------------------------------------
# Client portal
# ---------------------------------------------------------------------------


def invite_client_viewer(session: Session, *, organization_id: str, workspace_id: str, email: str,
                         actor_user_id: str | None = None) -> dict:
    """A client contact gets workspace 'viewer' access through the existing membership helper."""
    # users are hidden from everyone but themselves by RLS, so the lookup goes
    # through the definer helper the login flow already uses.
    user = session.execute(
        text("select id, email from app.find_user_by_email(:e)"), {"e": email}
    ).mappings().first()
    if user is None:
        raise CommercialNotFound("no NodeDesk account exists for that email — the client must sign up first")
    row = session.execute(
        text("select * from app.add_workspace_member(:ws, :email, 'viewer')"),
        {"ws": str(workspace_id), "email": email},
    ).mappings().first()
    audit.write_audit(
        session, organization_id=str(organization_id), workspace_id=str(workspace_id),
        actor_user_id=actor_user_id, action="portal.client_invited", entity_type="workspace_member",
        entity_id=str(row["id"]) if row else None, metadata={"email": email},
    )
    return {"workspace_id": str(workspace_id), "email": user["email"], "role": "viewer"}


def portal_summary(session: Session, workspace_id: str) -> dict:
    """What a client sees: their own activity, no agency-private cost or margin."""
    workspace = session.execute(
        text("select id, name, status from public.workspaces where id = :ws"), {"ws": str(workspace_id)}
    ).mappings().first()
    if workspace is None:
        raise CommercialNotFound("workspace not found")
    counts = session.execute(
        text(
            "select "
            " (select count(*) from public.invoices where workspace_id = :ws and status = 'validated') as invoices_validated, "
            " (select count(*) from public.appointments where workspace_id = :ws "
            "    and status in ('scheduled','confirmed','completed')) as appointments, "
            " (select count(*) from public.support_conversations where workspace_id = :ws) as conversations, "
            " (select count(*) from public.approval_requests where workspace_id = :ws "
            "    and status in ('suggested','validated','needs_approval')) as approvals_pending, "
            " (select count(*) from public.knowledge_documents where workspace_id = :ws and status = 'ready') as knowledge_documents"
        ),
        {"ws": str(workspace_id)},
    ).mappings().one()
    approvals = session.execute(
        text("select id, title, status, module, created_at from public.approval_requests "
             "where workspace_id = :ws and status in ('suggested','validated','needs_approval') "
             "order by created_at desc limit 10"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return {
        "workspace": dict(workspace),
        "counts": dict(counts),
        "pending_approvals": [dict(a) for a in approvals],
    }


# ---------------------------------------------------------------------------
# Onboarding — computed from real state
# ---------------------------------------------------------------------------


def onboarding(session: Session, workspace_id: str) -> dict:
    row = session.execute(
        text(
            "select "
            " exists(select 1 from public.knowledge_documents where workspace_id = :ws) as knowledge, "
            " exists(select 1 from public.booking_settings where workspace_id = :ws) as calendar, "
            " exists(select 1 from public.lead_criteria where workspace_id = :ws and active) as lead_criteria, "
            " exists(select 1 from public.whatsapp_channels where workspace_id = :ws) as whatsapp, "
            " exists(select 1 from public.monitor_sources where workspace_id = :ws) as monitor, "
            " exists(select 1 from public.workflows where workspace_id = :ws) as workflow, "
            " exists(select 1 from public.voice_settings where workspace_id = :ws and enabled) as voice, "
            " exists(select 1 from public.workspace_members where workspace_id = :ws) as team"
        ),
        {"ws": str(workspace_id)},
    ).mappings().one()
    done = {k: bool(v) for k, v in dict(row).items()}
    steps = [
        {"key": "knowledge", "label": "Add your knowledge base", "done": done["knowledge"]},
        {"key": "lead_criteria", "label": "Set your lead qualification criteria", "done": done["lead_criteria"]},
        {"key": "calendar", "label": "Set working hours and holidays", "done": done["calendar"]},
        {"key": "whatsapp", "label": "Connect a WhatsApp number", "done": done["whatsapp"]},
        {"key": "monitor", "label": "Add a page to monitor", "done": done["monitor"]},
        {"key": "voice", "label": "Turn on the voice receptionist", "done": done["voice"]},
        {"key": "workflow", "label": "Create your first workflow", "done": done["workflow"]},
        {"key": "team", "label": "Invite your team", "done": done["team"]},
    ]
    completed = sum(1 for s in steps if s["done"])
    return {"workspace_id": str(workspace_id), "steps": steps, "completed": completed,
            "total": len(steps), "percent": round(100 * completed / len(steps))}


# ---------------------------------------------------------------------------
# Deep health and backups
# ---------------------------------------------------------------------------


def deep_health(session: Session) -> dict:
    checks: dict[str, Any] = {}
    try:
        session.execute(text("select 1"))
        checks["database"] = {"ok": True}
    except Exception as exc:  # pragma: no cover - reported through the payload
        checks["database"] = {"ok": False, "error": str(exc)}
    for name, query in {
        "pgvector": "select count(*) from pg_extension where extname = 'vector'",
        "migrations": "select count(*) from schema_migrations",
    }.items():
        try:
            value = session.execute(text(query)).scalar()
            checks[name] = {"ok": bool(value), "value": int(value or 0)}
        except Exception as exc:  # pragma: no cover
            checks[name] = {"ok": False, "error": str(exc)}
    ok = all(c.get("ok") for c in checks.values())
    return {"status": "ok" if ok else "degraded", "checks": checks}


def record_backup(session: Session, *, status: str, size_bytes: int | None, checksum: str | None,
                  location: str | None, note: str | None = None) -> dict:
    row = session.execute(
        text(
            "insert into public.backup_runs (finished_at, status, size_bytes, checksum_sha256, location, note) "
            "values (now(), :status, :size, :checksum, :location, :note) returning *"
        ),
        {"status": status, "size": size_bytes, "checksum": checksum, "location": location, "note": note},
    ).mappings().one()
    return dict(row)


def list_backups(session: Session, limit: int = 20) -> list[dict]:
    rows = session.execute(
        text("select * from public.backup_runs order by started_at desc limit :limit"), {"limit": limit}
    ).mappings().all()
    return [dict(r) for r in rows]
