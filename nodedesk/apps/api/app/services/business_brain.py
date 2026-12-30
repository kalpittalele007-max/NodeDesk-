"""The Business Brain: one verified fact store per workspace.

Every module reads the same facts. Nothing becomes `verified` on its own — a
human verifies it. A proposal that contradicts a verified fact does not
silently overwrite it: it raises an exception so a person can decide.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from . import exceptions as exceptions_service
from .audit import write_audit


class FactNotFound(Exception):
    pass


def list_facts(session: Session, workspace_id: str, status: str | None = None) -> list[dict]:
    if status:
        rows = session.execute(
            text("select * from public.business_facts where workspace_id = :ws and status = :s "
                 "order by category, key"),
            {"ws": str(workspace_id), "s": status},
        ).mappings().all()
    else:
        rows = session.execute(
            text("select * from public.business_facts where workspace_id = :ws order by category, key"),
            {"ws": str(workspace_id)},
        ).mappings().all()
    return [dict(r) for r in rows]


def get_fact(session: Session, fact_id: str) -> dict:
    row = session.execute(
        text("select * from public.business_facts where id = :id"), {"id": str(fact_id)}
    ).mappings().first()
    if row is None:
        raise FactNotFound("fact not found")
    return dict(row)


def _next_version(session: Session, fact_id: str) -> int:
    return int(session.execute(
        text("select coalesce(max(version), 0) + 1 from public.business_fact_versions where fact_id = :id"),
        {"id": str(fact_id)},
    ).scalar())


def _write_version(session: Session, fact: dict, *, reason: str | None,
                   actor_user_id: str | None) -> None:
    session.execute(
        text(
            "insert into public.business_fact_versions "
            "(fact_id, organization_id, workspace_id, version, value, status, changed_by, change_reason) "
            "values (:fact, :org, :ws, :version, cast(:value as jsonb), :status, :actor, :reason)"
        ),
        {
            "fact": str(fact["id"]),
            "org": str(fact["organization_id"]),
            "ws": str(fact["workspace_id"]),
            "version": _next_version(session, fact["id"]),
            "value": json.dumps(fact["value"]),
            "status": fact["status"],
            "actor": str(actor_user_id) if actor_user_id else None,
            "reason": reason,
        },
    )


def propose_fact(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    key: str,
    value: Any,
    category: str = "general",
    source_type: str = "manual",
    source_ref: str | None = None,
    confidence: float | None = None,
    actor_user_id: str | None = None,
) -> dict:
    """Propose a fact. Returns {"fact": ..., "conflict": bool}."""
    existing = session.execute(
        text("select * from public.business_facts where workspace_id = :ws and key = :key"),
        {"ws": str(workspace_id), "key": key},
    ).mappings().first()

    if existing is None:
        fact = session.execute(
            text(
                "insert into public.business_facts "
                "(organization_id, workspace_id, key, category, value, status, source_type, source_ref, confidence) "
                "values (:org, :ws, :key, :category, cast(:value as jsonb), 'proposed', :source_type, :source_ref, :confidence) "
                "returning *"
            ),
            {
                "org": str(organization_id),
                "ws": str(workspace_id),
                "key": key,
                "category": category,
                "value": json.dumps(value),
                "source_type": source_type,
                "source_ref": source_ref,
                "confidence": confidence,
            },
        ).mappings().one()
        fact = dict(fact)
        _write_version(session, fact, reason="proposed", actor_user_id=actor_user_id)
        write_audit(session, organization_id=organization_id, workspace_id=workspace_id,
                    actor_user_id=actor_user_id, action="business_fact.proposed",
                    entity_type="business_fact", entity_id=fact["id"], metadata={"key": key})
        return {"fact": fact, "conflict": False}

    existing = dict(existing)
    if existing["value"] == value:
        return {"fact": existing, "conflict": False}

    if existing["status"] == "verified":
        # Never overwrite a verified fact silently.
        exceptions_service.raise_exception(
            session,
            organization_id=organization_id,
            workspace_id=workspace_id,
            category="business_fact_conflict",
            title=f"Conflicting value proposed for {key}",
            explanation=(
                f"The verified value of '{key}' is {existing['value']!r}, but a new source proposes "
                f"{value!r}. The verified value was kept until a person decides."
            ),
            severity="medium",
            suggested_resolution="Review the source and either verify the new value or dismiss the proposal.",
            metadata={"key": key, "current_value": existing["value"], "proposed_value": value,
                      "source_type": source_type, "source_ref": source_ref},
        )
        return {"fact": existing, "conflict": True}

    fact = session.execute(
        text(
            "update public.business_facts set value = cast(:value as jsonb), category = :category, "
            "source_type = :source_type, source_ref = :source_ref, confidence = :confidence, "
            "updated_at = now() where id = :id returning *"
        ),
        {
            "value": json.dumps(value),
            "category": category,
            "source_type": source_type,
            "source_ref": source_ref,
            "confidence": confidence,
            "id": existing["id"],
        },
    ).mappings().one()
    fact = dict(fact)
    _write_version(session, fact, reason="proposal updated", actor_user_id=actor_user_id)
    write_audit(session, organization_id=organization_id, workspace_id=workspace_id,
                actor_user_id=actor_user_id, action="business_fact.updated",
                entity_type="business_fact", entity_id=fact["id"], metadata={"key": key})
    return {"fact": fact, "conflict": False}


def verify_fact(session: Session, fact_id: str, actor_user_id: str | None) -> dict:
    fact = get_fact(session, fact_id)
    fact = dict(session.execute(
        text(
            "update public.business_facts "
            "set status = 'verified', verified_by = :actor, verified_at = now(), updated_at = now() "
            "where id = :id returning *"
        ),
        {"actor": str(actor_user_id) if actor_user_id else None, "id": str(fact_id)},
    ).mappings().one())
    _write_version(session, fact, reason="verified", actor_user_id=actor_user_id)
    write_audit(session, organization_id=fact["organization_id"], workspace_id=fact["workspace_id"],
                actor_user_id=actor_user_id, action="business_fact.verified",
                entity_type="business_fact", entity_id=fact_id, metadata={"key": fact["key"]})
    return fact


def list_versions(session: Session, fact_id: str) -> list[dict]:
    rows = session.execute(
        text("select * from public.business_fact_versions where fact_id = :id order by version desc"),
        {"id": str(fact_id)},
    ).mappings().all()
    return [dict(r) for r in rows]
