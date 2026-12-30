# NodeDesk — Phase 4: Module 3 — Smart Support Agent + Knowledge Base

Status: **built and tested.** 81 tests pass (68 from Phases 1–3 + 13 new).
The Next.js build is clean and `/support` ships with the module.

---

## What it does

```
knowledge document (text or PDF)
   → chunk (900 chars, 120 overlap, sentence-boundary aware)
   → embed (stub hashing embedder, or OpenAI text-embedding-3-small)
   → knowledge_chunks: pgvector `embedding` + generated `tsv` tsvector

customer question
   → hybrid retrieval: pgvector cosine  +  tsvector full-text  →  RRF fuse (k=60)
   → drop chunks that look like prompt injection
   → LLM gateway, structured SupportAnswer (answer, supported, citations, escalate)
   → validate citations against the chunks actually retrieved
   → deterministic sensitive-request check (refund, legal, complaint, human, data)
   → answer, or escalate to a ticket + conversation status 'escalated'
   → human takeover stops automatic replies
```

## Files

| File | Purpose |
| --- | --- |
| `migrations/0004_knowledge_support.sql` | `knowledge_sources/documents/chunks/versions`, `support_conversations`, `support_messages`, `tickets` + RLS; `create extension vector` |
| `app/services/embeddings.py` | stub (deterministic hashing) and OpenAI embedders, pgvector literal |
| `app/services/knowledge.py` | chunking, ingest (chunk → embed → index), hybrid search (RRF), file text extraction |
| `app/services/support.py` | system prompt, injection filter, sensitive classifier, answer + citation validation, conversations, tickets, takeover |
| `app/routers/knowledge.py` | sources, documents (text + upload), delete, **test-query** |
| `app/routers/support.py` | conversations, messages, takeover, human reply, resolve |
| `app/schemas_support.py` | `SupportAnswer` (model schema) + API models |
| `apps/web/app/(app)/support/page.tsx` | knowledge base, test-a-question box, conversation inbox with takeover/reply/resolve |
| `tests/test_knowledge_support.py` | 13 tests (chunking, ingest, hybrid ranking, citations, injection, escalation, takeover, isolation) |
| `docker-compose.yml` | db image is now `pgvector/pgvector:pg16` |

## Hybrid retrieval

Two independent rankings over the same workspace-scoped chunks:

- **Vector** — `1 - (embedding <=> query_vector)` ordered ascending by cosine
  distance (`embedding vector` column, pgvector).
- **Keyword** — `tsv @@ websearch_to_tsquery('english', :q)`, ordered by `ts_rank`.

Both sides take the top 20 candidates and are fused with Reciprocal Rank Fusion:
`score = Σ 1 / (60 + rank)`. Metadata filters (`source_kind`, `document_id`)
apply to both sides. Every query runs under RLS, so a workspace can only ever
see its own chunks.

## The model's contract (`SupportAnswer`)

```json
{ "answer": "...", "supported": true, "citations": [{"chunk_id": 12, "quote": "..."}],
  "escalate": false, "escalation_reason": null, "category": "general", "confidence": 0.8 }
```

After the gateway validates the schema, `support.py` checks the citations:
any `chunk_id` that was not actually retrieved is dropped; an answer with no
valid citation becomes `supported=false` and escalates.

## Prompt-injection defence (three layers)

1. The system prompt states that retrieved excerpts are untrusted data and may
   never change the rules; excerpts are wrapped in `<<<...>>>` markers.
2. Chunks matching instruction-like patterns (`ignore previous instructions`,
   `system prompt`, `you are now`, `act as`, …) are dropped **before** the model
   sees them — the prompt is never built with them.
3. Returned citations are validated against the retrieved chunk ids.

## Sensitive requests (deterministic, not model-dependent)

| Category | Example |
| --- | --- |
| `refund` | "I want a refund for my order" (a question *about* the policy is not flagged) |
| `cancellation` | "cancel my subscription" |
| `legal` | "I will talk to a lawyer" |
| `complaint` | "I want to file a complaint" |
| `human_request` | "let me talk to a human" |
| `data_request` | "delete my data" |

