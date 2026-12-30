-- NodeDesk Phase 2 — shared platform core
-- Usage ledger · LLM gateway metering · transactional outbox · webhook inbox ·
-- shared approval queue · Business Brain · exception intelligence · object storage.
--
-- Applied by the bootstrap/superuser role only (see scripts/migrate.py).

-- ---------------------------------------------------------------------------
-- New authorisation helpers
-- ---------------------------------------------------------------------------

-- Workspace-scoped tables fall back to organisation membership when they have
-- no workspace (e.g. organisation-level usage rows).
create or replace function app.can_access_scope(p_org uuid, p_ws uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select case
    when p_ws is null then app.is_org_member(p_org)
    else app.can_access_workspace(p_ws)
  end
$$;

-- Deciding an approval needs more than read access: org admin, or a workspace
-- manager. An operator or viewer cannot approve their own queue item.
create or replace function app.can_approve_workspace(p_ws uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1 from public.workspaces w
    where w.id = p_ws
      and (app.is_org_admin(w.organization_id)
           or coalesce(app.workspace_role(p_ws) in ('manager'), false))
  )
$$;

-- ---------------------------------------------------------------------------
-- Usage ledger (append-only) and daily summaries
-- ---------------------------------------------------------------------------

create table if not exists public.usage_ledger (
  id             bigserial primary key,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id   uuid references public.workspaces(id) on delete set null,
  kind           text not null check (kind in ('llm', 'ocr', 'voice', 'storage', 'other')),
  provider       text not null default 'unknown',
  model          text,
  input_tokens   integer not null default 0,
  output_tokens  integer not null default 0,
  cost_micros    bigint not null default 0,      -- 1e-6 of the currency unit
  currency       text not null default 'USD',
  request_id     uuid,
  metadata       jsonb not null default '{}'::jsonb,
  created_at     timestamptz not null default now()
);

create table if not exists public.usage_summaries (
  id             uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id   uuid not null references public.workspaces(id) on delete cascade,
  period_date    date not null,
  kind           text not null,
  input_tokens   bigint not null default 0,
  output_tokens  bigint not null default 0,
  cost_micros    bigint not null default 0,
  request_count  integer not null default 0,
  updated_at     timestamptz not null default now(),
  unique (workspace_id, period_date, kind)
);

-- ---------------------------------------------------------------------------
-- Reliability: transactional outbox, webhook inbox, dead letters, job events.
-- These are platform infrastructure, not tenant business data: they carry
-- organization_id for routing, the API never exposes them, and only the worker
-- and the outbox/webhook services touch them.
-- ---------------------------------------------------------------------------

create table if not exists public.outbox_events (
  id             bigserial primary key,
  event_type     text not null,
  organization_id uuid,
  workspace_id   uuid,
  dedupe_key     text unique,
  payload        jsonb not null default '{}'::jsonb,
  status         text not null default 'pending' check (status in ('pending', 'dispatched', 'failed', 'dead')),
  attempts       integer not null default 0,
  available_at   timestamptz not null default now(),
  dispatched_at  timestamptz,
  last_error     text,
  created_at     timestamptz not null default now()
);

create table if not exists public.webhook_events (
  id                 bigserial primary key,
  provider           text not null,
  external_event_id  text not null,
  organization_id    uuid,
  workspace_id       uuid,
  signature_verified boolean not null default false,
  raw_body_hash      text not null,
  headers            jsonb not null default '{}'::jsonb,
  payload            jsonb not null default '{}'::jsonb,
  status             text not null default 'received' check (status in ('received', 'processing', 'processed', 'failed', 'dead')),
  attempts           integer not null default 0,
  last_error         text,
  received_at        timestamptz not null default now(),
  processed_at       timestamptz,
  unique (provider, external_event_id)
);

create table if not exists public.dead_letter_records (
  id             bigserial primary key,
  source         text not null check (source in ('outbox', 'webhook', 'job')),
  source_id      bigint not null,
  organization_id uuid,
  payload        jsonb not null default '{}'::jsonb,
  error          text not null,
  created_at     timestamptz not null default now(),
  replayed_at    timestamptz
);

create table if not exists public.job_events (
  id             bigserial primary key,
  job_id         text not null,
  task_name      text not null,
  organization_id uuid,
  workspace_id   uuid,
  status         text not null check (status in ('queued', 'started', 'succeeded', 'failed', 'retried')),
  detail         jsonb not null default '{}'::jsonb,
  duration_ms    integer,
  created_at     timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Shared approval queue
-- ---------------------------------------------------------------------------

create table if not exists public.approval_requests (
  id             uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id   uuid not null references public.workspaces(id) on delete cascade,
  module         text not null,
  title          text not null,
  summary        text,
  proposed_action jsonb not null default '{}'::jsonb,
  validation     jsonb not null default '[]'::jsonb,
  risk_level     text not null default 'medium' check (risk_level in ('low', 'medium', 'high')),
  priority       text not null default 'normal' check (priority in ('low', 'normal', 'high', 'urgent')),
  status         text not null default 'needs_approval'
                 check (status in ('suggested', 'validated', 'needs_approval', 'approved',
                                   'rejected', 'executed', 'verified', 'expired')),
  requested_by   text not null default 'system',
  source_type    text,
  source_id      uuid,
  expires_at     timestamptz,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);

create table if not exists public.approval_decisions (
  id                  uuid primary key default gen_random_uuid(),
  approval_request_id uuid not null references public.approval_requests(id) on delete cascade,
  organization_id     uuid not null references public.organizations(id) on delete cascade,
  workspace_id        uuid not null references public.workspaces(id) on delete cascade,
  actor_user_id       uuid references public.users(id),
  decision            text not null check (decision in ('approve', 'reject', 'request_changes', 'edit')),
  note                text,
  edited_payload      jsonb,
  created_at          timestamptz not null default now()
);

create table if not exists public.approval_execution_records (
  id                  uuid primary key default gen_random_uuid(),
  approval_request_id uuid not null references public.approval_requests(id) on delete cascade,
  organization_id     uuid not null references public.organizations(id) on delete cascade,
  workspace_id        uuid not null references public.workspaces(id) on delete cascade,
  status              text not null check (status in ('pending', 'succeeded', 'failed')),
  result              jsonb not null default '{}'::jsonb,
  error               text,
  executed_at         timestamptz,
  created_at          timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Business Brain: verified facts with provenance and version history
-- ---------------------------------------------------------------------------

create table if not exists public.business_facts (
  id             uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id   uuid not null references public.workspaces(id) on delete cascade,
  key            text not null,
  category       text not null default 'general',
  value          jsonb not null,
  status         text not null default 'proposed' check (status in ('proposed', 'verified', 'deprecated')),
  source_type    text not null default 'manual',
  source_ref     text,
  confidence     numeric(4,3),
  verified_by    uuid references public.users(id),
  verified_at    timestamptz,
  valid_from     timestamptz not null default now(),
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  unique (workspace_id, key)
);

create table if not exists public.business_fact_versions (
  id             bigserial primary key,
  fact_id        uuid not null references public.business_facts(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id   uuid not null references public.workspaces(id) on delete cascade,
  version        integer not null,
  value          jsonb not null,
  status         text not null,
  changed_by     uuid references public.users(id),
  change_reason  text,
  created_at     timestamptz not null default now(),
  unique (fact_id, version)
);

-- ---------------------------------------------------------------------------
-- Exception intelligence
-- ---------------------------------------------------------------------------

create table if not exists public.exceptions (
  id                   uuid primary key default gen_random_uuid(),
  organization_id      uuid not null references public.organizations(id) on delete cascade,
  workspace_id         uuid not null references public.workspaces(id) on delete cascade,
  category             text not null,
  severity             text not null default 'medium' check (severity in ('low', 'medium', 'high', 'critical')),
  title                text not null,
  explanation          text not null,
  suggested_resolution text,
  status               text not null default 'open' check (status in ('open', 'acknowledged', 'resolved', 'dismissed')),
  impact_score         numeric(5,2),
  confidence           numeric(4,3),
  occurrence_count     integer not null default 1,
  first_seen_at        timestamptz not null default now(),
  last_seen_at         timestamptz not null default now(),
  metadata             jsonb not null default '{}'::jsonb,
  created_at           timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Object storage metadata (bytes live in the storage backend, never here)
-- ---------------------------------------------------------------------------

create table if not exists public.stored_objects (
  id             uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id   uuid not null references public.workspaces(id) on delete cascade,
  storage_key    text not null unique,
  content_type   text not null,
  size_bytes     bigint not null,
  checksum_sha256 text not null,
  uploaded_by    uuid references public.users(id),
  created_at     timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Indexes
-- ---------------------------------------------------------------------------

create index if not exists usage_ledger_workspace_created_idx on public.usage_ledger (workspace_id, created_at desc);
create index if not exists usage_ledger_org_created_idx on public.usage_ledger (organization_id, created_at desc);
create index if not exists outbox_pending_idx on public.outbox_events (status, available_at) where status = 'pending';
create index if not exists webhook_events_status_idx on public.webhook_events (status, received_at);
create index if not exists approval_requests_workspace_status_idx on public.approval_requests (workspace_id, status, created_at desc);
create index if not exists approval_requests_org_status_idx on public.approval_requests (organization_id, status);
create index if not exists approval_decisions_request_idx on public.approval_decisions (approval_request_id, created_at);
create index if not exists business_facts_workspace_idx on public.business_facts (workspace_id, status);
create index if not exists business_fact_versions_fact_idx on public.business_fact_versions (fact_id, version);
create index if not exists exceptions_workspace_status_idx on public.exceptions (workspace_id, status, severity);
create index if not exists stored_objects_workspace_idx on public.stored_objects (workspace_id, created_at desc);
create index if not exists job_events_task_idx on public.job_events (task_name, created_at desc);

-- ---------------------------------------------------------------------------
-- Row Level Security: every tenant table, ENABLE + FORCE
-- ---------------------------------------------------------------------------

alter table public.usage_ledger                  enable row level security;
alter table public.usage_ledger                  force  row level security;
alter table public.usage_summaries               enable row level security;
alter table public.usage_summaries               force  row level security;
alter table public.approval_requests             enable row level security;
alter table public.approval_requests             force  row level security;
alter table public.approval_decisions            enable row level security;
alter table public.approval_decisions            force  row level security;
alter table public.approval_execution_records    enable row level security;
alter table public.approval_execution_records    force  row level security;
alter table public.business_facts                enable row level security;
alter table public.business_facts                force  row level security;
alter table public.business_fact_versions        enable row level security;
alter table public.business_fact_versions        force  row level security;
alter table public.exceptions                    enable row level security;
alter table public.exceptions                    force  row level security;
alter table public.stored_objects                enable row level security;
alter table public.stored_objects                force  row level security;

-- usage_ledger: append-only for the runtime role ---------------------------
create policy usage_ledger_select on public.usage_ledger
  for select using (app.can_access_scope(organization_id, workspace_id));
create policy usage_ledger_insert on public.usage_ledger
  for insert with check (app.can_access_scope(organization_id, workspace_id));

-- usage_summaries: written by the rollup worker only -----------------------
create policy usage_summaries_select on public.usage_summaries
  for select using (app.can_access_scope(organization_id, workspace_id));

-- approval_requests ---------------------------------------------------------
create policy approval_requests_select on public.approval_requests
  for select using (app.can_access_workspace(workspace_id));
create policy approval_requests_insert on public.approval_requests
  for insert with check (app.can_access_workspace(workspace_id));
create policy approval_requests_update on public.approval_requests
  for update using (app.can_approve_workspace(workspace_id))
  with check (app.can_approve_workspace(workspace_id));

-- approval_decisions: append-only -------------------------------------------
create policy approval_decisions_select on public.approval_decisions
  for select using (app.can_access_workspace(workspace_id));
create policy approval_decisions_insert on public.approval_decisions
  for insert with check (app.can_approve_workspace(workspace_id));

-- approval_execution_records: append-only ------------------------------------
create policy approval_execution_records_select on public.approval_execution_records
  for select using (app.can_access_workspace(workspace_id));
create policy approval_execution_records_insert on public.approval_execution_records
  for insert with check (app.can_access_workspace(workspace_id));

-- business_facts --------------------------------------------------------------
create policy business_facts_select on public.business_facts
  for select using (app.can_access_workspace(workspace_id));
create policy business_facts_insert on public.business_facts
  for insert with check (app.can_access_workspace(workspace_id));
create policy business_facts_update on public.business_facts
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

-- business_fact_versions: append-only ----------------------------------------
create policy business_fact_versions_select on public.business_fact_versions
  for select using (app.can_access_workspace(workspace_id));
create policy business_fact_versions_insert on public.business_fact_versions
  for insert with check (app.can_access_workspace(workspace_id));

-- exceptions ------------------------------------------------------------------
create policy exceptions_select on public.exceptions
  for select using (app.can_access_workspace(workspace_id));
create policy exceptions_insert on public.exceptions
  for insert with check (app.can_access_workspace(workspace_id));
create policy exceptions_update on public.exceptions
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

-- stored_objects ---------------------------------------------------------------
create policy stored_objects_select on public.stored_objects
  for select using (app.can_access_workspace(workspace_id));
create policy stored_objects_insert on public.stored_objects
  for insert with check (app.can_access_workspace(workspace_id));
create policy stored_objects_delete on public.stored_objects
  for delete using (app.can_access_workspace(workspace_id));

-- usage_summaries is written only by this definer function (the runtime role
-- has no write policy on the table), so the rollup cannot be forged per tenant.
create or replace function app.rollup_usage_summaries(p_days integer default 2)
returns integer
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_count integer;
begin
  insert into public.usage_summaries
    (organization_id, workspace_id, period_date, kind, input_tokens, output_tokens, cost_micros, request_count)
  select organization_id, workspace_id, created_at::date, kind,
         sum(input_tokens), sum(output_tokens), sum(cost_micros), count(*)
  from public.usage_ledger
  where workspace_id is not null
    and created_at >= now() - (p_days || ' days')::interval
  group by 1, 2, 3, 4
  on conflict (workspace_id, period_date, kind) do update
    set input_tokens  = excluded.input_tokens,
        output_tokens = excluded.output_tokens,
        cost_micros   = excluded.cost_micros,
        request_count = excluded.request_count,
        updated_at    = now();
  get diagnostics v_count = row_count;
  return v_count;
end $$;

-- ---------------------------------------------------------------------------
-- Ownership and grants
-- ---------------------------------------------------------------------------

alter table public.usage_ledger                owner to nodedesk_owner;
alter table public.usage_summaries             owner to nodedesk_owner;
alter table public.outbox_events               owner to nodedesk_owner;
alter table public.webhook_events              owner to nodedesk_owner;
alter table public.dead_letter_records         owner to nodedesk_owner;
alter table public.job_events                  owner to nodedesk_owner;
alter table public.approval_requests           owner to nodedesk_owner;
alter table public.approval_decisions          owner to nodedesk_owner;
alter table public.approval_execution_records  owner to nodedesk_owner;
alter table public.business_facts              owner to nodedesk_owner;
alter table public.business_fact_versions      owner to nodedesk_owner;
alter table public.exceptions                  owner to nodedesk_owner;
alter table public.stored_objects              owner to nodedesk_owner;

alter sequence public.usage_ledger_id_seq            owner to nodedesk_owner;
alter sequence public.business_fact_versions_id_seq  owner to nodedesk_owner;
alter sequence public.outbox_events_id_seq           owner to nodedesk_owner;
alter sequence public.webhook_events_id_seq          owner to nodedesk_owner;
alter sequence public.dead_letter_records_id_seq     owner to nodedesk_owner;
alter sequence public.job_events_id_seq              owner to nodedesk_owner;

alter function app.can_access_scope(uuid, uuid) owner to nodedesk_definer;
alter function app.can_approve_workspace(uuid) owner to nodedesk_definer;
alter function app.rollup_usage_summaries(integer) owner to nodedesk_definer;

grant execute on function app.can_access_scope(uuid, uuid) to nodedesk_app;
grant execute on function app.can_approve_workspace(uuid) to nodedesk_app;
grant execute on function app.rollup_usage_summaries(integer) to nodedesk_app;

grant select on public.usage_ledger to nodedesk_definer;
grant select, insert, update on public.usage_summaries to nodedesk_definer;

grant select, insert, update, delete on
  public.usage_ledger, public.usage_summaries, public.approval_requests,
  public.approval_decisions, public.approval_execution_records,
  public.business_facts, public.business_fact_versions,
  public.exceptions, public.stored_objects
  to nodedesk_app;

-- Platform infrastructure tables: the API never exposes them, but the
-- outbox/webhook services write through the same runtime connection.
grant select, insert, update, delete on
  public.outbox_events, public.webhook_events, public.dead_letter_records, public.job_events
  to nodedesk_app;

grant usage, select on all sequences in schema public to nodedesk_app;
grant usage, select on all sequences in schema public to nodedesk_definer;
