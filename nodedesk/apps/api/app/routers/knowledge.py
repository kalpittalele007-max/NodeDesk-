from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_support import (
    KnowledgeDocumentOut,
    RetrievedChunkOut,
    SourceCreate,
    SourceOut,
    TestQueryIn,
    TestQueryOut,
    TextDocumentIn,
)
from ..services import knowledge as knowledge_service
from ..services import storage, support as support_service

router = APIRouter(tags=["knowledge"])

MAX_UPLOAD_BYTES = 15 * 1024 * 1024


@router.post("/workspaces/{workspace_id}/knowledge/sources", response_model=SourceOut, status_code=201)
def create_source(
    workspace_id: UUID,
    payload: SourceCreate,
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> SourceOut:
    try:
        row = knowledge_service.create_source(
            session, organization_id=str(workspace["organization_id"]),
            workspace_id=str(workspace_id), kind=payload.kind, title=payload.title,
            created_by=str(user.id),
        )
    except knowledge_service.KnowledgeError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return SourceOut(**row)


@router.get("/workspaces/{workspace_id}/knowledge/sources", response_model=list[SourceOut])
def list_sources(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[SourceOut]:
    return [SourceOut(**s) for s in knowledge_service.list_sources(session, str(workspace_id))]


@router.get("/workspaces/{workspace_id}/knowledge/documents", response_model=list[KnowledgeDocumentOut])
def list_documents(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[KnowledgeDocumentOut]:
    return [KnowledgeDocumentOut(**d) for d in knowledge_service.list_documents(session, str(workspace_id))]


@router.post("/workspaces/{workspace_id}/knowledge/documents", response_model=KnowledgeDocumentOut, status_code=201)
def add_text_document(
    workspace_id: UUID,
    payload: TextDocumentIn,
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> KnowledgeDocumentOut:
    try:
        doc = knowledge_service.ingest_document(
            session, organization_id=str(workspace["organization_id"]), workspace_id=str(workspace_id),
            title=payload.title, raw_text=payload.text,
            source_id=str(payload.source_id) if payload.source_id else None,
            created_by=str(user.id),
        )
    except knowledge_service.KnowledgeError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return KnowledgeDocumentOut(**doc)


@router.post("/workspaces/{workspace_id}/knowledge/documents/upload",
             response_model=KnowledgeDocumentOut, status_code=201)
async def upload_document(
    workspace_id: UUID,
    file: UploadFile = File(...),
    title: str = Form(""),
    source_id: str = Form(""),
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> KnowledgeDocumentOut:
    data = await file.read()
    if len(data) == 0:
        raise HTTPException(status_code=422, detail="The uploaded file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File is larger than 15 MB")

    filename = file.filename or "document"
    content_type = (file.content_type or "application/octet-stream").lower()
    try:
        raw_text = knowledge_service.extract_text_from_file(filename, content_type, data)
    except knowledge_service.KnowledgeError as exc:
        raise HTTPException(status_code=415, detail=str(exc))
    if not raw_text.strip():
        raise HTTPException(status_code=422, detail="No text could be read from this file")

    key = storage.make_key(str(workspace["organization_id"]), str(workspace_id), filename)
    storage.get_storage().put(key, data, content_type)

    try:
        doc = knowledge_service.ingest_document(
            session, organization_id=str(workspace["organization_id"]), workspace_id=str(workspace_id),
            title=title.strip() or filename, raw_text=raw_text,
            source_id=source_id or None, content_type=content_type, storage_key=key,
            created_by=str(user.id),
        )
    except knowledge_service.KnowledgeError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return KnowledgeDocumentOut(**doc)


@router.delete("/knowledge/documents/{document_id}", status_code=204)
def delete_document(
    document_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> None:
    try:
        knowledge_service.delete_document(session, str(document_id), str(user.id))
    except knowledge_service.KnowledgeNotFound:
        raise HTTPException(status_code=404, detail="Document not found")


@router.post("/workspaces/{workspace_id}/knowledge/test-query", response_model=TestQueryOut)
def test_query(
    workspace_id: UUID,
    payload: TestQueryIn,
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> TestQueryOut:
    """Quality-testing interface: ask a question before activating the agent."""
    result = support_service.answer_question(
        session,
        organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id),
        question=payload.question,
        top_k=payload.limit,
    )
    return TestQueryOut(
        question=payload.question,
        answer=result["answer"],
        supported=result["supported"],
        escalate=result["escalate"],
        escalation_reason=result["escalation_reason"],
        category=result["category"],
        confidence=result["confidence"],
        citations=result["citations"],
        retrieved=[RetrievedChunkOut(**c) for c in result["retrieved"]],
    )
