"""WhatsApp Cloud API integration (official Meta Cloud API only).

No unofficial WhatsApp Web automation is used anywhere. Inbound events are
verified with the raw-body HMAC signature, stored by unique message id, and
answered only inside the 24-hour customer-service window — outside it an
approved template is required.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings


class WhatsAppError(Exception):
    pass


class WhatsAppNotConfigured(WhatsAppError):
    pass


# ---------------------------------------------------------------------------
# Client (Meta Graph API)
# ---------------------------------------------------------------------------


class MetaWhatsAppClient:
    """Thin client for https://graph.facebook.com/{version}/{phone_number_id}/messages."""

    def __init__(self, access_token: str, phone_number_id: str, api_version: str = "v20.0"):
        self.access_token = access_token
        self.phone_number_id = phone_number_id
        self.api_version = api_version

    def _post(self, payload: dict) -> dict:
        import httpx

        url = f"https://graph.facebook.com/{self.api_version}/{self.phone_number_id}/messages"
        resp = httpx.post(
            url,
            headers={"Authorization": f"Bearer {self.access_token}"},
            json={"messaging_product": "whatsapp", **payload},
            timeout=20,
        )
        resp.raise_for_status()
        return resp.json()

    def send_text(self, phone: str, body: str) -> dict:
        return self._post({"to": phone, "type": "text", "text": {"body": body}})

    def send_template(self, phone: str, name: str, language: str = "en",
                      params: list[str] | None = None) -> dict:
        components = []
        if params:
            components.append({
                "type": "body",
                "parameters": [{"type": "text", "text": p} for p in params],
            })
        template: dict[str, Any] = {"name": name, "language": {"code": language}}
        if components:
            template["components"] = components
        return self._post({"to": phone, "type": "template", "template": template})


def get_whatsapp_client() -> MetaWhatsAppClient:
    settings = get_settings()
    if not settings.meta_whatsapp_access_token or not settings.meta_whatsapp_phone_number_id:
        raise WhatsAppNotConfigured(
            "Meta WhatsApp Cloud API is not configured (META_WHATSAPP_ACCESS_TOKEN / META_WHATSAPP_PHONE_NUMBER_ID)"
        )
    return MetaWhatsAppClient(
        settings.meta_whatsapp_access_token,
        settings.meta_whatsapp_phone_number_id,
        settings.meta_whatsapp_api_version,
    )


# ---------------------------------------------------------------------------
# Webhook verification and parsing
# ---------------------------------------------------------------------------


def normalize_phone(value: str | None) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def verify_webhook_challenge(mode: str | None, token: str | None, challenge: str | None) -> str | None:
    """GET /webhooks/whatsapp handshake: return the challenge only for our verify token."""
    settings = get_settings()
    if mode != "subscribe" or not token or not challenge:
        return None
    if not settings.meta_whatsapp_verify_token:
        return None
    if hmac.compare_digest(token, settings.meta_whatsapp_verify_token):
        return challenge
    return None


def verify_signature(raw_body: bytes, signature_header: str | None) -> bool:
    """X-Hub-Signature-256 = 'sha256=' + HMAC-SHA256(app secret, raw body)."""
    settings = get_settings()
    if not settings.meta_whatsapp_app_secret or not signature_header:
        return False
    signature = signature_header.strip()
    if signature.startswith("sha256="):
        signature = signature.split("=", 1)[1]
    expected = hmac.new(settings.meta_whatsapp_app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.lower())


