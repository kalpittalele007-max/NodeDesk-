"""Phase 8 — Agency Intelligence.

Everything here is computed from the tenant-scoped tables the modules already
write. The agency owner (org admin) sees their own organisation's workspaces
through the same row-level security that protects everyone else
(`can_access_workspace` is true for org admins).

Only aggregate indicators cross workspace boundaries — counts, costs, health —
never a client's private customer records.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

DEFAULT_ASSUMPTIONS: dict[str, Any] = {
    "invoice_minutes": 5,
    "appointment_minutes": 10,
    "conversation_minutes": 6,
    "hourly_rate": None,
}
HEALTH_STATUSES = ("healthy", "needs_attention", "critical", "paused")


class AgencyError(Exception):
    pass


class AgencyNotFound(AgencyError):
    pass


# ---------------------------------------------------------------------------
# Raw metrics (one query per workspace, all tenant-scoped tables)
# ---------------------------------------------------------------------------

_METRICS_SQL = """
select
  (select count(*) from invoices where workspace_id = :ws
      and created_at >= now() - (:days || ' days')::interval) as invoices_total,
  (select count(*) from invoices where workspace_id = :ws and status = 'validated'
      and created_at >= now() - (:days || ' days')::interval) as invoices_processed,
  (select count(*) from appointments where workspace_id = :ws
      and status in ('scheduled', 'confirmed', 'completed')
      and created_at >= now() - (:days || ' days')::interval) as appointments_booked,
  (select count(*) from support_conversations where workspace_id = :ws
      and created_at >= now() - (:days || ' days')::interval) as conversations_handled,
  (select count(*) from tickets where workspace_id = :ws
      and status in ('open', 'in_progress')) as tickets_open,
  (select count(*) from tickets where workspace_id = :ws and status = 'resolved'
      and coalesce(resolved_at, created_at) >= now() - (:days || ' days')::interval) as tickets_resolved,
  (select count(*) from approval_requests where workspace_id = :ws
      and status in ('suggested', 'validated', 'needs_approval')) as approvals_pending,
  (select count(*) from approval_decisions where workspace_id = :ws
      and created_at >= now() - (:days || ' days')::interval) as approvals_decided,
  (select coalesce(sum(cost_micros), 0) from usage_ledger where workspace_id = :ws
      and created_at >= now() - (:days || ' days')::interval) as ai_cost_micros,
  (select count(*) from usage_ledger where workspace_id = :ws
      and created_at >= now() - (:days || ' days')::interval) as ai_requests,
  (select count(*) from exceptions where workspace_id = :ws and status = 'open') as open_exceptions,
  (select count(*) from exceptions where workspace_id = :ws and status = 'open'
      and severity in ('high', 'critical')) as high_exceptions,
  (select count(*) from call_logs where workspace_id = :ws
      and started_at >= now() - (:days || ' days')::interval) as calls,
  (select count(*) from call_logs where workspace_id = :ws and outcome = 'failed'
      and started_at >= now() - (:days || ' days')::interval) as failed_calls,
  (select count(*) from invoice_extractions where workspace_id = :ws and status = 'failed'
      and created_at >= now() - (:days || ' days')::interval) as failed_extractions,
  (select max(created_at) from audit_logs where workspace_id = :ws) as last_activity
"""

_MODULES_SQL = """
select
  (exists(select 1 from invoices where workspace_id = :ws)
     or exists(select 1 from documents where workspace_id = :ws)) as invoices,
  exists(select 1 from knowledge_documents where workspace_id = :ws) as support,
  exists(select 1 from leads where workspace_id = :ws) as leads,
  exists(select 1 from monitor_sources where workspace_id = :ws) as monitor,
  coalesce((select enabled from voice_settings where workspace_id = :ws), false) as voice
