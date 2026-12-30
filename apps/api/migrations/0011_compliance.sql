-- NodeDesk Phase 11 — compliance close-out (tables named in the master prompt
-- that were not yet created): roles · contacts · customers · scheduled_jobs ·
-- performance_metrics · integration_connections · encrypted_credentials ·
-- data_retention_policies
--
-- Applied by the bootstrap/superuser role only (see scripts/migrate.py).

-- ---------------------------------------------------------------------------
-- Reference data: roles (permissions / role_permissions already exist)
-- ---------------------------------------------------------------------------

create table if not exists public.roles (
  key         text primary key,
  name        text not null,
  scope       text not null check (scope in ('organization', 'workspace')),
  description text
);

insert into public.roles (key, name, scope, description) values
  ('owner', 'Owner', 'organization', 'Full control of the organisation.'),
  ('admin', 'Admin', 'organization', 'Manages workspaces, members and settings.'),
  ('member', 'Member', 'organization', 'Works inside assigned workspaces.'),
  ('manager', 'Manager', 'workspace', 'Runs a client workspace; can approve.'),
  ('operator', 'Operator', 'workspace', 'Works the queues; cannot approve.'),
  ('viewer', 'Viewer', 'workspace', 'Read-only client portal access.')
on conflict (key) do nothing;

-- ---------------------------------------------------------------------------
-- Core operations: contacts and customers
-- ---------------------------------------------------------------------------

create table if not exists public.contacts (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  name            text not null,
  email           text,
  phone           text,
  company         text,
  source          text not null default 'manual',
  tags            jsonb not null default '[]'::jsonb,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

create table if not exists public.customers (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  name            text not null,
  email           text,
  phone           text,
  company         text,
  notes           text,
  status          text not null default 'active' check (status in ('active', 'archived')),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Automation: scheduled jobs
-- ---------------------------------------------------------------------------

create table if not exists public.scheduled_jobs (
  id               uuid primary key default gen_random_uuid(),
  organization_id  uuid not null references public.organizations(id) on delete cascade,
  workspace_id     uuid not null references public.workspaces(id) on delete cascade,
  workflow_id      uuid references public.workflows(id) on delete cascade,
  name             text not null,
  schedule         text not null,
  interval_minutes integer check (interval_minutes between 5 and 43200),
  next_run_at      timestamptz,
  last_run_at      timestamptz,
  enabled          boolean not null default true,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Platform intelligence: performance metrics
-- ---------------------------------------------------------------------------

create table if not exists public.performance_metrics (
  id              bigserial primary key,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  metric_key      text not null,
  metric_date     date not null default current_date,
  value           numeric(16, 4) not null,
  created_at      timestamptz not null default now(),
  unique (workspace_id, metric_key, metric_date)
);

-- ---------------------------------------------------------------------------
-- Security: integration connections, encrypted credentials, retention
-- ---------------------------------------------------------------------------

create table if not exists public.integration_connections (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  provider        text not null,
  display_name    text,
  status          text not null default 'not_connected'
                  check (status in ('not_connected', 'configured', 'connected', 'error')),
  config          jsonb not null default '{}'::jsonb,   -- non-secret configuration only
  last_checked_at timestamptz,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (workspace_id, provider)
);

create table if not exists public.encrypted_credentials (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  connection_id   uuid references public.integration_connections(id) on delete cascade,
  name            text not null,
  ciphertext      text not null,      -- Fernet token; plaintext is never stored
  key_version     integer not null default 1,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

create table if not exists public.data_retention_policies (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  entity          text not null,
  retention_days  integer not null check (retention_days between 1 and 3650),
  action          text not null default 'delete' check (action in ('delete', 'anonymize')),
  enabled         boolean not null default true,
  updated_at      timestamptz not null default now(),
  unique (workspace_id, entity)
);

create index if not exists contacts_workspace_idx on public.contacts (workspace_id, created_at desc);
create index if not exists customers_workspace_idx on public.customers (workspace_id, created_at desc);
create index if not exists scheduled_jobs_workspace_idx on public.scheduled_jobs (workspace_id, enabled);
create index if not exists performance_metrics_workspace_idx on public.performance_metrics (workspace_id, metric_date desc);
create index if not exists integration_connections_workspace_idx on public.integration_connections (workspace_id);
create index if not exists encrypted_credentials_workspace_idx on public.encrypted_credentials (workspace_id);

-- ---------------------------------------------------------------------------
-- Row Level Security
-- ---------------------------------------------------------------------------

alter table public.roles                      enable row level security;
alter table public.roles                      force  row level security;
alter table public.contacts                   enable row level security;
alter table public.contacts                   force  row level security;
alter table public.customers                  enable row level security;
alter table public.customers                  force  row level security;
alter table public.scheduled_jobs             enable row level security;
alter table public.scheduled_jobs             force  row level security;
alter table public.performance_metrics        enable row level security;
alter table public.performance_metrics        force  row level security;
alter table public.integration_connections    enable row level security;
alter table public.integration_connections    force  row level security;
alter table public.encrypted_credentials      enable row level security;
alter table public.encrypted_credentials      force  row level security;
alter table public.data_retention_policies    enable row level security;
alter table public.data_retention_policies    force  row level security;

create policy roles_select on public.roles for select using (true);

create policy contacts_select on public.contacts
  for select using (app.can_access_workspace(workspace_id));
create policy contacts_insert on public.contacts
  for insert with check (app.can_access_workspace(workspace_id));
create policy contacts_update on public.contacts
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));
create policy contacts_delete on public.contacts
  for delete using (app.can_access_workspace(workspace_id));

create policy customers_select on public.customers
  for select using (app.can_access_workspace(workspace_id));
create policy customers_insert on public.customers
  for insert with check (app.can_access_workspace(workspace_id));
create policy customers_update on public.customers
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

create policy scheduled_jobs_select on public.scheduled_jobs
  for select using (app.can_access_workspace(workspace_id));
create policy scheduled_jobs_insert on public.scheduled_jobs
  for insert with check (app.can_access_workspace(workspace_id));
create policy scheduled_jobs_update on public.scheduled_jobs
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));
create policy scheduled_jobs_delete on public.scheduled_jobs
  for delete using (app.can_access_workspace(workspace_id));