def parse_webhook(payload: dict) -> dict[str, list[dict]]:
    """Pull messages and delivery statuses out of a Meta webhook body."""
    messages: list[dict] = []
    statuses: list[dict] = []

    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            phone_number_id = (value.get("metadata") or {}).get("phone_number_id")
            contacts = {
                c.get("wa_id"): (c.get("profile") or {}).get("name")
                for c in value.get("contacts") or []
            }
            for message in value.get("messages") or []:
                msg_type = message.get("type")
                body = None
                if msg_type == "text":
                    body = (message.get("text") or {}).get("body")
                elif msg_type == "button":
                    body = (message.get("button") or {}).get("text")
                elif msg_type == "interactive":
                    interactive = message.get("interactive") or {}
                    body = ((interactive.get("button_reply") or {}).get("title")
                            or (interactive.get("list_reply") or {}).get("title"))
                messages.append({
                    "phone_number_id": phone_number_id,
                    "wa_message_id": message.get("id"),
                    "from": normalize_phone(message.get("from")),
                    "type": msg_type or "text",
                    "body": body,
                    "name": contacts.get(message.get("from")),
                    "timestamp": message.get("timestamp"),
                })
            for status in value.get("statuses") or []:
                errors = status.get("errors") or []
                statuses.append({
                    "phone_number_id": phone_number_id,
                    "wa_message_id": status.get("id"),
                    "status": status.get("status"),
                    "error": (errors[0].get("title") if errors else None),
                })
    return {"messages": messages, "statuses": statuses}


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def resolve_channel(session: Session, phone_number_id: str | None) -> dict | None:
    """phone_number_id → (organization_id, workspace_id). Definer function; one row."""
    if not phone_number_id:
        return None
    row = session.execute(
        text("select * from app.whatsapp_channel_for_number(:p)"), {"p": phone_number_id}
    ).mappings().first()
    return dict(row) if row else None


def store_inbound(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    phone: str,
    wa_message_id: str | None,
    body: str | None,
    msg_type: str = "text",
    raw: dict | None = None,
) -> int | None:
    """Store an inbound message. Returns the row id, or None if it is a duplicate."""
    row_id = session.execute(
        text(
            "insert into public.whatsapp_messages "
            "(organization_id, workspace_id, wa_message_id, phone, direction, type, body, status, raw) "
            "values (:org, :ws, :wid, :phone, 'inbound', :type, :body, 'received', cast(:raw as jsonb)) "
            "on conflict (wa_message_id) do nothing returning id"
        ),
        {
            "org": str(organization_id), "ws": str(workspace_id), "wid": wa_message_id,
            "phone": phone, "type": msg_type, "body": body, "raw": json.dumps(raw or {}),
        },
    ).scalar()
    if row_id is None:
        return None

    # An inbound message is consent to be messaged (and re-opens the 24h window).
    session.execute(
        text(
            "insert into public.whatsapp_contacts "
            "(organization_id, workspace_id, phone, consent, opted_in_at, last_inbound_at) "
            "values (:org, :ws, :phone, 'opted_in', now(), now()) "
            "on conflict (workspace_id, phone) do update set "
            "  last_inbound_at = now(), updated_at = now(), "
            "  consent = case when whatsapp_contacts.consent = 'opted_out' then 'opted_out' else 'opted_in' end, "
            "  opted_in_at = coalesce(whatsapp_contacts.opted_in_at, now())"
        ),
        {"org": str(organization_id), "ws": str(workspace_id), "phone": phone},
    )
    return int(row_id)


def update_status(session: Session, wa_message_id: str | None, status: str, error: str | None = None) -> None:
    if not wa_message_id:
        return
    session.execute(
        text("update public.whatsapp_messages set status = :s, error = coalesce(:e, error), "
             "status_updated_at = now() where wa_message_id = :id"),
        {"s": status, "e": error, "id": wa_message_id},
    )


def get_contact(session: Session, workspace_id: str, phone: str) -> dict | None:
    row = session.execute(
        text("select * from public.whatsapp_contacts where workspace_id = :ws and phone = :p"),
        {"ws": str(workspace_id), "p": phone},
    ).mappings().first()
    return dict(row) if row else None


def set_consent(session: Session, workspace_id: str, phone: str, consent: str) -> dict:
    if consent not in ("opted_in", "opted_out", "unknown"):
        raise WhatsAppError(f"unknown consent value {consent!r}")
    row = session.execute(
        text(
            "insert into public.whatsapp_contacts (organization_id, workspace_id, phone, consent, "
            "  opted_in_at, opted_out_at) "
            "select w.organization_id, w.id, :p, :c, "
            "  case when :c = 'opted_in' then now() end, case when :c = 'opted_out' then now() end "
            "from public.workspaces w where w.id = :ws "
            "on conflict (workspace_id, phone) do update set consent = excluded.consent, "
            "  opted_in_at = coalesce(excluded.opted_in_at, whatsapp_contacts.opted_in_at), "
            "  opted_out_at = coalesce(excluded.opted_out_at, whatsapp_contacts.opted_out_at), updated_at = now() "
            "returning *"
        ),
        {"ws": str(workspace_id), "p": phone, "c": consent},
    ).mappings().first()
    if row is None:
        raise WhatsAppError("workspace not found")
    return dict(row)


