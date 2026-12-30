-- NodeDesk Phase 6 — Module 4: Review & Competitor Monitor
-- monitor_sources · monitor_snapshots · monitor_changes · alerts · review_replies
--
-- Applied by the bootstrap/superuser role only (see scripts/migrate.py).

create table if not exists public.monitor_sources (
  id               uuid primary key default gen_random_uuid(),
  organization_id  uuid not null references public.organizations(id) on delete cascade,
  workspace_id     uuid not null references public.workspaces(id) on delete cascade,
  kind             text not null check (kind in ('review_page', 'competitor_page', 'feed', 'api')),
  name             text not null,
  url              text not null,
  enabled          boolean not null default true,
  interval_minutes integer not null default 1440 check (interval_minutes between 5 and 43200),
  last_run_at      timestamptz,
  last_status      text not null default 'never'
                   check (last_status in ('never', 'ok', 'changed', 'error', 'blocked')),
  last_error       text,
  created_by       uuid references public.users(id),
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now()
);

create table if not exists public.monitor_snapshots (
  id              bigserial primary key,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  source_id       uuid not null references public.monitor_sources(id) on delete cascade,
  content_hash    text not null,
  content         text not null,
  http_status     integer,
  byte_size       integer,
  fetched_at      timestamptz not null default now()
);

create table if not exists public.monitor_changes (
  id                   bigserial primary key,
  organization_id      uuid not null references public.organizations(id) on delete cascade,
  workspace_id         uuid not null references public.workspaces(id) on delete cascade,
  source_id            uuid not null references public.monitor_sources(id) on delete cascade,
  snapshot_id          bigint references public.monitor_snapshots(id) on delete set null,
  previous_snapshot_id bigint references public.monitor_snapshots(id) on delete set null,
  summary              text not null,
  importance           text not null default 'low' check (importance in ('low', 'medium', 'high')),
  meaningful           boolean not null default false,
  details              jsonb not null default '{}'::jsonb,
  created_at           timestamptz not null default now()
);

create table if not exists public.alerts (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  source_id       uuid references public.monitor_sources(id) on delete set null,
  change_id       bigint references public.monitor_changes(id) on delete set null,
  title           text not null,
  body            text,
  severity        text not null default 'medium' check (severity in ('low', 'medium', 'high', 'critical')),
  status          text not null default 'open' check (status in ('open', 'acknowledged', 'dismissed')),
  created_at      timestamptz not null default now(),
  acknowledged_at timestamptz
);

create table if not exists public.review_replies (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  source_id       uuid references public.monitor_sources(id) on delete set null,
  review_text     text not null,
  review_ref      text,
  draft_text      text not null,
  tone            text not null default 'professional',
  status          text not null default 'draft'
                  check (status in ('draft', 'pending_approval', 'approved', 'rejected', 'published')),
  approval_id     uuid references public.approval_requests(id) on delete set null,
  created_by      uuid references public.users(id),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  published_at    timestamptz
);

create index if not exists monitor_sources_workspace_idx on public.monitor_sources (workspace_id, enabled);
create index if not exists monitor_snapshots_source_idx on public.monitor_snapshots (source_id, fetched_at desc);
create index if not exists monitor_changes_workspace_idx on public.monitor_changes (workspace_id, created_at desc);
create index if not exists alerts_workspace_status_idx on public.alerts (workspace_id, status, created_at desc);
create index if not exists review_replies_workspace_idx on public.review_replies (workspace_id, status, created_at desc);

-- ---------------------------------------------------------------------------
-- Row Level Security
-- ---------------------------------------------------------------------------

alter table public.monitor_sources   enable row level security;
alter table public.monitor_sources   force  row level security;
alter table public.monitor_snapshots enable row level security;
alter table public.monitor_snapshots force  row level security;
alter table public.monitor_changes   enable row level security;
alter table public.monitor_changes   force  row level security;
alter table public.alerts            enable row level security;
alter table public.alerts            force  row level security;
alter table public.review_replies    enable row level security;
alter table public.review_replies    force  row level security;

create policy monitor_sources_select on public.monitor_sources
  for select using (app.can_access_workspace(workspace_id));
create policy monitor_sources_insert on public.monitor_sources
  for insert with check (app.can_access_workspace(workspace_id));
create policy monitor_sources_update on public.monitor_sources
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));
create policy monitor_sources_delete on public.monitor_sources
  for delete using (app.can_access_workspace(workspace_id));

create policy monitor_snapshots_select on public.monitor_snapshots
  for select using (app.can_access_workspace(workspace_id));
create policy monitor_snapshots_insert on public.monitor_snapshots
  for insert with check (app.can_access_workspace(workspace_id));

create policy monitor_changes_select on public.monitor_changes
  for select using (app.can_access_workspace(workspace_id));
create policy monitor_changes_insert on public.monitor_changes
  for insert with check (app.can_access_workspace(workspace_id));

create policy alerts_select on public.alerts
  for select using (app.can_access_workspace(workspace_id));
create policy alerts_insert on public.alerts
  for insert with check (app.can_access_workspace(workspace_id));
create policy alerts_update on public.alerts
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

create policy review_replies_select on public.review_replies
  for select using (app.can_access_workspace(workspace_id));
create policy review_replies_insert on public.review_replies
  for insert with check (app.can_access_workspace(workspace_id));
create policy review_replies_update on public.review_replies
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

-- ---------------------------------------------------------------------------
-- Ownership and grants
-- ---------------------------------------------------------------------------

alter table public.monitor_sources   owner to nodedesk_owner;
alter table public.monitor_snapshots owner to nodedesk_owner;
alter table public.monitor_changes   owner to nodedesk_owner;
alter table public.alerts            owner to nodedesk_owner;
alter table public.review_replies    owner to nodedesk_owner;

alter sequence public.monitor_snapshots_id_seq owner to nodedesk_owner;
alter sequence public.monitor_changes_id_seq   owner to nodedesk_owner;

grant select, insert, update, delete on
  public.monitor_sources, public.monitor_snapshots, public.monitor_changes,
  public.alerts, public.review_replies
  to nodedesk_app;

grant usage, select on all sequences in schema public to nodedesk_app;
grant usage, select on all sequences in schema public to nodedesk_definer;
