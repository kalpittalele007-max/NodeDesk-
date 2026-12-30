"""Knowledge base: sources, documents, chunks and hybrid retrieval.

Retrieval combines two independent rankings over the same workspace-scoped
chunks — pgvector cosine similarity and PostgreSQL full-text (tsvector) — and
fuses them with Reciprocal Rank Fusion. Metadata filters (source kind,
document) apply to both sides. RLS keeps every query inside one workspace.
"""
from __future__ import annotations

import hashlib
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings
from . import audit, embeddings


class KnowledgeError(Exception):
    pass


class KnowledgeNotFound(KnowledgeError):
    pass


def extract_text_from_file(filename: str, content_type: str, data: bytes) -> str:
    """Text out of an uploaded knowledge file (PDF or plain text/markdown)."""
    import io

    lower = filename.lower()
    if content_type == "application/pdf" or lower.endswith(".pdf"):
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover
            raise KnowledgeError("pypdf is required to read PDFs") from exc
        try:
            reader = PdfReader(io.BytesIO(data))
            return "\n".join((page.extract_text() or "") for page in reader.pages).strip()
        except Exception as exc:
            raise KnowledgeError(f"could not read the PDF: {exc}") from exc
    if content_type.startswith("text/") or lower.endswith((".md", ".txt", ".csv")):
        return data.decode("utf-8", errors="replace").strip()
    raise KnowledgeError(f"unsupported file type for the knowledge base: {content_type or lower}")


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------


def chunk_text(value: str, size: int | None = None, overlap: int | None = None) -> list[str]:
    settings = get_settings()
    size = size or settings.knowledge_chunk_chars
    overlap = overlap or settings.knowledge_chunk_overlap
    cleaned = " ".join(value.split())
    if not cleaned:
        return []

    chunks: list[str] = []
    start = 0
    while start < len(cleaned):
        end = min(len(cleaned), start + size)
        if end < len(cleaned):
            cut = max(cleaned.rfind(". ", start, end), cleaned.rfind("\n", start, end))
            if cut > start + size // 2:
                end = cut + 1
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(cleaned):
            break
        start = max(end - overlap, start + 1)
    return chunks


# ---------------------------------------------------------------------------
# Sources and documents
# ---------------------------------------------------------------------------


def create_source(session: Session, *, organization_id: str, workspace_id: str,
                  kind: str, title: str, created_by: str | None = None) -> dict:
    if kind not in ("faq", "pdf", "website", "policy", "document"):
        raise KnowledgeError(f"unknown source kind {kind!r}")
    source_id = uuid4()
    row = session.execute(
        text("insert into public.knowledge_sources "
             "(id, organization_id, workspace_id, kind, title, created_by) "
             "values (:id, :org, :ws, :kind, :title, :by) returning *"),
        {"id": str(source_id), "org": str(organization_id), "ws": str(workspace_id),
         "kind": kind, "title": title, "by": str(created_by) if created_by else None},
    ).mappings().one()
    audit.write_audit(session, organization_id=organization_id, workspace_id=workspace_id,
                      actor_user_id=created_by, action="knowledge.source_created",
                      entity_type="knowledge_source", entity_id=str(source_id),
                      metadata={"kind": kind, "title": title})
    return dict(row)


