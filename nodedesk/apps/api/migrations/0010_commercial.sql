-- NodeDesk Phase 10 — Commercial Readiness
-- subscription_plans · workspace_entitlements · billing_events ·
-- organization_branding · backup_runs
--
-- Applied by the bootstrap/superuser role only (see scripts/migrate.py).

create table if not exists public.subscription_plans (
  id            uuid primary key default gen_random_uuid(),
  key           text not null unique,
  name          text not null,
  description   text,
  monthly_price numeric(12, 2) not null default 0,
  currency      text not null default 'INR',
  limits        jsonb not null default '{}'::jsonb,   -- {"max_workspaces":3,"ai_cost_usd_per_month":5,"included_conversations":300}
  is_active     boolean not null default true,
  created_at    timestamptz not null default now()
);

insert into public.subscription_plans (key, name, description, monthly_price, currency, limits)
values
  ('starter', 'Starter', 'For a small agency starting with AI operations.', 4999, 'INR',
   '{"max_workspaces": 3, "ai_cost_usd_per_month": 5, "included_conversations": 300}'::jsonb),
  ('growth', 'Growth', 'For growing agencies with a dozen clients.', 14999, 'INR',
   '{"max_workspaces": 10, "ai_cost_usd_per_month": 20, "included_conversations": 2000}'::jsonb),
  ('scale', 'Scale', 'For established agencies with many clients.', 39999, 'INR',
   '{"max_workspaces": 50, "ai_cost_usd_per_month": 100, "included_conversations": 10000}'::jsonb)
on conflict (key) do nothing;

create table if not exists public.workspace_entitlements (
  workspace_id         uuid primary key references public.workspaces(id) on delete cascade,
  organization_id      uuid not null references public.organizations(id) on delete cascade,
  plan_id              uuid not null references public.subscription_plans(id),
  status               text not null default 'active'
                       check (status in ('active', 'trialing', 'past_due', 'cancelled')),
  limit_overrides      jsonb not null default '{}'::jsonb,   -- per-workspace overrides of the plan limits
  current_period_start timestamptz not null default now(),
  current_period_end   timestamptz,
  created_at           timestamptz not null default now(),
  updated_at           timestamptz not null default now()
);

create table if not exists public.billing_events (
  id              bigserial primary key,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  provider        text not null default 'manual',
  external_id     text not null,
  type            text not null,             -- payment_succeeded | payment_failed | subscription_updated | manual
  amount          numeric(14, 2),
  currency        text,
  payload         jsonb not null default '{}'::jsonb,
  created_at      timestamptz not null default now(),
  unique (provider, external_id)
);

create table if not exists public.organization_branding (
  organization_id uuid primary key references public.organizations(id) on delete cascade,
  display_name    text,
  logo_url        text,
  primary_color   text not null default '#0E0E10',
  accent_color    text not null default '#FF4D1C',
  custom_domain   text,
  support_email   text,
  portal_enabled  boolean not null default false,
  updated_at      timestamptz not null default now()
);

-- Platform infrastructure: backup manifest rows (no tenant data).
create table if not exists public.backup_runs (
  id              bigserial primary key,
  started_at      timestamptz not null default now(),
  finished_at     timestamptz,
  status          text not null default 'running' check (status in ('running', 'succeeded', 'failed')),
  size_bytes      bigint,
  checksum_sha256 text,
  location        text,
  note            text
);

create index if not exists billing_events_org_idx on public.billing_events (organization_id, created_at desc);
create index if not exists backup_runs_started_idx on public.backup_runs (started_at desc);

-- ---------------------------------------------------------------------------
-- Billing webhook writes through a definer function (no user session exists).
-- ---------------------------------------------------------------------------

create or replace function app.record_billing_event(
  p_org uuid, p_provider text, p_external_id text, p_type text,
  p_amount numeric default null, p_currency text default null, p_payload jsonb default '{}'::jsonb
) returns bigint
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_id bigint;
begin
  insert into public.billing_events (organization_id, provider, external_id, type, amount, currency, payload)
  values (p_org, p_provider, p_external_id, p_type, p_amount, p_currency, coalesce(p_payload, '{}'::jsonb))
  on conflict (provider, external_id) do nothing
  returning id into v_id;

  if v_id is not null then
    if p_type = 'payment_failed' then
      update public.workspace_entitlements set status = 'past_due', updated_at = now()
      where organization_id = p_org and status in ('active', 'trialing');
    elsif p_type = 'payment_succeeded' then
      update public.workspace_entitlements set status = 'active', updated_at = now()
      where organization_id = p_org and status = 'past_due';
    end if;
  end if;
  return v_id;
end $$;

alter function app.record_billing_event(uuid, text, text, text, numeric, text, jsonb) owner to nodedesk_definer;
grant execute on function app.record_billing_event(uuid, text, text, text, numeric, text, jsonb) to nodedesk_app;

-- ---------------------------------------------------------------------------
-- Row Level Security
-- ---------------------------------------------------------------------------

alter table public.subscription_plans      enable row level security;
alter table public.subscription_plans      force  row level security;
alter table public.workspace_entitlements  enable row level security;
alter table public.workspace_entitlements  force  row level security;
alter table public.billing_events          enable row level security;
alter table public.billing_events          force  row level security;
alter table public.organization_branding   enable row level security;
alter table public.organization_branding   force  row level security;

-- Plans are platform reference data: readable by everyone, written by nobody at runtime.
create policy subscription_plans_select on public.subscription_plans
  for select using (true);

create policy workspace_entitlements_select on public.workspace_entitlements
  for select using (app.can_access_workspace(workspace_id));
create policy workspace_entitlements_insert on public.workspace_entitlements
  for insert with check (app.is_org_admin(organization_id));
create policy workspace_entitlements_update on public.workspace_entitlements
  for update using (app.is_org_admin(organization_id))
  with check (app.is_org_admin(organization_id));

create policy billing_events_select on public.billing_events
  for select using (app.is_org_member(organization_id));
-- inserts go through app.record_billing_event() only

create policy organization_branding_select on public.organization_branding
  for select using (app.is_org_member(organization_id));
create policy organization_branding_insert on public.organization_branding
  for insert with check (app.is_org_admin(organization_id));
create policy organization_branding_update on public.organization_branding
  for update using (app.is_org_admin(organization_id))
  with check (app.is_org_admin(organization_id));

-- ---------------------------------------------------------------------------
-- Ownership and grants
-- ---------------------------------------------------------------------------

alter table public.subscription_plans     owner to nodedesk_owner;
alter table public.workspace_entitlements owner to nodedesk_owner;
alter table public.billing_events         owner to nodedesk_owner;
alter table public.organization_branding  owner to nodedesk_owner;
alter table public.backup_runs            owner to nodedesk_owner;

alter sequence public.billing_events_id_seq owner to nodedesk_owner;
alter sequence public.backup_runs_id_seq    owner to nodedesk_owner;

grant select on public.subscription_plans to nodedesk_app;
grant select, insert, update, delete on
  public.workspace_entitlements, public.billing_events, public.organization_branding
  to nodedesk_app;
grant select, insert, update on public.backup_runs to nodedesk_app;

grant usage, select on all sequences in schema public to nodedesk_app;
grant usage, select on all sequences in schema public to nodedesk_definer;

grant select, insert on public.billing_events to nodedesk_definer;
grant select, update on public.workspace_entitlements to nodedesk_definer;

-- the deep health check counts applied migrations with the runtime role
grant select on public.schema_migrations to nodedesk_app;
