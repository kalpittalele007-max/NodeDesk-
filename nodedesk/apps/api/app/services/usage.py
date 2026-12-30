from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def record_usage(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str | None,
    kind: str,
    provider: str,
    model: str | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_micros: int = 0,
    currency: str = "USD",
    request_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> int:
    """Append one usage_ledger row. The ledger is append-only for the runtime role."""
    row_id = session.execute(
        text(
            "insert into public.usage_ledger "
            "(organization_id, workspace_id, kind, provider, model, input_tokens, output_tokens, "
            " cost_micros, currency, request_id, metadata) "
            "values (:org, :ws, :kind, :provider, :model, :inp, :out, :cost, :currency, :req, cast(:meta as jsonb)) "
            "returning id"
        ),
        {
            "org": str(organization_id),
            "ws": str(workspace_id) if workspace_id else None,
            "kind": kind,
            "provider": provider,
            "model": model,
            "inp": int(input_tokens),
            "out": int(output_tokens),
            "cost": int(cost_micros),
            "currency": currency,
            "req": request_id,
            "meta": json.dumps(metadata or {}),
        },
    ).scalar()
    return int(row_id)


def workspace_usage(session: Session, workspace_id: str, days: int = 30) -> dict[str, Any]:
    """Totals for one workspace from the ledger (RLS scopes the rows)."""
    row = session.execute(
        text(
            "select coalesce(sum(input_tokens), 0) as input_tokens, "
            "       coalesce(sum(output_tokens), 0) as output_tokens, "
            "       coalesce(sum(cost_micros), 0) as cost_micros, "
            "       count(*) as requests "
            "from public.usage_ledger "
            "where workspace_id = :ws and created_at >= now() - (:days || ' days')::interval"
        ),
        {"ws": str(workspace_id), "days": int(days)},
    ).mappings().one()

    by_model = session.execute(
        text(
            "select provider, model, count(*) as requests, sum(input_tokens) as input_tokens, "
            "       sum(output_tokens) as output_tokens, sum(cost_micros) as cost_micros "
            "from public.usage_ledger "
            "where workspace_id = :ws and created_at >= now() - (:days || ' days')::interval "
            "group by provider, model order by cost_micros desc"
        ),
        {"ws": str(workspace_id), "days": int(days)},
    ).mappings().all()

    return {
        "days": days,
        "input_tokens": int(row["input_tokens"]),
        "output_tokens": int(row["output_tokens"]),
        "cost_micros": int(row["cost_micros"]),
        "cost_usd": round(int(row["cost_micros"]) / 1_000_000, 4),
        "requests": int(row["requests"]),
        "by_model": [dict(r) for r in by_model],
    }


def organization_usage(session: Session, organization_id: str, days: int = 30) -> dict[str, Any]:
    row = session.execute(
        text(
            "select coalesce(sum(input_tokens), 0) as input_tokens, "
            "       coalesce(sum(output_tokens), 0) as output_tokens, "
            "       coalesce(sum(cost_micros), 0) as cost_micros, "
            "       count(*) as requests "
            "from public.usage_ledger "
            "where organization_id = :org and created_at >= now() - (:days || ' days')::interval"
        ),
        {"org": str(organization_id), "days": int(days)},
    ).mappings().one()
    return {
        "days": days,
        "input_tokens": int(row["input_tokens"]),
        "output_tokens": int(row["output_tokens"]),
        "cost_micros": int(row["cost_micros"]),
        "cost_usd": round(int(row["cost_micros"]) / 1_000_000, 4),
        "requests": int(row["requests"]),
    }


def rollup_usage_summaries(session: Session, days: int = 2) -> int:
    """Refresh daily usage_summaries from the ledger.

    Runs through a SECURITY DEFINER function because usage_summaries has no
    write policy for the runtime role: only this rollup writes it.
    """
    return int(session.execute(
        text("select app.rollup_usage_summaries(:days)"), {"days": int(days)}
    ).scalar())
