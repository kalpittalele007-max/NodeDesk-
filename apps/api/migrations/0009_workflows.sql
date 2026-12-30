-- NodeDesk Phase 9 — Advanced Automation
-- workflows · workflow_versions · workflow_runs · workflow_steps ·
-- workflow_simulations · workflow_templates
--
-- Applied by the bootstrap/superuser role only (see scripts/migrate.py).

create table if not exists public.workflows (
  id                      uuid primary key default gen_random_uuid(),
  organization_id         uuid not null references public.organizations(id) on delete cascade,
  workspace_id            uuid not null references public.workspaces(id) on delete cascade,
  name                    text not null,
  description             text,                       -- the plain-English request
  status                  text not null default 'draft'
                          check (status in ('draft', 'pending_approval', 'active', 'paused', 'archived')),
  definition              jsonb not null default '{}'::jsonb,
  version                 integer not null default 1,
  activation_approval_id  uuid references public.approval_requests(id) on delete set null,
  created_by              uuid references public.users(id),
  created_at              timestamptz not null default now(),
  updated_at              timestamptz not null default now()
);

create table if not exists public.workflow_versions (
  id              bigserial primary key,
  workflow_id     uuid not null references public.workflows(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  version         integer not null,
  definition      jsonb not null default '{}'::jsonb,
  note            text,
  created_by      uuid references public.users(id),
  created_at      timestamptz not null default now(),
  unique (workflow_id, version)
);

create table if not exists public.workflow_runs (
  id              uuid primary key default gen_random_uuid(),
  workflow_id     uuid not null references public.workflows(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  status          text not null default 'running'
                  check (status in ('running', 'awaiting_approval', 'succeeded', 'failed', 'cancelled')),
  trigger         jsonb not null default '{}'::jsonb,
  input           jsonb not null default '{}'::jsonb,
  result          jsonb not null default '{}'::jsonb,
  error           text,
  is_simulation   boolean not null default false,   -- replays live here; never production
  replay_of       uuid references public.workflow_runs(id) on delete set null,
  started_at      timestamptz not null default now(),
  finished_at     timestamptz,
  created_at      timestamptz not null default now()
);

create table if not exists public.workflow_steps (
  id              bigserial primary key,
  run_id          uuid not null references public.workflow_runs(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  step_index      integer not null,
  name            text not null,
  kind            text not null,   -- trigger | ai | validation | knowledge | approval | action | notify | error
  status          text not null default 'ok' check (status in ('ok', 'failed', 'skipped', 'pending')),
  detail          jsonb not null default '{}'::jsonb,
  created_at      timestamptz not null default now()
);

create table if not exists public.workflow_simulations (
  id                     uuid primary key default gen_random_uuid(),
  workflow_id            uuid not null references public.workflows(id) on delete cascade,
  organization_id        uuid not null references public.organizations(id) on delete cascade,
  workspace_id           uuid not null references public.workspaces(id) on delete cascade,
  scenario               text not null,
  passed                 boolean not null default false,
  summary                text not null,
  steps                  jsonb not null default '[]'::jsonb,
  estimated_cost_micros  bigint not null default 0,
  created_at             timestamptz not null default now()
);

-- Reusable templates: organization_id NULL = built-in template for every agency.
create table if not exists public.workflow_templates (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid references public.organizations(id) on delete cascade,
  key             text not null,
  name            text not null,
  description     text,
  category        text not null default 'general',
  definition      jsonb not null,
  created_at      timestamptz not null default now(),
  unique (organization_id, key)
);

create index if not exists workflows_workspace_idx on public.workflows (workspace_id, status);
create index if not exists workflow_runs_workflow_idx on public.workflow_runs (workflow_id, started_at desc);
create index if not exists workflow_steps_run_idx on public.workflow_steps (run_id, step_index);

-- ---------------------------------------------------------------------------
-- Row Level Security
-- ---------------------------------------------------------------------------

-- Built-in templates are inserted before RLS is switched on: a managed
-- PostgreSQL administrator is not a superuser, and with FORCE RLS nobody —
-- not even the owner — may insert a row that no policy accepts.
insert into public.workflow_templates (organization_id, key, name, description, category, definition)
values
  (null, 'invoice_intake', 'Invoice intake & approval', 'Extract an uploaded invoice, validate it in code, and send anything uncertain to a person before it is recorded.', 'finance',
   '{"trigger":"invoice uploaded","trigger_detail":"A document is uploaded to the workspace",
     "steps":[
       {"name":"Extract invoice fields","kind":"ai","module":"invoices","description":"Run the invoice extractor on the uploaded document."},
       {"name":"Validate arithmetic","kind":"validation","module":"invoice_validation","description":"Deterministic checks: line totals, subtotal + tax, GSTIN format."},
       {"name":"Human review","kind":"approval","module":"approvals","description":"Mismatches go to the approval queue.","requires_approval":true,"on_failure":"Escalate to a ticket"},
       {"name":"Record validated invoice","kind":"action","module":"invoices","description":"Mark validated and keep the audit trail."}
     ],
     "approval_gates":["Human review"],
     "failure_paths":["Extraction failure -> exception + ticket"],
     "required_integrations":["llm"],
     "estimated_cost_per_run_micros":8000}'::jsonb),

  (null, 'lead_to_appointment', 'Lead to appointment', 'Qualify an inbound lead, check the real calendar, offer slots, and get staff confirmation before the booking is confirmed.', 'sales',
   '{"trigger":"new lead message","trigger_detail":"Website chat or WhatsApp message",
     "steps":[
       {"name":"Qualify lead","kind":"ai","module":"leads","description":"Capture details and score against the workspace criteria."},
       {"name":"Check calendar","kind":"action","module":"booking","description":"Compute real availability from working hours and existing bookings."},
       {"name":"Offer slots","kind":"action","module":"booking","description":"Send the next open slots to the lead."},
       {"name":"Staff confirmation","kind":"approval","module":"approvals","description":"Confirm before the appointment is locked in.","requires_approval":true},
       {"name":"Confirm appointment","kind":"action","module":"booking","description":"Create the appointment and send the confirmation."}
     ],
     "approval_gates":["Staff confirmation"],
     "failure_paths":["Slot taken -> re-offer available slots","Uncertain lead -> escalate to a ticket"],
     "required_integrations":["llm","calendar"],
     "estimated_cost_per_run_micros":12000}'::jsonb),

  (null, 'review_response', 'Review response', 'Watch review pages, draft a reply when a new review appears, and publish only after a person approves it.', 'reputation',
   '{"trigger":"monitor change","trigger_detail":"A watched review page changes meaningfully",
     "steps":[
       {"name":"Draft reply","kind":"ai","module":"monitor","description":"Draft a factual reply from verified business facts."},
       {"name":"Approve reply","kind":"approval","module":"approvals","description":"A person approves the wording before it goes public.","requires_approval":true},
       {"name":"Publish reply","kind":"action","module":"monitor","description":"Publish after approval."}
     ],
     "approval_gates":["Approve reply"],
     "failure_paths":["Draft failed -> exception + ticket"],
     "required_integrations":["llm","monitor"],
     "estimated_cost_per_run_micros":5000}'::jsonb)
on conflict do nothing;

alter table public.workflows            enable row level security;
alter table public.workflows            force  row level security;
alter table public.workflow_versions    enable row level security;
alter table public.workflow_versions    force  row level security;
alter table public.workflow_runs        enable row level security;
alter table public.workflow_runs        force  row level security;
alter table public.workflow_steps       enable row level security;
alter table public.workflow_steps       force  row level security;
alter table public.workflow_simulations enable row level security;
alter table public.workflow_simulations force  row level security;
alter table public.workflow_templates   enable row level security;
alter table public.workflow_templates   force  row level security;

create policy workflows_select on public.workflows
  for select using (app.can_access_workspace(workspace_id));
create policy workflows_insert on public.workflows
  for insert with check (app.can_access_workspace(workspace_id));
create policy workflows_update on public.workflows
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));
create policy workflows_delete on public.workflows
  for delete using (app.can_access_workspace(workspace_id));

create policy workflow_versions_select on public.workflow_versions
  for select using (app.can_access_workspace(workspace_id));
create policy workflow_versions_insert on public.workflow_versions
  for insert with check (app.can_access_workspace(workspace_id));

create policy workflow_runs_select on public.workflow_runs
  for select using (app.can_access_workspace(workspace_id));
create policy workflow_runs_insert on public.workflow_runs
  for insert with check (app.can_access_workspace(workspace_id));
create policy workflow_runs_update on public.workflow_runs
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

create policy workflow_steps_select on public.workflow_steps
  for select using (app.can_access_workspace(workspace_id));
create policy workflow_steps_insert on public.workflow_steps
  for insert with check (app.can_access_workspace(workspace_id));

create policy workflow_simulations_select on public.workflow_simulations
  for select using (app.can_access_workspace(workspace_id));
create policy workflow_simulations_insert on public.workflow_simulations
  for insert with check (app.can_access_workspace(workspace_id));

create policy workflow_templates_select on public.workflow_templates
  for select using (organization_id is null or app.is_org_member(organization_id));
create policy workflow_templates_insert on public.workflow_templates
  for insert with check (organization_id is not null and app.is_org_member(organization_id));

-- ---------------------------------------------------------------------------
-- Ownership and grants
-- ---------------------------------------------------------------------------

alter table public.workflows            owner to nodedesk_owner;
alter table public.workflow_versions    owner to nodedesk_owner;
alter table public.workflow_runs        owner to nodedesk_owner;
alter table public.workflow_steps       owner to nodedesk_owner;
alter table public.workflow_simulations owner to nodedesk_owner;
alter table public.workflow_templates   owner to nodedesk_owner;

alter sequence public.workflow_versions_id_seq owner to nodedesk_owner;
alter sequence public.workflow_steps_id_seq    owner to nodedesk_owner;

grant select, insert, update, delete on
  public.workflows, public.workflow_versions, public.workflow_runs,
  public.workflow_steps, public.workflow_simulations, public.workflow_templates
  to nodedesk_app;

grant usage, select on all sequences in schema public to nodedesk_app;
grant usage, select on all sequences in schema public to nodedesk_definer;

-- ---------------------------------------------------------------------------
-- Built-in templates (organization_id NULL = available to every agency)
-- ---------------------------------------------------------------------------
