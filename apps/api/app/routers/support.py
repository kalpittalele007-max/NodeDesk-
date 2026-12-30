from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_support import (
    ConversationCreate,
    ConversationDetailOut,
    ConversationOut,
    ConversationReplyOut,
    MessageIn,
    MessageOut,
)
from ..services import support as support_service

router = APIRouter(tags=["support"])


def _detail(session: Session, conversation: dict) -> ConversationDetailOut:
    messages = support_service.list_messages(session, str(conversation["id"]))
    return ConversationDetailOut(**conversation, messages=[MessageOut(**m) for m in messages])


@router.post("/workspaces/{workspace_id}/support/conversations",
             response_model=ConversationDetailOut, status_code=201)
def start_conversation(
    workspace_id: UUID,
    payload: ConversationCreate,
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> ConversationDetailOut:
    from ..services import commercial

    try:
        commercial.check_conversation_limit(session, str(workspace_id))
    except commercial.UsageLimitExceeded as exc:
        raise HTTPException(status_code=402, detail=str(exc))

    conversation = support_service.create_conversation(
        session,
        organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id),
        channel=payload.channel if payload.channel in ("widget", "whatsapp", "voice", "api") else "widget",
        customer_ref=payload.customer_ref,
        subject=payload.subject,
    )
    try:
        support_service.handle_customer_message(
            session, conversation_id=str(conversation["id"]), content=payload.message
        )
    except support_service.SupportNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    fresh = support_service.get_conversation(session, str(conversation["id"]))
    assert fresh is not None
    return _detail(session, fresh)


@router.get("/workspaces/{workspace_id}/support/conversations", response_model=list[ConversationOut])
def list_conversations(
    workspace_id: UUID,
    status: str | None = Query(default=None),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[ConversationOut]:
    return [ConversationOut(**c) for c in support_service.list_conversations(session, str(workspace_id), status)]


@router.get("/support/conversations/{conversation_id}", response_model=ConversationDetailOut)
def get_conversation(
    conversation_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ConversationDetailOut:
    conversation = support_service.get_conversation(session, str(conversation_id))
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return _detail(session, conversation)


@router.post("/support/conversations/{conversation_id}/messages", response_model=ConversationReplyOut)
def post_message(
    conversation_id: UUID,
    payload: MessageIn,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ConversationReplyOut:
    try:
        result = support_service.handle_customer_message(
            session, conversation_id=str(conversation_id), content=payload.message
        )
    except support_service.SupportNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conversation = result["conversation"]
    return ConversationReplyOut(
        conversation=ConversationOut(**conversation),
        messages=[MessageOut(**m) for m in support_service.list_messages(session, str(conversation_id))],
    )


@router.post("/support/conversations/{conversation_id}/takeover", response_model=ConversationOut)
def takeover(
    conversation_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ConversationOut:
    try:
        conversation = support_service.takeover(session, str(conversation_id), str(user.id))
    except support_service.SupportNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return ConversationOut(**conversation)


@router.post("/support/conversations/{conversation_id}/reply", response_model=MessageOut)
def human_reply(
    conversation_id: UUID,
    payload: MessageIn,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> MessageOut:
    try:
        message = support_service.add_human_reply(session, str(conversation_id), str(user.id), payload.message)
    except support_service.SupportNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return MessageOut(**message)


@router.post("/support/conversations/{conversation_id}/resolve", response_model=ConversationOut)
def resolve(
    conversation_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ConversationOut:
    try:
        conversation = support_service.resolve(session, str(conversation_id), str(user.id))
    except support_service.SupportNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return ConversationOut(**conversation)