def list_sources(session: Session, workspace_id: str) -> list[dict]:
    rows = session.execute(
        text("select * from public.knowledge_sources where workspace_id = :ws order by created_at desc"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def list_documents(session: Session, workspace_id: str) -> list[dict]:
    rows = session.execute(
        text("select id, source_id, title, content_type, status, version, chunk_count, error, created_at "
             "from public.knowledge_documents where workspace_id = :ws order by created_at desc"),
        {"ws": str(workspace_id)},
    ).mappings().all()
    return [dict(r) for r in rows]


def get_document(session: Session, document_id: str) -> dict | None:
    row = session.execute(
        text("select id, source_id, title, content_type, status, version, chunk_count, error, created_at "
             "from public.knowledge_documents where id = :id"),
        {"id": str(document_id)},
    ).mappings().first()
    return dict(row) if row else None


def ingest_document(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    title: str,
    raw_text: str,
    source_id: str | None = None,
    content_type: str = "text/plain",
    storage_key: str | None = None,
    created_by: str | None = None,
) -> dict:
    """Chunk, embed and index one document. Re-ingesting creates a new version."""
    if not raw_text or not raw_text.strip():
        raise KnowledgeError("the document has no text to index")

    document_id = str(uuid4())
    session.execute(
        text("insert into public.knowledge_documents "
             "(id, organization_id, workspace_id, source_id, title, content_type, storage_key, raw_text, status, created_by) "
             "values (:id, :org, :ws, :src, :title, :ct, :key, :raw, 'processing', :by)"),
        {"id": document_id, "org": str(organization_id), "ws": str(workspace_id),
         "src": str(source_id) if source_id else None, "title": title, "ct": content_type,
         "key": storage_key, "raw": raw_text, "by": str(created_by) if created_by else None},
    )

    try:
        chunks = chunk_text(raw_text)
        vectors = embeddings.get_embedder().embed(chunks)
    except Exception as exc:  # embedding provider failure
        session.execute(
            text("update public.knowledge_documents set status = 'failed', error = :err, "
                 "updated_at = now() where id = :id"),
            {"err": str(exc)[:500], "id": document_id},
        )
        raise KnowledgeError(f"could not index the document: {exc}") from exc

    for index, (chunk, vector) in enumerate(zip(chunks, vectors)):
        session.execute(
            text("insert into public.knowledge_chunks "
                 "(organization_id, workspace_id, document_id, source_id, chunk_index, content, "
                 " token_count, embedding) "
                 "values (:org, :ws, :doc, :src, :idx, :content, :tokens, cast(:emb as vector))"),
            {"org": str(organization_id), "ws": str(workspace_id), "doc": document_id,
             "src": str(source_id) if source_id else None, "idx": index, "content": chunk,
             "tokens": len(chunk.split()), "emb": embeddings.vector_literal(vector)},
        )

    content_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    version = int(session.execute(
        text("select coalesce(max(version), 0) + 1 from public.knowledge_versions where document_id = :d"),
        {"d": document_id},
    ).scalar())
    session.execute(
        text("insert into public.knowledge_versions "
             "(document_id, organization_id, workspace_id, version, content_hash, created_by) "
             "values (:doc, :org, :ws, :v, :hash, :by)"),
        {"doc": document_id, "org": str(organization_id), "ws": str(workspace_id),
         "v": version, "hash": content_hash, "by": str(created_by) if created_by else None},
    )
    session.execute(
        text("update public.knowledge_documents set status = 'ready', chunk_count = :n, "
             "version = :v, updated_at = now() where id = :id"),
        {"n": len(chunks), "v": version, "id": document_id},
    )
    audit.write_audit(session, organization_id=organization_id, workspace_id=workspace_id,
                      actor_user_id=created_by, action="knowledge.document_ingested",
                      entity_type="knowledge_document", entity_id=document_id,
                      metadata={"title": title, "chunks": len(chunks), "version": version})

    doc = get_document(session, document_id)
    assert doc is not None
    return doc


def delete_document(session: Session, document_id: str, actor_user_id: str | None = None) -> None:
    doc = session.execute(
        text("select id, organization_id, workspace_id, title from public.knowledge_documents where id = :id"),
        {"id": str(document_id)},
    ).mappings().first()
    if doc is None:
        raise KnowledgeNotFound("document not found")
    session.execute(text("delete from public.knowledge_documents where id = :id"), {"id": str(document_id)})
    audit.write_audit(session, organization_id=doc["organization_id"], workspace_id=doc["workspace_id"],
                      actor_user_id=actor_user_id, action="knowledge.document_deleted",
                      entity_type="knowledge_document", entity_id=str(document_id),
                      metadata={"title": doc["title"]})


# ---------------------------------------------------------------------------
# Hybrid retrieval
# ---------------------------------------------------------------------------


def hybrid_search(
    session: Session,
    *,
    workspace_id: str,
    query: str,
    limit: int | None = None,
    source_kind: str | None = None,
    document_id: str | None = None,
    candidate_pool: int = 20,
) -> list[dict[str, Any]]:
    """Vector + keyword retrieval fused with Reciprocal Rank Fusion (k = 60)."""
    settings = get_settings()
    limit = limit or settings.support_top_k
    query = (query or "").strip()
    if not query:
        return []

    filters = " and c.workspace_id = :ws"
    params: dict[str, Any] = {"ws": str(workspace_id)}
    if source_kind:
        filters += " and s.kind = :kind"
        params["kind"] = source_kind
    if document_id:
        filters += " and c.document_id = :doc"
        params["doc"] = str(document_id)

    query_vector = embeddings.get_embedder().embed([query])[0]

    keyword_rows = session.execute(
        text(
            "select c.id as chunk_id, c.document_id, c.chunk_index, c.content, "
            "       d.title as document_title, s.kind as source_kind, "
            "       ts_rank(c.tsv, websearch_to_tsquery('english', :q)) as rank "
            "from public.knowledge_chunks c "
            "join public.knowledge_documents d on d.id = c.document_id "
            "left join public.knowledge_sources s on s.id = c.source_id "
            f"where c.tsv @@ websearch_to_tsquery('english', :q) {filters} "
            "order by rank desc limit :pool"
        ),
        {**params, "q": query, "pool": candidate_pool},
    ).mappings().all()

    vector_rows = session.execute(
        text(
            "select c.id as chunk_id, c.document_id, c.chunk_index, c.content, "
            "       d.title as document_title, s.kind as source_kind, "
            "       1 - (c.embedding <=> cast(:qvec as vector)) as similarity "
            "from public.knowledge_chunks c "
            "join public.knowledge_documents d on d.id = c.document_id "
            "left join public.knowledge_sources s on s.id = c.source_id "
            f"where c.embedding is not null {filters} "
            "order by c.embedding <=> cast(:qvec as vector) limit :pool"
        ),
        {**params, "qvec": embeddings.vector_literal(query_vector), "pool": candidate_pool},
    ).mappings().all()

    fused: dict[int, dict[str, Any]] = {}

    for rank, row in enumerate(keyword_rows, start=1):
        entry = fused.setdefault(row["chunk_id"], {
            "chunk_id": row["chunk_id"], "document_id": str(row["document_id"]),
            "document_title": row["document_title"], "chunk_index": row["chunk_index"],
            "content": row["content"], "source_kind": row["source_kind"],
            "keyword_rank": None, "vector_rank": None, "similarity": None, "score": 0.0,
        })
        entry["keyword_rank"] = rank
        entry["score"] += 1.0 / (60 + rank)

    for rank, row in enumerate(vector_rows, start=1):
        entry = fused.setdefault(row["chunk_id"], {
            "chunk_id": row["chunk_id"], "document_id": str(row["document_id"]),
            "document_title": row["document_title"], "chunk_index": row["chunk_index"],
            "content": row["content"], "source_kind": row["source_kind"],
            "keyword_rank": None, "vector_rank": None, "similarity": None, "score": 0.0,
        })
        entry["vector_rank"] = rank
        entry["similarity"] = round(float(row["similarity"]), 4)
        entry["score"] += 1.0 / (60 + rank)

    results = sorted(fused.values(), key=lambda r: r["score"], reverse=True)
    for item in results:
        item["score"] = round(item["score"], 5)
    return results[:limit]