create policy performance_metrics_select on public.performance_metrics
  for select using (app.can_access_workspace(workspace_id));
create policy performance_metrics_insert on public.performance_metrics
  for insert with check (app.can_access_workspace(workspace_id));
create policy performance_metrics_update on public.performance_metrics
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

create policy integration_connections_select on public.integration_connections
  for select using (app.can_access_workspace(workspace_id));
create policy integration_connections_insert on public.integration_connections
  for insert with check (app.can_access_workspace(workspace_id));
create policy integration_connections_update on public.integration_connections
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

create policy encrypted_credentials_select on public.encrypted_credentials
  for select using (app.can_access_workspace(workspace_id));
create policy encrypted_credentials_insert on public.encrypted_credentials
  for insert with check (app.can_access_workspace(workspace_id));
create policy encrypted_credentials_update on public.encrypted_credentials
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));
create policy encrypted_credentials_delete on public.encrypted_credentials
  for delete using (app.can_access_workspace(workspace_id));

create policy data_retention_policies_select on public.data_retention_policies
  for select using (app.can_access_workspace(workspace_id));
create policy data_retention_policies_insert on public.data_retention_policies
  for insert with check (app.can_access_workspace(workspace_id));
create policy data_retention_policies_update on public.data_retention_policies
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

-- ---------------------------------------------------------------------------
-- Ownership and grants
-- ---------------------------------------------------------------------------

alter table public.roles                   owner to nodedesk_owner;
alter table public.contacts                owner to nodedesk_owner;
alter table public.customers               owner to nodedesk_owner;
alter table public.scheduled_jobs          owner to nodedesk_owner;
alter table public.performance_metrics     owner to nodedesk_owner;
alter table public.integration_connections owner to nodedesk_owner;
alter table public.encrypted_credentials   owner to nodedesk_owner;
alter table public.data_retention_policies owner to nodedesk_owner;

alter sequence public.performance_metrics_id_seq owner to nodedesk_owner;

grant select on public.roles to nodedesk_app;
grant select, insert, update, delete on
  public.contacts, public.customers, public.scheduled_jobs, public.performance_metrics,
  public.integration_connections, public.encrypted_credentials, public.data_retention_policies
  to nodedesk_app;

grant usage, select on all sequences in schema public to nodedesk_app;
grant usage, select on all sequences in schema public to nodedesk_definer;