def service_window_open(session: Session, workspace_id: str, phone: str,
                        now: datetime | None = None) -> bool:
    """The 24-hour customer service window: open while the last inbound is recent."""
    settings = get_settings()
    row = session.execute(
        text("select max(created_at) as last_inbound from public.whatsapp_messages "
             "where workspace_id = :ws and phone = :p and direction = 'inbound'"),
        {"ws": str(workspace_id), "p": phone},
    ).mappings().one()
    last_inbound = row["last_inbound"]
    if last_inbound is None:
        return False
    now = now or datetime.now(timezone.utc)
    return now - last_inbound <= timedelta(hours=settings.whatsapp_service_window_hours)


# ---------------------------------------------------------------------------
# Outbound
# ---------------------------------------------------------------------------


def send_outbound(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    phone: str,
    body: str | None = None,
    template_name: str | None = None,
    conversation_id: str | None = None,
    client=None,
) -> dict:
    """Send a WhatsApp message and record it.

    Inside the 24-hour window a free-form text is allowed. Outside it, an
    approved template is required. An opted-out contact is never messaged.
    """
    contact = get_contact(session, workspace_id, phone)
    if contact and contact["consent"] == "opted_out":
        raise WhatsAppError("this contact has opted out of WhatsApp messages")

    window_open = service_window_open(session, workspace_id, phone)
    if body and not window_open and not template_name:
        raise WhatsAppError(
            "outside the 24-hour customer service window: an approved template is required"
        )

    if template_name:
        template = session.execute(
            text("select * from public.whatsapp_templates "
                 "where workspace_id = :ws and name = :n and status = 'approved' limit 1"),
            {"ws": str(workspace_id), "n": template_name},
        ).mappings().first()
        if template is None:
            raise WhatsAppError(f"template {template_name!r} is not approved in this workspace")

    row = session.execute(
        text(
            "insert into public.whatsapp_messages "
            "(organization_id, workspace_id, phone, direction, type, body, template_name, status, conversation_id) "
            "values (:org, :ws, :phone, 'outbound', :type, :body, :template, 'queued', :conv) returning id"
        ),
        {
            "org": str(organization_id), "ws": str(workspace_id), "phone": phone,
            "type": "template" if template_name else "text", "body": body,
            "template": template_name,
            "conv": str(conversation_id) if conversation_id else None,
        },
    ).scalar()

    try:
        sender = client or get_whatsapp_client()
        if template_name:
            result = sender.send_template(phone, template_name)
        else:
            result = sender.send_text(phone, body or "")
        wa_id = (result or {}).get("messages", [{}])[0].get("id")
        session.execute(
            text("update public.whatsapp_messages set status = 'sent', wa_message_id = :wid, "
                 "status_updated_at = now() where id = :id"),
            {"wid": wa_id, "id": row},
        )
    except Exception as exc:
        session.execute(
            text("update public.whatsapp_messages set status = 'failed', error = :err, "
                 "status_updated_at = now() where id = :id"),
            {"err": str(exc)[:500], "id": row},
        )
        raise WhatsAppError(f"could not send the WhatsApp message: {exc}") from exc

    sent = session.execute(
        text("select * from public.whatsapp_messages where id = :id"), {"id": row}
    ).mappings().one()
    return dict(sent)


def list_messages(session: Session, workspace_id: str, phone: str | None = None,
                  limit: int = 100) -> list[dict]:
    if phone:
        rows = session.execute(
            text("select * from public.whatsapp_messages where workspace_id = :ws and phone = :p "
                 "order by created_at desc limit :limit"),
            {"ws": str(workspace_id), "p": phone, "limit": limit},
        ).mappings().all()
    else:
        rows = session.execute(
            text("select * from public.whatsapp_messages where workspace_id = :ws "
                 "order by created_at desc limit :limit"),
            {"ws": str(workspace_id), "limit": limit},
        ).mappings().all()
    return [dict(r) for r in rows]