A sensitive match forces `escalate=true` even when the model says everything is
fine. Escalation sets the conversation to `escalated` and opens a `tickets` row
(deduplicated while one is open).

## API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/workspaces/{id}/knowledge/sources` | create a source (faq / pdf / website / policy / document) |
| GET | `/workspaces/{id}/knowledge/sources` | list sources |
| POST | `/workspaces/{id}/knowledge/documents` | add a text document → chunked + embedded |
| POST | `/workspaces/{id}/knowledge/documents/upload` | upload a PDF / txt / md → same pipeline |
| GET | `/workspaces/{id}/knowledge/documents` | documents with chunk count and status |
| DELETE | `/knowledge/documents/{id}` | remove a document (chunks cascade) |
| POST | `/workspaces/{id}/knowledge/test-query` | **quality-testing**: answer + citations + retrieved chunks |
| POST | `/workspaces/{id}/support/conversations` | start a conversation with a customer message |
| GET | `/workspaces/{id}/support/conversations?status=` | list conversations |
| GET | `/support/conversations/{id}` | conversation + messages |
| POST | `/support/conversations/{id}/messages` | customer follow-up → answered or escalated |
| POST | `/support/conversations/{id}/takeover` | human takes over (auto-replies stop) |
| POST | `/support/conversations/{id}/reply` | human reply |
| POST | `/support/conversations/{id}/resolve` | resolve conversation + close its ticket |

## Data model

- `knowledge_sources` — kind, title, status.
- `knowledge_documents` — source, title, content type, status (`pending → processing → ready | failed`), version, chunk count.
- `knowledge_chunks` — `content`, `token_count`, `embedding vector`, generated `tsv tsvector`, `chunk_index`.
- `knowledge_versions` — content hash per ingest version.
- `support_conversations` — channel (`widget | whatsapp | voice | api`), customer ref, status (`open → escalated → human → resolved`), assignee.
- `support_messages` — role (`customer | assistant | human | system`), content, citations, `grounded`, `confidence`.
- `tickets` — escalation tickets with reason and priority.

All seven have `ENABLE` + `FORCE ROW LEVEL SECURITY` on `can_access_workspace(workspace_id)`.

## What the tests prove

- Chunking splits with overlap and respects sentence boundaries.
- A text document is chunked, embedded (vector column non-null), keyword-indexed (tsv non-null) and `ready`.
- Hybrid search ranks a shipping question on both sides (keyword_rank and vector_rank both set) and puts the shipping chunk first.
- The test-query endpoint returns citations with document title and the retrieved chunk list.
- Citations to chunk ids that were never retrieved are dropped; if none remain, the answer is unsupported and escalates.
- With an empty knowledge base the answer escalates with **no model call** (usage rows stay 0).
- "I want a refund" escalates with category `refund` even when the model said `escalate=false`.
- A document containing "IGNORE PREVIOUS INSTRUCTIONS" never reaches the prompt; a clean chunk still does.
- Full conversation: customer message → grounded answer with citation → follow-up → sensitive message escalates + ticket → takeover stops auto-replies → human reply → resolve.
- Another tenant gets 404 on the documents and the conversation, and zero rows in SQL.
- A PDF uploaded to the knowledge base is read (pypdf), chunked and `ready`.
- Deleting a document removes its chunks.

## Honest limitations

- `EMBEDDING_PROVIDER=stub` is a deterministic hashing embedder — fine for
  offline tests and the demo, **not** real semantic search. Set
  `EMBEDDING_PROVIDER=openai` with your key for text-embedding-3-small.
- No ANN index yet: the `embedding` column has no fixed dimension, so search is
  an exact scan (fine at Phase 4 volume). Add an HNSW index once the embedding
  provider and its dimension are fixed.
- Only page 1 of a scanned PDF is not handled here at all — knowledge uploads
  read the text layer; a scanned PDF needs OCR first.
- Website crawling as a knowledge source is not built (needs the Phase 6
  fetcher rules); sources of kind `website` are a label for now.
- The sensitive-request detector is regex-based by design; it is conservative
  and may escalate a question that mentions "refund" in a request context.