"""


def _workspaces(session: Session, organization_id: str) -> list[dict]:
    rows = session.execute(
        text("select id, name, slug, kind, status, created_at from public.workspaces "
             "where organization_id = :org order by name"),
        {"org": str(organization_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def _metrics(session: Session, workspace_id: str, days: int) -> dict:
    row = session.execute(text(_METRICS_SQL), {"ws": str(workspace_id), "days": int(days)}).mappings().one()
    return dict(row)


def _active_modules(session: Session, workspace_id: str) -> list[str]:
    row = session.execute(text(_MODULES_SQL), {"ws": str(workspace_id)}).mappings().one()
    return [name for name, present in row.items() if present]


def get_contract(session: Session, workspace_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.workspace_contracts where workspace_id = :ws"), {"ws": str(workspace_id)}
    ).mappings().first()
    return dict(row) if row else None


def upsert_contract(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    monthly_fee: float | None = None,
    currency: str | None = None,
    usd_rate: float | None = None,
    service_limits: dict | None = None,
    roi_assumptions: dict | None = None,
) -> dict:
    current = get_contract(session, workspace_id) or {}
    merged_limits = {**(current.get("service_limits") or {}), **(service_limits or {})}
    merged_assumptions = {**DEFAULT_ASSUMPTIONS, **(current.get("roi_assumptions") or {}), **(roi_assumptions or {})}
    row = session.execute(
        text(
            "insert into public.workspace_contracts "
            "(workspace_id, organization_id, monthly_fee, currency, usd_rate, service_limits, roi_assumptions, updated_at) "
            "values (:ws, :org, :fee, :cur, :rate, cast(:limits as jsonb), cast(:assumptions as jsonb), now()) "
            "on conflict (workspace_id) do update set monthly_fee = excluded.monthly_fee, "
            "  currency = excluded.currency, usd_rate = excluded.usd_rate, "
            "  service_limits = excluded.service_limits, roi_assumptions = excluded.roi_assumptions, updated_at = now() "
            "returning *"
        ),
        {
            "ws": str(workspace_id), "org": str(organization_id),
            "fee": monthly_fee if monthly_fee is not None else current.get("monthly_fee"),
            "cur": currency or current.get("currency") or "INR",
            "rate": usd_rate if usd_rate is not None else current.get("usd_rate"),
            "limits": json.dumps(merged_limits),
            "assumptions": json.dumps(merged_assumptions),
        },
    ).mappings().one()
    return dict(row)


# ---------------------------------------------------------------------------
# Client health
# ---------------------------------------------------------------------------


def compute_health(workspace: dict, metrics: dict, contract: dict | None,
                   *, now: datetime | None = None) -> dict:
    """Deterministic, explainable health: every point lost has a reason."""
    now = now or datetime.now(timezone.utc)

    if workspace["status"] != "active":
        return {"status": "paused", "score": 0,
                "reasons": [f"Workspace is {workspace['status']}"]}

    score = 100
    reasons: list[str] = []

    if metrics["high_exceptions"] > 0:
        score -= min(50, 25 * int(metrics["high_exceptions"]))
        reasons.append(f"{metrics['high_exceptions']} high-severity exception(s) open")

    other_exceptions = int(metrics["open_exceptions"]) - int(metrics["high_exceptions"])
    if other_exceptions > 0:
        score -= min(20, 5 * other_exceptions)
        reasons.append(f"{other_exceptions} other open exception(s)")

    if metrics["approvals_pending"] > 5:
        score -= 10
        reasons.append(f"{metrics['approvals_pending']} approvals waiting for a person")

    cost_usd = int(metrics["ai_cost_micros"]) / 1_000_000
    limits = (contract or {}).get("service_limits") or {}
    cost_limit = limits.get("ai_cost_usd_per_month")
    if cost_limit is not None and cost_usd > float(cost_limit):
        score -= 30
        reasons.append(f"AI cost ${cost_usd:.2f} is over the ${float(cost_limit):.2f} monthly limit")

    if metrics["failed_calls"] > 0:
        score -= min(10, 5 * int(metrics["failed_calls"]))
        reasons.append(f"{metrics['failed_calls']} failed call(s)")

    last_activity = metrics.get("last_activity")
    if last_activity is not None and (now - last_activity) > timedelta(days=14):
        score -= 10
        reasons.append("No activity in the last 14 days")

    score = max(0, min(100, score))
    if score <= 40:
        status = "critical"
    elif score <= 75:
        status = "needs_attention"
    else:
        status = "healthy"

    if not reasons:
        reasons = ["No open exceptions and nothing waiting for approval"]

    return {"status": status, "score": score, "reasons": reasons}


# ---------------------------------------------------------------------------
# Portfolio
# ---------------------------------------------------------------------------


def _cost_usd(metrics: dict) -> float:
    return round(int(metrics["ai_cost_micros"]) / 1_000_000, 4)


def portfolio(session: Session, organization_id: str, days: int = 30) -> list[dict]:
    """One card per client workspace: metrics, health, cost, fee (if recorded)."""
    now = datetime.now(timezone.utc)
    out: list[dict] = []
    for workspace in _workspaces(session, organization_id):
        metrics = _metrics(session, workspace["id"], days)
        contract = get_contract(session, workspace["id"])
        health = compute_health(workspace, metrics, contract, now=now)
        out.append({
            "workspace_id": str(workspace["id"]),
            "name": workspace["name"],
            "workspace_status": workspace["status"],
            "active_modules": _active_modules(session, workspace["id"]),
            "health": health,
            "invoices_processed": int(metrics["invoices_processed"]),
            "appointments_booked": int(metrics["appointments_booked"]),
            "conversations_handled": int(metrics["conversations_handled"]),
            "approvals_pending": int(metrics["approvals_pending"]),
            "open_exceptions": int(metrics["open_exceptions"]),
            "ai_cost_usd": _cost_usd(metrics),
            "ai_requests": int(metrics["ai_requests"]),
            "monthly_fee": float(contract["monthly_fee"]) if contract and contract["monthly_fee"] is not None else None,
            "currency": contract["currency"] if contract else None,
            "last_activity": metrics["last_activity"],
        })
    return out


def portfolio_summary(session: Session, organization_id: str, days: int = 30) -> dict:
    cards = portfolio(session, organization_id, days)
    by_status = {status: 0 for status in HEALTH_STATUSES}
    for card in cards:
        by_status[card["health"]["status"]] += 1
    return {
        "days": days,
        "clients": len(cards),
        "active_clients": sum(1 for c in cards if c["workspace_status"] == "active"),
        "health": by_status,
        "invoices_processed": sum(c["invoices_processed"] for c in cards),
        "appointments_booked": sum(c["appointments_booked"] for c in cards),
        "conversations_handled": sum(c["conversations_handled"] for c in cards),
        "approvals_pending": sum(c["approvals_pending"] for c in cards),
        "open_exceptions": sum(c["open_exceptions"] for c in cards),
        "ai_cost_usd": round(sum(c["ai_cost_usd"] for c in cards), 4),
        "monthly_fees_recorded": sum(c["monthly_fee"] for c in cards if c["monthly_fee"] is not None),
    }


# ---------------------------------------------------------------------------
# Cross-client exception summary and the client intelligence graph
# ---------------------------------------------------------------------------


def exception_summary(session: Session, organization_id: str, days: int = 30) -> list[dict]:
    rows = session.execute(
        text(
            "select e.category, count(*) as exceptions, count(distinct e.workspace_id) as clients, "
            "       bool_or(e.severity in ('high', 'critical')) as has_high, "
            "       array_agg(distinct w.name) as client_names "
            "from public.exceptions e join public.workspaces w on w.id = e.workspace_id "
            "where w.organization_id = :org and e.status = 'open' "
            "  and e.created_at >= now() - (:days || ' days')::interval "
            "group by e.category order by exceptions desc"
        ),
        {"org": str(organization_id), "days": int(days)},
    ).mappings().all()
    return [{
        "category": r["category"],
        "exceptions": int(r["exceptions"]),
        "clients": int(r["clients"]),
        "has_high_severity": bool(r["has_high"]),
        "client_names": list(r["client_names"]),
    } for r in rows]


def intelligence_graph(session: Session, organization_id: str, days: int = 30) -> dict:
    """Clients as nodes; an edge joins two clients that share an open exception
    category. Only aggregate labels cross the client boundary."""
    cards = portfolio(session, organization_id, days)
    nodes = [{
        "id": c["workspace_id"], "name": c["name"], "health": c["health"]["status"],
        "score": c["health"]["score"], "open_exceptions": c["open_exceptions"],
        "ai_cost_usd": c["ai_cost_usd"], "active_modules": c["active_modules"],
    } for c in cards]

    rows = session.execute(
        text(
            "select e.category, array_agg(distinct e.workspace_id::text) as workspace_ids "
            "from public.exceptions e join public.workspaces w on w.id = e.workspace_id "
            "where w.organization_id = :org and e.status = 'open' "
            "  and e.created_at >= now() - (:days || ' days')::interval "
            "group by e.category"
        ),
        {"org": str(organization_id), "days": int(days)},
    ).mappings().all()

    edges = []
    for row in rows:
        ids = sorted(row["workspace_ids"])
        if len(ids) < 2:
            continue
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                edges.append({"source": ids[i], "target": ids[j], "label": row["category"]})
    return {"nodes": nodes, "edges": edges}


def capture_health_snapshots(session: Session, organization_id: str, days: int = 30) -> int:
    cards = portfolio(session, organization_id, days)
    for card in cards:
        session.execute(
            text(
                "insert into public.client_health_snapshots "
                "(organization_id, workspace_id, status, score, reasons, metrics) "
                "values (:org, :ws, :status, :score, cast(:reasons as jsonb), cast(:metrics as jsonb))"
            ),
            {
                "org": str(organization_id), "ws": card["workspace_id"],
                "status": card["health"]["status"], "score": card["health"]["score"],
                "reasons": json.dumps(card["health"]["reasons"]),
                "metrics": json.dumps({
                    "invoices_processed": card["invoices_processed"],
                    "appointments_booked": card["appointments_booked"],
                    "conversations_handled": card["conversations_handled"],
                    "approvals_pending": card["approvals_pending"],
                    "open_exceptions": card["open_exceptions"],
                    "ai_cost_usd": card["ai_cost_usd"],
                }),
            },
        )
    return len(cards)


def latest_snapshots(session: Session, organization_id: str, limit: int = 50) -> list[dict]:
    rows = session.execute(
        text(
            "select distinct on (workspace_id) workspace_id, captured_at, status, score, reasons "
            "from public.client_health_snapshots where organization_id = :org "
            "order by workspace_id, captured_at desc limit :limit"
        ),
        {"org": str(organization_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# ROI and profitability
# ---------------------------------------------------------------------------


def _workspace(session: Session, workspace_id: str) -> dict:
    row = session.execute(
        text("select id, organization_id, name, status from public.workspaces where id = :ws"),
        {"ws": str(workspace_id)},
    ).mappings().first()
    if row is None:
        raise AgencyNotFound("workspace not found")
    return dict(row)


def roi(session: Session, workspace_id: str, days: int = 30) -> dict:
    """Measured outcomes, and clearly separated estimates."""
    workspace = _workspace(session, workspace_id)
    metrics = _metrics(session, workspace_id, days)
    contract = get_contract(session, workspace_id) or {}
    assumptions = {**DEFAULT_ASSUMPTIONS, **(contract.get("roi_assumptions") or {})}

    attempts = int(metrics["invoices_total"]) + int(metrics["calls"])
    failures = int(metrics["failed_extractions"]) + int(metrics["failed_calls"])
    failure_rate = round(failures / attempts, 4) if attempts else 0.0

    minutes = (
        int(metrics["invoices_processed"]) * int(assumptions["invoice_minutes"])
        + int(metrics["appointments_booked"]) * int(assumptions["appointment_minutes"])
        + int(metrics["conversations_handled"]) * int(assumptions["conversation_minutes"])
    )
    hourly = assumptions.get("hourly_rate")
    cost_saved = round(minutes / 60 * float(hourly), 2) if hourly else None

    return {
        "workspace_id": str(workspace["id"]),
        "workspace_name": workspace["name"],
        "days": days,
        "measured": {
            "invoices_processed": int(metrics["invoices_processed"]),
            "appointments_booked": int(metrics["appointments_booked"]),
            "conversations_handled": int(metrics["conversations_handled"]),
            "tickets_resolved": int(metrics["tickets_resolved"]),
            "approvals_pending": int(metrics["approvals_pending"]),
            "human_interventions": int(metrics["approvals_decided"]),
            "calls": int(metrics["calls"]),
            "failed_calls": int(metrics["failed_calls"]),
            "automation_failure_rate": failure_rate,
            "ai_cost_usd": _cost_usd(metrics),
            "ai_requests": int(metrics["ai_requests"]),
        },
        "estimated": {
            "assumptions": assumptions,
            "estimated_minutes_saved": minutes,
            "estimated_hours_saved": round(minutes / 60, 1),
            "estimated_cost_saved": cost_saved,
            "note": "Estimates are counts x the assumptions above. They are not measured outcomes "
                    "and no revenue is claimed from them.",
        },
    }


def profitability(session: Session, workspace_id: str, days: int = 30) -> dict:
    """Revenue is only the recorded monthly fee; margin is only computed when the
    fee and a USD conversion rate exist. Nothing is invented."""
    workspace = _workspace(session, workspace_id)
    metrics = _metrics(session, workspace_id, days)
    contract = get_contract(session, workspace_id) or {}

    fee = float(contract["monthly_fee"]) if contract.get("monthly_fee") is not None else None
    currency = contract.get("currency") or "INR"
    usd_rate = float(contract["usd_rate"]) if contract.get("usd_rate") is not None else None
    cost_usd = _cost_usd(metrics)

    cost_local = round(cost_usd * usd_rate, 2) if usd_rate else None
    if fee is None:
        margin, note = None, "No monthly fee recorded for this workspace — margin is unknown."
    elif cost_local is None:
        margin, note = None, f"Fee is in {currency} and AI cost is in USD; record a usd_rate to compute the margin."
    else:
        margin, note = round(fee - cost_local, 2), f"monthly fee {fee:.2f} {currency} − AI cost {cost_local:.2f} {currency}"

    return {
        "workspace_id": str(workspace["id"]),
        "workspace_name": workspace["name"],
        "days": days,
        "monthly_fee": fee,
        "currency": currency,
        "ai_cost_usd": cost_usd,
        "ai_cost_local": cost_local,
        "margin": margin,
        "margin_note": note,
        "ai_requests": int(metrics["ai_requests"]),
        "human_interventions": int(metrics["approvals_decided"]),
        "service_limits": contract.get("service_limits") or {},
    }
