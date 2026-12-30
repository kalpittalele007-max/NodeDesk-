-- NodeDesk Phase 7 — Module 5: AI Voice Receptionist
-- voice_settings · call_logs · call_transcripts
--
-- Applied by the bootstrap/superuser role only (see scripts/migrate.py).

create table if not exists public.voice_settings (
  workspace_id          uuid primary key references public.workspaces(id) on delete cascade,
  organization_id       uuid not null references public.organizations(id) on delete cascade,
  enabled               boolean not null default false,
  greeting              text not null default 'Hello, thank you for calling. How can I help you today?',
  voice                 text not null default 'anushka',
  language              text not null default 'en-IN',
  recording_disclosure  text not null default 'This call may be recorded for quality and training.',
  require_consent       boolean not null default true,
  transfer_number       text,
  max_call_seconds      integer not null default 600 check (max_call_seconds between 30 and 3600),
  updated_at            timestamptz not null default now()
);

create table if not exists public.call_logs (
  id                   uuid primary key default gen_random_uuid(),
  organization_id      uuid not null references public.organizations(id) on delete cascade,
  workspace_id         uuid not null references public.workspaces(id) on delete cascade,
  provider             text not null default 'livekit',
  provider_call_id     text,
  direction            text not null default 'inbound' check (direction in ('inbound', 'outbound')),
  from_number          text,
  to_number            text,
  started_at           timestamptz not null default now(),
  ended_at             timestamptz,
  duration_seconds     integer,
  outcome              text not null default 'in_progress'
                       check (outcome in ('in_progress', 'answered', 'booked', 'handoff', 'missed', 'failed', 'consent_declined')),
  consent              text not null default 'pending'
                       check (consent in ('pending', 'granted', 'declined', 'not_required')),
  handoff              boolean not null default false,
  appointment_id       uuid references public.appointments(id) on delete set null,
  lead_conversation_id uuid references public.lead_conversations(id) on delete set null,
  state                jsonb not null default '{}'::jsonb,
  metrics              jsonb not null default '{}'::jsonb,
  error                text,
  created_at           timestamptz not null default now(),
  updated_at           timestamptz not null default now()
);

create table if not exists public.call_transcripts (
  id              bigserial primary key,
  call_id         uuid not null references public.call_logs(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  role            text not null check (role in ('caller', 'assistant', 'system')),
  content         text not null,
  at_ms           integer,
  created_at      timestamptz not null default now()
);

create index if not exists call_logs_workspace_started_idx on public.call_logs (workspace_id, started_at desc);
create index if not exists call_logs_outcome_idx on public.call_logs (workspace_id, outcome);
create index if not exists call_transcripts_call_idx on public.call_transcripts (call_id, id);

-- ---------------------------------------------------------------------------
-- Service helper: the voice worker calls the API with a service token, so it
-- has no user session. It passes a workspace id; this resolves the org.
-- ---------------------------------------------------------------------------

create or replace function app.workspace_organization(p_workspace uuid) returns uuid
language sql stable security definer set search_path = public, pg_temp as $$
  select organization_id from public.workspaces where id = p_workspace
$$;

alter function app.workspace_organization(uuid) owner to nodedesk_definer;
grant execute on function app.workspace_organization(uuid) to nodedesk_app;

-- ---------------------------------------------------------------------------
-- Row Level Security
-- ---------------------------------------------------------------------------

alter table public.voice_settings    enable row level security;
alter table public.voice_settings    force  row level security;
alter table public.call_logs         enable row level security;
alter table public.call_logs         force  row level security;
alter table public.call_transcripts  enable row level security;
alter table public.call_transcripts  force  row level security;

create policy voice_settings_select on public.voice_settings
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy voice_settings_insert on public.voice_settings
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy voice_settings_update on public.voice_settings
  for update using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

create policy call_logs_select on public.call_logs
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy call_logs_insert on public.call_logs
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy call_logs_update on public.call_logs
  for update using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

create policy call_transcripts_select on public.call_transcripts
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy call_transcripts_insert on public.call_transcripts
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

-- ---------------------------------------------------------------------------
-- The voice path runs under the system context (no user session) and reuses
-- the knowledge base for FAQ answers, so the knowledge tables must be readable
-- for that one workspace. The lead tables already allow it (Phase 5).
-- ---------------------------------------------------------------------------

alter policy knowledge_sources_select on public.knowledge_sources
  using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
alter policy knowledge_documents_select on public.knowledge_documents
  using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
alter policy knowledge_chunks_select on public.knowledge_chunks
  using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

-- The voice channel is a lead source like the widget and WhatsApp.
alter table public.leads drop constraint if exists leads_channel_check;
alter table public.leads
  add constraint leads_channel_check check (channel in ('widget', 'whatsapp', 'api', 'voice'));
alter table public.lead_conversations drop constraint if exists lead_conversations_channel_check;
alter table public.lead_conversations
  add constraint lead_conversations_channel_check check (channel in ('widget', 'whatsapp', 'api', 'voice'));

-- ---------------------------------------------------------------------------
-- Ownership and grants
-- ---------------------------------------------------------------------------

alter table public.voice_settings   owner to nodedesk_owner;
alter table public.call_logs        owner to nodedesk_owner;
alter table public.call_transcripts owner to nodedesk_owner;

alter sequence public.call_transcripts_id_seq owner to nodedesk_owner;

grant select, insert, update, delete on
  public.voice_settings, public.call_logs, public.call_transcripts
  to nodedesk_app;

grant usage, select on all sequences in schema public to nodedesk_app;
grant usage, select on all sequences in schema public to nodedesk_definer;
