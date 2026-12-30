"""Phase 11 — compliance close-out.

Tables the master prompt names that were not yet created, with the API they
need: contacts, customers, scheduled jobs, performance metrics, integration
connections, encrypted credentials, data-retention policies — plus the unified
inbox that joins the support and lead conversations into one list.

Credentials are encrypted at rest with Fernet; the API never returns the
ciphertext or the plaintext, only metadata.
"""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings
from . import audit

INTEGRATION_PROVIDERS = ["openai", "anthropic", "whatsapp", "livekit", "s3", "google_drive", "razorpay", "stripe"]
RETENTION_ENTITIES = ["documents", "support_messages", "lead_messages", "call_transcripts", "audit_logs", "invoices"]
CREDENTIAL_KEY_VERSION = 1


class ComplianceError(Exception):
    pass


class ComplianceNotFound(ComplianceError):
    pass


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------


def list_roles(session: Session) -> list[dict]:
    rows = session.execute(text("select * from public.roles order by scope, key")).mappings().all()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Contacts and customers
# ---------------------------------------------------------------------------


def list_contacts(session: Session, workspace_id: str, limit: int = 200) -> list[dict]:
    rows = session.execute(
        text("select * from public.contacts where workspace_id = :ws order by created_at desc limit :limit"),
        {"ws": str(workspace_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


def create_contact(session: Session, *, organization_id: str, workspace_id: str, name: str,
                   email: str | None = None, phone: str | None = None, company: str | None = None,
                   source: str = "manual", tags: list[str] | None = None) -> dict:
    row = session.execute(
        text(
            "insert into public.contacts (organization_id, workspace_id, name, email, phone, company, source, tags) "
            "values (:org, :ws, :name, :email, :phone, :company, :source, cast(:tags as jsonb)) returning *"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "name": name, "email": email, "phone": phone,
         "company": company, "source": source, "tags": json.dumps(tags or [])},
    ).mappings().one()
    return dict(row)


def list_customers(session: Session, workspace_id: str, limit: int = 200) -> list[dict]:
    rows = session.execute(
        text("select * from public.customers where workspace_id = :ws order by created_at desc limit :limit"),
        {"ws": str(workspace_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


def create_customer(session: Session, *, organization_id: str, workspace_id: str, name: str,
                    email: str | None = None, phone: str | None = None, company: str | None = None,
                    notes: str | None = None) -> dict:
    row = session.execute(
        text(
            "insert into public.customers (organization_id, workspace_id, name, email, phone, company, notes) "
            "values (:org, :ws, :name, :email, :phone, :company, :notes) returning *"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "name": name, "email": email,
         "phone": phone, "company": company, "notes": notes},
    ).mappings().one()
    return dict(row)


# ---------------------------------------------------------------------------
# Scheduled jobs
# ---------------------------------------------------------------------------


def list_jobs(session: Session, workspace_id: str) -> list[dict]:
    rows = session.execute(
        text("select * from public.scheduled_jobs where workspace_id = :ws order by created_at desc"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def create_job(session: Session, *, organization_id: str, workspace_id: str, name: str, schedule: str,
               workflow_id: str | None = None, interval_minutes: int | None = None) -> dict:
    next_run = None
    if interval_minutes:
        next_run = datetime.now(timezone.utc) + timedelta(minutes=int(interval_minutes))
    row = session.execute(
        text(
            "insert into public.scheduled_jobs "
            "(organization_id, workspace_id, workflow_id, name, schedule, interval_minutes, next_run_at) "
            "values (:org, :ws, :wf, :name, :schedule, :interval, :next) returning *"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "wf": workflow_id, "name": name,
         "schedule": schedule, "interval": interval_minutes, "next": next_run},
    ).mappings().one()
    return dict(row)


def set_job_enabled(session: Session, job_id: str, enabled: bool) -> dict:
    row = session.execute(
        text("update public.scheduled_jobs set enabled = :e, updated_at = now() where id = :id returning *"),
        {"e": bool(enabled), "id": str(job_id)},
    ).mappings().first()
    if row is None:
        raise ComplianceNotFound("scheduled job not found")
    return dict(row)


# ---------------------------------------------------------------------------
# Performance metrics
# ---------------------------------------------------------------------------


def list_metrics(session: Session, workspace_id: str, limit: int = 200) -> list[dict]:
    rows = session.execute(
        text("select * from public.performance_metrics where workspace_id = :ws "
             "order by metric_date desc, metric_key limit :limit"),
        {"ws": str(workspace_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


def record_metric(session: Session, *, organization_id: str, workspace_id: str, metric_key: str,
                  value: float, metric_date: str | None = None) -> dict:
    row = session.execute(
        text(
            "insert into public.performance_metrics (organization_id, workspace_id, metric_key, metric_date, value) "
            "values (:org, :ws, :key, coalesce(cast(:d as date), current_date), :value) "
            "on conflict (workspace_id, metric_key, metric_date) do update set value = excluded.value "
            "returning *"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "key": metric_key,
         "d": metric_date, "value": value},
    ).mappings().one()
    return dict(row)


# ---------------------------------------------------------------------------
# Integrations and encrypted credentials
# ---------------------------------------------------------------------------


def list_integrations(session: Session, workspace_id: str) -> list[dict]:
    rows = session.execute(
        text("select * from public.integration_connections where workspace_id = :ws order by provider"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def upsert_integration(session: Session, *, organization_id: str, workspace_id: str, provider: str,
                       status: str = "configured", display_name: str | None = None,
                       config: dict | None = None) -> dict:
    if provider not in INTEGRATION_PROVIDERS:
        raise ComplianceError(f"unknown provider {provider!r}")
    if status not in ("not_connected", "configured", "connected", "error"):
        raise ComplianceError(f"unknown status {status!r}")
    row = session.execute(
        text(
            "insert into public.integration_connections "
            "(organization_id, workspace_id, provider, display_name, status, config, last_checked_at, updated_at) "
            "values (:org, :ws, :provider, :name, :status, cast(:config as jsonb), now(), now()) "
            "on conflict (workspace_id, provider) do update set display_name = excluded.display_name, "
            "  status = excluded.status, config = excluded.config, last_checked_at = now(), updated_at = now() "
            "returning *"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "provider": provider,
         "name": display_name, "status": status, "config": json.dumps(config or {})},
    ).mappings().one()
    return dict(row)


def _fernet():
    from cryptography.fernet import Fernet

    settings = get_settings()
    material = settings.credential_key or settings.jwt_secret
    key = base64.urlsafe_b64encode(hashlib.sha256(material.encode("utf-8")).digest())
    return Fernet(key)


def store_credential(session: Session, *, organization_id: str, workspace_id: str, name: str,
                     secret: str, connection_id: str | None = None) -> dict:
    """Encrypt the secret with Fernet; only the ciphertext is stored."""
    token = _fernet().encrypt(secret.encode("utf-8")).decode("ascii")
    row = session.execute(
        text(
            "insert into public.encrypted_credentials "
            "(organization_id, workspace_id, connection_id, name, ciphertext, key_version) "
            "values (:org, :ws, :conn, :name, :cipher, :ver) returning id, connection_id, name, key_version, created_at"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "conn": connection_id, "name": name,
         "cipher": token, "ver": CREDENTIAL_KEY_VERSION},
    ).mappings().one()
    audit.write_audit(
        session, organization_id=str(organization_id), workspace_id=str(workspace_id),
        action="credential.stored", entity_type="encrypted_credential", entity_id=str(row["id"]),
        metadata={"name": name},
    )
    return dict(row)


def list_credential_metadata(session: Session, workspace_id: str) -> list[dict]:
    """Never returns the ciphertext — only who/what/when."""
    rows = session.execute(
        text("select id, connection_id, name, key_version, created_at from public.encrypted_credentials "
             "where workspace_id = :ws order by created_at desc"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def decrypt_credential(session: Session, credential_id: str) -> str:
    """Server-side only: used by integration code, never exposed by the API."""
    row = session.execute(
        text("select ciphertext from public.encrypted_credentials where id = :id"), {"id": str(credential_id)}
    ).mappings().first()
    if row is None:
        raise ComplianceNotFound("credential not found")
    return _fernet().decrypt(row["ciphertext"].encode("ascii")).decode("utf-8")


# ---------------------------------------------------------------------------
# Data-retention policies
# ---------------------------------------------------------------------------


def list_retention(session: Session, workspace_id: str) -> list[dict]:
    rows = session.execute(
        text("select * from public.data_retention_policies where workspace_id = :ws order by entity"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def upsert_retention(session: Session, *, organization_id: str, workspace_id: str, entity: str,
                     retention_days: int, action: str = "delete", enabled: bool = True) -> dict:
    if entity not in RETENTION_ENTITIES:
        raise ComplianceError(f"unknown retention entity {entity!r}")
    row = session.execute(
        text(
            "insert into public.data_retention_policies "
            "(organization_id, workspace_id, entity, retention_days, action, enabled, updated_at) "
            "values (:org, :ws, :entity, :days, :action, :enabled, now()) "
            "on conflict (workspace_id, entity) do update set retention_days = excluded.retention_days, "
            "  action = excluded.action, enabled = excluded.enabled, updated_at = now() returning *"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "entity": entity, "days": int(retention_days),
         "action": action, "enabled": bool(enabled)},
    ).mappings().one()
    return dict(row)


# ---------------------------------------------------------------------------
# Unified inbox
# ---------------------------------------------------------------------------


def unified_inbox(session: Session, workspace_id: str, limit: int = 50) -> list[dict]:
    """Support and lead conversations in one list, newest activity first."""
    rows = session.execute(
        text(
            "select 'support' as kind, c.id, c.channel, c.status, c.subject, c.updated_at, "
            "  (select content from public.support_messages m where m.conversation_id = c.id order by m.id desc limit 1) as last_message, "
            "  (select role from public.support_messages m where m.conversation_id = c.id order by m.id desc limit 1) as last_role "
            "from public.support_conversations c where c.workspace_id = :ws "
            "union all "
            "select 'lead' as kind, c.id, c.channel, c.status, null as subject, c.updated_at, "
            "  (select content from public.lead_messages m where m.conversation_id = c.id order by m.id desc limit 1) as last_message, "
            "  (select role from public.lead_messages m where m.conversation_id = c.id order by m.id desc limit 1) as last_role "
            "from public.lead_conversations c where c.workspace_id = :ws "
            "order by updated_at desc limit :limit"
        ),
        {"ws": str(workspace_id), "limit": limit},
    ).mappings().all()
    return [dict(r) for r in rows]
