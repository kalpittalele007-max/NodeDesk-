from __future__ import annotations

import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_whatsapp import (
    ChannelIn,
    ChannelOut,
    ConsentIn,
    ContactOut,
    SendIn,
    SendOut,
    TemplateIn,
    TemplateOut,
    WhatsAppMessageOut,
)
from ..services import leads as leads_service
from ..services import outbox, whatsapp
from ..db import set_system_context

router = APIRouter(tags=["whatsapp"])


# ---------------------------------------------------------------------------
# Meta webhook: GET verification + POST events
# ---------------------------------------------------------------------------


@router.get("/webhooks/whatsapp", response_class=PlainTextResponse)
def verify_webhook(
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> PlainTextResponse:
    """Meta's verification handshake: echo the challenge for our verify token."""
    challenge = whatsapp.verify_webhook_challenge(hub_mode, hub_verify_token, hub_challenge)
    if challenge is None:
        raise HTTPException(status_code=403, detail="Verification failed")
    return PlainTextResponse(challenge)


@router.post("/webhooks/whatsapp")
async def receive_webhook(request: Request, session: Session = Depends(get_session)) -> dict:
    """Inbound WhatsApp events.

    Order: verify the raw-body HMAC signature → parse → resolve the phone number
    to ONE workspace → store the message by unique id (duplicates ignored) →
    run the lead flow → reply inside the 24h window. The event is also recorded
    in the outbox so a worker can replay it.
    """
    raw = await request.body()
    if not whatsapp.verify_signature(raw, request.headers.get("x-hub-signature-256")):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except Exception:
        raise HTTPException(status_code=400, detail="Body is not valid JSON")

    parsed = whatsapp.parse_webhook(payload)
    processed = duplicates = statuses = 0
    errors: list[str] = []

    for message in parsed["messages"]:
        channel = whatsapp.resolve_channel(session, message.get("phone_number_id"))
        if channel is None:
            errors.append(f"no active channel for phone_number_id {message.get('phone_number_id')}")
            continue

        set_system_context(session, workspace_id=str(channel["workspace_id"]))
        org_id, ws_id = str(channel["organization_id"]), str(channel["workspace_id"])

        row_id = whatsapp.store_inbound(
            session,
            organization_id=org_id, workspace_id=ws_id, phone=message["from"],
            wa_message_id=message.get("wa_message_id"), body=message.get("body"),
            msg_type=message.get("type") or "text", raw=message,
        )
        if row_id is None:
            duplicates += 1
            continue

        outbox.enqueue(
            session, event_type="whatsapp.message.received", organization_id=org_id,
            workspace_id=ws_id, payload={"wa_message_id": message.get("wa_message_id")},
            dedupe_key=f"wa:{message.get('wa_message_id')}",
        )

        try:
            result = leads_service.handle_lead_message(
                session, organization_id=org_id, workspace_id=ws_id,
                content=message.get("body") or "[non-text message]",
                channel="whatsapp", phone=message["from"], name=message.get("name"),
            )
        except Exception as exc:  # never fail the webhook on a processing error
            errors.append(f"processing failed: {exc}")
            continue

        try:
            whatsapp.send_outbound(
                session, organization_id=org_id, workspace_id=ws_id,
                phone=message["from"], body=result["reply"],
                conversation_id=str(result["conversation"]["id"]),
            )
        except whatsapp.WhatsAppError as exc:
            errors.append(str(exc))

        processed += 1

    for status in parsed["statuses"]:
        channel = whatsapp.resolve_channel(session, status.get("phone_number_id"))
        if channel is None:
            continue
        set_system_context(session, workspace_id=str(channel["workspace_id"]))
        whatsapp.update_status(session, status.get("wa_message_id"), status.get("status") or "failed",
                               status.get("error"))
        statuses += 1

    return {"status": "ok", "processed": processed, "duplicates": duplicates,
            "statuses": statuses, "errors": errors}


# ---------------------------------------------------------------------------
# Workspace-side WhatsApp administration
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/whatsapp/channels", response_model=list[ChannelOut])
def list_channels(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[ChannelOut]:
    rows = session.execute(
        text("select * from public.whatsapp_channels where workspace_id = :ws order by created_at"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [ChannelOut(**dict(r)) for r in rows]


@router.post("/workspaces/{workspace_id}/whatsapp/channels", response_model=ChannelOut, status_code=201)
def create_channel(
    workspace_id: UUID,
    payload: ChannelIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> ChannelOut:
    row = session.execute(
        text("insert into public.whatsapp_channels (organization_id, workspace_id, phone_number_id, display_number) "
             "values (:org, :ws, :pnid, :num) returning *"),
        {"org": str(workspace["organization_id"]), "ws": str(workspace_id),
         "pnid": payload.phone_number_id, "num": payload.display_number},
    ).mappings().one()
    return ChannelOut(**row)


@router.get("/workspaces/{workspace_id}/whatsapp/messages", response_model=list[WhatsAppMessageOut])
def list_messages(
    workspace_id: UUID,
    phone: str | None = Query(default=None),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[WhatsAppMessageOut]:
    return [WhatsAppMessageOut(**m) for m in whatsapp.list_messages(session, str(workspace_id), phone)]


@router.get("/workspaces/{workspace_id}/whatsapp/contacts", response_model=list[ContactOut])
def list_contacts(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[ContactOut]:
    rows = session.execute(
        text("select * from public.whatsapp_contacts where workspace_id = :ws order by created_at desc limit 200"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [ContactOut(**dict(r)) for r in rows]


@router.post("/workspaces/{workspace_id}/whatsapp/contacts/{phone}/consent", response_model=ContactOut)
def set_consent(
    workspace_id: UUID,
    phone: str,
    payload: ConsentIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> ContactOut:
    try:
        row = whatsapp.set_consent(session, str(workspace_id), whatsapp.normalize_phone(phone), payload.consent)
    except whatsapp.WhatsAppError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return ContactOut(**row)


@router.get("/workspaces/{workspace_id}/whatsapp/templates", response_model=list[TemplateOut])
def list_templates(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[TemplateOut]:
    rows = session.execute(
        text("select * from public.whatsapp_templates where workspace_id = :ws order by created_at"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [TemplateOut(**dict(r)) for r in rows]


@router.post("/workspaces/{workspace_id}/whatsapp/templates", response_model=TemplateOut, status_code=201)
def create_template(
    workspace_id: UUID,
    payload: TemplateIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> TemplateOut:
    row = session.execute(
        text("insert into public.whatsapp_templates "
             "(organization_id, workspace_id, name, language, category, body, status) "
             "values (:org, :ws, :name, :lang, :cat, :body, :status) "
             "on conflict (workspace_id, name, language) do update set body = excluded.body, "
             "  status = excluded.status, category = excluded.category returning *"),
        {"org": str(workspace["organization_id"]), "ws": str(workspace_id), "name": payload.name,
         "lang": payload.language, "cat": payload.category, "body": payload.body, "status": payload.status},
    ).mappings().one()
    return TemplateOut(**row)


@router.post("/workspaces/{workspace_id}/whatsapp/send", response_model=SendOut, status_code=201)
def send_message(
    workspace_id: UUID,
    payload: SendIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> SendOut:
    try:
        row = whatsapp.send_outbound(
            session,
            organization_id=str(workspace["organization_id"]),
            workspace_id=str(workspace_id),
            phone=whatsapp.normalize_phone(payload.phone),
            body=payload.body,
            template_name=payload.template_name,
            conversation_id=str(payload.conversation_id) if payload.conversation_id else None,
        )
    except whatsapp.WhatsAppError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return SendOut(**row)
