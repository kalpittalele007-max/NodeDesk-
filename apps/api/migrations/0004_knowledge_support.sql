-- NodeDesk Phase 4 — Module 3: Smart Support Agent + Knowledge Base
-- knowledge_sources · knowledge_documents · knowledge_chunks (pgvector + tsvector)
-- knowledge_versions · support_conversations · support_messages · tickets
--
-- Applied by the bootstrap/superuser role only (see scripts/migrate.py).

-- pgvector holds the knowledge embeddings. A managed host may need it enabled
-- first (Render: run "create extension vector;" from a psql session) — the
-- error below says so instead of failing with a bare permission error.
do $$
begin
  if not exists (select 1 from pg_extension where extname = 'vector') then
    begin
      create extension vector;
    exception when insufficient_privilege then
      raise exception 'pgvector is missing and this role cannot create it. Run "create extension vector;" as a superuser (Render: psql session), then run the migrations again.';
    end;
  end if;
end $$;

-- ---------------------------------------------------------------------------
-- Knowledge base
-- ---------------------------------------------------------------------------

create table if not exists public.knowledge_sources (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  kind            text not null check (kind in ('faq', 'pdf', 'website', 'policy', 'document')),
  title           text not null,
  status          text not null default 'active' check (status in ('active', 'archived')),
  created_by      uuid references public.users(id),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

create table if not exists public.knowledge_documents (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  source_id       uuid references public.knowledge_sources(id) on delete set null,
  title           text not null,
  content_type    text not null default 'text/plain',
  storage_key     text,
  raw_text        text,
  status          text not null default 'pending' check (status in ('pending', 'processing', 'ready', 'failed')),
  version         integer not null default 1,
  chunk_count     integer not null default 0,
  error           text,
  created_by      uuid references public.users(id),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

-- One row per chunk. `embedding` is an unconstrained pgvector column (the
-- embedding provider decides the dimension); `tsv` is the keyword index.
create table if not exists public.knowledge_chunks (
  id              bigserial primary key,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  document_id     uuid not null references public.knowledge_documents(id) on delete cascade,
  source_id       uuid references public.knowledge_sources(id) on delete set null,
  chunk_index     integer not null,
  content         text not null,
  token_count     integer not null default 0,
  embedding       vector,
  tsv             tsvector generated always as (to_tsvector('english', content)) stored,
  metadata        jsonb not null default '{}'::jsonb,
  created_at      timestamptz not null default now(),
  unique (document_id, chunk_index)
);

create table if not exists public.knowledge_versions (
  id              bigserial primary key,
  document_id     uuid not null references public.knowledge_documents(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  version         integer not null,
  content_hash    text not null,
  note            text,
  created_by      uuid references public.users(id),
  created_at      timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Support conversations, messages and escalation tickets
-- ---------------------------------------------------------------------------

create table if not exists public.support_conversations (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  channel         text not null default 'widget' check (channel in ('widget', 'whatsapp', 'voice', 'api')),
  customer_ref    text,
  subject         text,
  status          text not null default 'open' check (status in ('open', 'escalated', 'human', 'resolved')),
  assigned_to     uuid references public.users(id),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

create table if not exists public.support_messages (
  id              bigserial primary key,
  conversation_id uuid not null references public.support_conversations(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  role            text not null check (role in ('customer', 'assistant', 'human', 'system')),
  content         text not null,
  citations       jsonb not null default '[]'::jsonb,
  grounded        boolean,
  confidence      numeric(4, 3),
  created_at      timestamptz not null default now()
);

create table if not exists public.tickets (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  conversation_id uuid references public.support_conversations(id) on delete set null,
  subject         text not null,
  reason          text,
  priority        text not null default 'normal' check (priority in ('low', 'normal', 'high', 'urgent')),
  status          text not null default 'open' check (status in ('open', 'in_progress', 'resolved', 'closed')),
  created_at      timestamptz not null default now(),
  resolved_at     timestamptz
);

-- ---------------------------------------------------------------------------
-- Indexes
-- ---------------------------------------------------------------------------

create index if not exists knowledge_sources_workspace_idx on public.knowledge_sources (workspace_id, status);
create index if not exists knowledge_documents_workspace_idx on public.knowledge_documents (workspace_id, created_at desc);
create index if not exists knowledge_chunks_document_idx on public.knowledge_chunks (document_id, chunk_index);
create index if not exists knowledge_chunks_workspace_idx on public.knowledge_chunks (workspace_id);
create index if not exists knowledge_chunks_tsv_idx on public.knowledge_chunks using gin (tsv);
create index if not exists knowledge_versions_document_idx on public.knowledge_versions (document_id, version desc);
create index if not exists support_conversations_workspace_idx on public.support_conversations (workspace_id, status, created_at desc);
create index if not exists support_messages_conversation_idx on public.support_messages (conversation_id, id);
create index if not exists tickets_workspace_status_idx on public.tickets (workspace_id, status);

-- ---------------------------------------------------------------------------
-- Row Level Security
-- ---------------------------------------------------------------------------

alter table public.knowledge_sources      enable row level security;
alter table public.knowledge_sources      force  row level security;
alter table public.knowledge_documents    enable row level security;
alter table public.knowledge_documents    force  row level security;
alter table public.knowledge_chunks       enable row level security;
alter table public.knowledge_chunks       force  row level security;
alter table public.knowledge_versions     enable row level security;
alter table public.knowledge_versions     force  row level security;
alter table public.support_conversations  enable row level security;
alter table public.support_conversations  force  row level security;
alter table public.support_messages       enable row level security;
alter table public.support_messages       force  row level security;
alter table public.tickets                enable row level security;
alter table public.tickets                force  row level security;

create policy knowledge_sources_select on public.knowledge_sources
  for select using (app.can_access_workspace(workspace_id));
create policy knowledge_sources_insert on public.knowledge_sources
  for insert with check (app.can_access_workspace(workspace_id));
create policy knowledge_sources_update on public.knowledge_sources
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

create policy knowledge_documents_select on public.knowledge_documents
  for select using (app.can_access_workspace(workspace_id));
create policy knowledge_documents_insert on public.knowledge_documents
  for insert with check (app.can_access_workspace(workspace_id));
create policy knowledge_documents_update on public.knowledge_documents
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));
create policy knowledge_documents_delete on public.knowledge_documents
  for delete using (app.can_access_workspace(workspace_id));

create policy knowledge_chunks_select on public.knowledge_chunks
  for select using (app.can_access_workspace(workspace_id));
create policy knowledge_chunks_insert on public.knowledge_chunks
  for insert with check (app.can_access_workspace(workspace_id));
create policy knowledge_chunks_delete on public.knowledge_chunks
  for delete using (app.can_access_workspace(workspace_id));

create policy knowledge_versions_select on public.knowledge_versions
  for select using (app.can_access_workspace(workspace_id));
create policy knowledge_versions_insert on public.knowledge_versions
  for insert with check (app.can_access_workspace(workspace_id));

create policy support_conversations_select on public.support_conversations
  for select using (app.can_access_workspace(workspace_id));
create policy support_conversations_insert on public.support_conversations
  for insert with check (app.can_access_workspace(workspace_id));
create policy support_conversations_update on public.support_conversations
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

create policy support_messages_select on public.support_messages
  for select using (app.can_access_workspace(workspace_id));
create policy support_messages_insert on public.support_messages
  for insert with check (app.can_access_workspace(workspace_id));

create policy tickets_select on public.tickets
  for select using (app.can_access_workspace(workspace_id));
create policy tickets_insert on public.tickets
  for insert with check (app.can_access_workspace(workspace_id));
create policy tickets_update on public.tickets
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

-- ---------------------------------------------------------------------------
-- Ownership and grants
-- ---------------------------------------------------------------------------

alter table public.knowledge_sources      owner to nodedesk_owner;
alter table public.knowledge_documents    owner to nodedesk_owner;
alter table public.knowledge_chunks       owner to nodedesk_owner;
alter table public.knowledge_versions     owner to nodedesk_owner;
alter table public.support_conversations  owner to nodedesk_owner;
alter table public.support_messages       owner to nodedesk_owner;
alter table public.tickets                owner to nodedesk_owner;

alter sequence public.knowledge_chunks_id_seq     owner to nodedesk_owner;
alter sequence public.knowledge_versions_id_seq   owner to nodedesk_owner;
alter sequence public.support_messages_id_seq     owner to nodedesk_owner;

grant select, insert, update, delete on
  public.knowledge_sources, public.knowledge_documents, public.knowledge_chunks,
  public.knowledge_versions, public.support_conversations, public.support_messages,
  public.tickets
  to nodedesk_app;

grant usage, select on all sequences in schema public to nodedesk_app;
grant usage, select on all sequences in schema public to nodedesk_definer;
