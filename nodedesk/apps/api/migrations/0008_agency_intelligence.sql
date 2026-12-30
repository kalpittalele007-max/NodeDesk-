-- NodeDesk Phase 8 — Agency Intelligence
-- workspace_contracts · client_health_snapshots
--
-- Everything else Phase 8 reports is computed from the existing tables
-- (invoices, appointments, conversations, tickets, approvals, usage, exceptions,
-- calls). Nothing here stores private customer records — only aggregates.
--
-- Applied by the bootstrap/superuser role only (see scripts/migrate.py).

create table if not exists public.workspace_contracts (
  workspace_id    uuid primary key references public.workspaces(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  monthly_fee     numeric(14, 2),                    -- null = not recorded → margin stays unknown
  currency        text not null default 'INR',
  usd_rate        numeric(12, 4),                    -- 1 USD = X <currency>; null = no margin conversion
  service_limits  jsonb not null default '{}'::jsonb, -- {"ai_cost_usd_per_month": 50, "included_conversations": 500}
  roi_assumptions jsonb not null default
    '{"invoice_minutes": 5, "appointment_minutes": 10, "conversation_minutes": 6, "hourly_rate": null}'::jsonb,
  updated_at      timestamptz not null default now()
);

create table if not exists public.client_health_snapshots (
  id              bigserial primary key,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  captured_at     timestamptz not null default now(),
  status          text not null check (status in ('healthy', 'needs_attention', 'critical', 'paused')),
  score           integer not null default 100,
  reasons         jsonb not null default '[]'::jsonb,
  metrics         jsonb not null default '{}'::jsonb
);

create index if not exists client_health_snapshots_workspace_idx
  on public.client_health_snapshots (workspace_id, captured_at desc);
create index if not exists workspace_contracts_org_idx
  on public.workspace_contracts (organization_id);

alter table public.workspace_contracts       enable row level security;
alter table public.workspace_contracts       force  row level security;
alter table public.client_health_snapshots   enable row level security;
alter table public.client_health_snapshots   force  row level security;

create policy workspace_contracts_select on public.workspace_contracts
  for select using (app.can_access_workspace(workspace_id));
create policy workspace_contracts_insert on public.workspace_contracts
  for insert with check (app.can_access_workspace(workspace_id));
create policy workspace_contracts_update on public.workspace_contracts
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

create policy client_health_snapshots_select on public.client_health_snapshots
  for select using (app.can_access_workspace(workspace_id));
create policy client_health_snapshots_insert on public.client_health_snapshots
  for insert with check (app.can_access_workspace(workspace_id));

alter table public.workspace_contracts     owner to nodedesk_owner;
alter table public.client_health_snapshots owner to nodedesk_owner;

alter sequence public.client_health_snapshots_id_seq owner to nodedesk_owner;

grant select, insert, update, delete on
  public.workspace_contracts, public.client_health_snapshots
  to nodedesk_app;

grant usage, select on all sequences in schema public to nodedesk_app;
grant usage, select on all sequences in schema public to nodedesk_definer;
