-- NodeDesk Phase 5 — Module 2: Lead Qualifier & Appointment Booker + WhatsApp Cloud API
-- leads · lead_criteria · lead_conversations · lead_messages · appointments ·
-- booking_settings · whatsapp_channels · whatsapp_contacts · whatsapp_messages · whatsapp_templates
--
-- Applied by the bootstrap/superuser role only (see scripts/migrate.py).

-- ---------------------------------------------------------------------------
-- Booking settings (one row per workspace: timezone, working hours, holidays)
-- ---------------------------------------------------------------------------

create table if not exists public.booking_settings (
  workspace_id    uuid primary key references public.workspaces(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  timezone        text not null default 'Asia/Kolkata',
  slot_minutes    integer not null default 30 check (slot_minutes between 5 and 240),
  buffer_minutes  integer not null default 0 check (buffer_minutes between 0 and 120),
  lead_time_minutes integer not null default 30 check (lead_time_minutes >= 0),
  working_hours   jsonb not null default
    '{"mon": [["09:00","18:00"]], "tue": [["09:00","18:00"]], "wed": [["09:00","18:00"]],
      "thu": [["09:00","18:00"]], "fri": [["09:00","18:00"]]}'::jsonb,
  holidays        jsonb not null default '[]'::jsonb,   -- ["2026-12-25", ...] in local dates
  updated_at      timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Leads, qualification criteria, conversations
-- ---------------------------------------------------------------------------

create table if not exists public.leads (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  name            text,
  phone           text,
  email           text,
  channel         text not null default 'widget' check (channel in ('widget', 'whatsapp', 'api')),
  intent          text,
  answers         jsonb not null default '{}'::jsonb,
  score           numeric(5, 2) not null default 0,
  status          text not null default 'new'
                  check (status in ('new', 'qualifying', 'qualified', 'unqualified', 'booked', 'escalated', 'lost')),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

create table if not exists public.lead_criteria (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  key             text not null,
  question        text not null,
  required        boolean not null default false,
  weight          integer not null default 1 check (weight between 0 and 100),
  active          boolean not null default true,
  created_at      timestamptz not null default now(),
  unique (workspace_id, key)
);

create table if not exists public.lead_conversations (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  lead_id         uuid not null references public.leads(id) on delete cascade,
  channel         text not null default 'widget' check (channel in ('widget', 'whatsapp', 'api')),
  status          text not null default 'open'
                  check (status in ('open', 'qualifying', 'booked', 'escalated', 'closed')),
  offered_slots   jsonb not null default '[]'::jsonb,   -- the slots we actually offered (ISO strings)
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

create table if not exists public.lead_messages (
  id              bigserial primary key,
  conversation_id uuid not null references public.lead_conversations(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  role            text not null check (role in ('lead', 'assistant', 'human', 'system')),
  content         text not null,
  created_at      timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Appointments — the trigger below is what makes double-booking impossible
-- even under concurrent requests.
-- ---------------------------------------------------------------------------

create table if not exists public.appointments (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  lead_id         uuid references public.leads(id) on delete set null,
  conversation_id uuid references public.lead_conversations(id) on delete set null,
  contact_name    text,
  contact_phone   text,
  contact_email   text,
  starts_at       timestamptz not null,
  ends_at         timestamptz not null,
  timezone        text not null default 'Asia/Kolkata',
  status          text not null default 'scheduled'
                  check (status in ('scheduled', 'confirmed', 'cancelled', 'completed', 'no_show')),
  notes           text,
  idempotency_key text,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  check (ends_at > starts_at)
);

-- No two active appointments may overlap in the same workspace.
-- A trigger takes a per-workspace advisory lock, then checks the range — so
-- concurrent requests are serialised and the second one fails with 23P01.
-- The function is SECURITY DEFINER so the check sees every row in the
-- workspace regardless of who is inserting.
create or replace function public.appointments_no_overlap_guard() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if new.status not in ('scheduled', 'confirmed') then
    return new;
  end if;
  perform pg_advisory_xact_lock(hashtext(new.workspace_id::text)::bigint);
  if exists (
    select 1 from public.appointments a
    where a.workspace_id = new.workspace_id
      and a.status in ('scheduled', 'confirmed')
      and a.id <> new.id
      and tstzrange(a.starts_at, a.ends_at, '[)') && tstzrange(new.starts_at, new.ends_at, '[)')
  ) then
    raise exception 'appointment overlaps an existing booking' using errcode = '23P01';
  end if;
  return new;
end $$;

alter function public.appointments_no_overlap_guard() owner to nodedesk_definer;

drop trigger if exists appointments_no_overlap on public.appointments;
create trigger appointments_no_overlap
  before insert or update on public.appointments
  for each row execute function public.appointments_no_overlap_guard();

grant select on public.appointments to nodedesk_definer;

create unique index if not exists appointments_idempotency_key_idx
  on public.appointments (workspace_id, idempotency_key)
  where idempotency_key is not null;

-- ---------------------------------------------------------------------------
-- WhatsApp Cloud API
-- ---------------------------------------------------------------------------

create table if not exists public.whatsapp_channels (
  id               uuid primary key default gen_random_uuid(),
  organization_id  uuid not null references public.organizations(id) on delete cascade,
  workspace_id     uuid not null references public.workspaces(id) on delete cascade,
  phone_number_id  text not null unique,
  display_number   text,
  status           text not null default 'active' check (status in ('active', 'disabled')),
  created_at       timestamptz not null default now()
);

create table if not exists public.whatsapp_contacts (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  phone           text not null,
  name            text,
  consent         text not null default 'unknown' check (consent in ('unknown', 'opted_in', 'opted_out')),
  opted_in_at     timestamptz,
  opted_out_at    timestamptz,
  last_inbound_at timestamptz,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (workspace_id, phone)
);

create table if not exists public.whatsapp_messages (
  id               bigserial primary key,
  organization_id  uuid,
  workspace_id     uuid,
  wa_message_id    text unique,
  conversation_id  uuid references public.lead_conversations(id) on delete set null,
  phone            text not null,
  direction        text not null check (direction in ('inbound', 'outbound')),
  type             text not null default 'text',
  body             text,
  template_name    text,
  status           text not null default 'received'
                   check (status in ('received', 'queued', 'sent', 'delivered', 'read', 'failed')),
  error            text,
  raw              jsonb not null default '{}'::jsonb,
  created_at       timestamptz not null default now(),
  status_updated_at timestamptz
);

create table if not exists public.whatsapp_templates (
  id              uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id    uuid not null references public.workspaces(id) on delete cascade,
  name            text not null,
  language        text not null default 'en',
  category        text not null default 'utility',
  body            text not null,
  status          text not null default 'approved' check (status in ('approved', 'pending', 'rejected')),
  created_at      timestamptz not null default now(),
  unique (workspace_id, name, language)
);

-- ---------------------------------------------------------------------------
-- Indexes
-- ---------------------------------------------------------------------------

create index if not exists leads_workspace_status_idx on public.leads (workspace_id, status, created_at desc);
create index if not exists leads_workspace_phone_idx on public.leads (workspace_id, phone);
create index if not exists lead_conversations_workspace_idx on public.lead_conversations (workspace_id, status, created_at desc);
create index if not exists lead_messages_conversation_idx on public.lead_messages (conversation_id, id);
create index if not exists appointments_workspace_start_idx on public.appointments (workspace_id, starts_at);
create index if not exists appointments_lead_idx on public.appointments (lead_id);
create index if not exists whatsapp_messages_workspace_idx on public.whatsapp_messages (workspace_id, created_at desc);
create index if not exists whatsapp_messages_phone_idx on public.whatsapp_messages (workspace_id, phone, created_at desc);
create index if not exists whatsapp_contacts_workspace_idx on public.whatsapp_contacts (workspace_id, consent);

-- ---------------------------------------------------------------------------
-- System context for inbound webhooks.
--
-- A WhatsApp webhook arrives with no user session: the sender is Meta, not a
-- logged-in person. After the HMAC signature is verified and the phone number
-- is resolved to ONE workspace, the handler sets app.system_workspace_id to
-- that workspace for the current transaction only. Policies below accept
-- either a real user with workspace access, or exactly that workspace.
-- ---------------------------------------------------------------------------

create or replace function app.system_workspace_id() returns uuid
language sql stable as $$
  select nullif(current_setting('app.system_workspace_id', true), '')::uuid
$$;

-- Resolve a Meta phone_number_id to its workspace (the only tenant lookup a
-- webhook can do, and it returns exactly one row).
create or replace function app.whatsapp_channel_for_number(p_phone_number_id text)
returns table (organization_id uuid, workspace_id uuid)
language sql stable security definer set search_path = public, pg_temp as $$
  select c.organization_id, c.workspace_id
  from public.whatsapp_channels c
  where c.phone_number_id = p_phone_number_id and c.status = 'active'
  limit 1
$$;

alter function app.whatsapp_channel_for_number(text) owner to nodedesk_definer;
grant execute on function app.whatsapp_channel_for_number(text) to nodedesk_app;

-- Existing tables the lead flow touches while answering a webhook message.
alter policy usage_ledger_select on public.usage_ledger
  using (app.can_access_scope(organization_id, workspace_id) or workspace_id = app.system_workspace_id());
alter policy usage_ledger_insert on public.usage_ledger
  with check (app.can_access_scope(organization_id, workspace_id) or workspace_id = app.system_workspace_id());

alter policy audit_logs_select on public.audit_logs
  using (app.is_org_member(organization_id) or workspace_id = app.system_workspace_id());
alter policy audit_logs_insert on public.audit_logs
  with check (app.is_org_member(organization_id) or workspace_id = app.system_workspace_id());

alter policy tickets_select on public.tickets
  using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
alter policy tickets_insert on public.tickets
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
alter policy tickets_update on public.tickets
  using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

alter policy business_facts_select on public.business_facts
  using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

-- ---------------------------------------------------------------------------
-- Row Level Security
-- ---------------------------------------------------------------------------

alter table public.booking_settings      enable row level security;
alter table public.booking_settings      force  row level security;
alter table public.leads                 enable row level security;
alter table public.leads                 force  row level security;
alter table public.lead_criteria         enable row level security;
alter table public.lead_criteria         force  row level security;
alter table public.lead_conversations    enable row level security;
alter table public.lead_conversations    force  row level security;
alter table public.lead_messages         enable row level security;
alter table public.lead_messages         force  row level security;
alter table public.appointments          enable row level security;
alter table public.appointments          force  row level security;
alter table public.whatsapp_channels     enable row level security;
alter table public.whatsapp_channels     force  row level security;
alter table public.whatsapp_contacts     enable row level security;
alter table public.whatsapp_contacts     force  row level security;
alter table public.whatsapp_messages     enable row level security;
alter table public.whatsapp_messages     force  row level security;
alter table public.whatsapp_templates    enable row level security;
alter table public.whatsapp_templates    force  row level security;

-- booking_settings -----------------------------------------------------------
create policy booking_settings_select on public.booking_settings
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy booking_settings_insert on public.booking_settings
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy booking_settings_update on public.booking_settings
  for update using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

-- leads ------------------------------------------------------------------------
create policy leads_select on public.leads
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy leads_insert on public.leads
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy leads_update on public.leads
  for update using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

-- lead_criteria ------------------------------------------------------------------
create policy lead_criteria_select on public.lead_criteria
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy lead_criteria_insert on public.lead_criteria
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy lead_criteria_update on public.lead_criteria
  for update using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy lead_criteria_delete on public.lead_criteria
  for delete using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

-- lead_conversations --------------------------------------------------------------
create policy lead_conversations_select on public.lead_conversations
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy lead_conversations_insert on public.lead_conversations
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy lead_conversations_update on public.lead_conversations
  for update using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

-- lead_messages --------------------------------------------------------------------
create policy lead_messages_select on public.lead_messages
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy lead_messages_insert on public.lead_messages
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

-- appointments ---------------------------------------------------------------------
create policy appointments_select on public.appointments
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy appointments_insert on public.appointments
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy appointments_update on public.appointments
  for update using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

-- whatsapp_channels / contacts / messages / templates --------------------------------
create policy whatsapp_channels_select on public.whatsapp_channels
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy whatsapp_channels_insert on public.whatsapp_channels
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy whatsapp_channels_update on public.whatsapp_channels
  for update using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

create policy whatsapp_contacts_select on public.whatsapp_contacts
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy whatsapp_contacts_insert on public.whatsapp_contacts
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy whatsapp_contacts_update on public.whatsapp_contacts
  for update using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

create policy whatsapp_messages_select on public.whatsapp_messages
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy whatsapp_messages_insert on public.whatsapp_messages
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy whatsapp_messages_update on public.whatsapp_messages
  for update using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());

create policy whatsapp_templates_select on public.whatsapp_templates
  for select using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy whatsapp_templates_insert on public.whatsapp_templates
  for insert with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());
create policy whatsapp_templates_update on public.whatsapp_templates
  for update using (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id())
  with check (app.can_access_workspace(workspace_id) or workspace_id = app.system_workspace_id());


-- ---------------------------------------------------------------------------
-- Ownership and grants
-- ---------------------------------------------------------------------------

alter table public.booking_settings      owner to nodedesk_owner;
alter table public.leads                 owner to nodedesk_owner;
alter table public.lead_criteria         owner to nodedesk_owner;
alter table public.lead_conversations    owner to nodedesk_owner;
alter table public.lead_messages         owner to nodedesk_owner;
alter table public.appointments          owner to nodedesk_owner;
alter table public.whatsapp_channels     owner to nodedesk_owner;
alter table public.whatsapp_contacts     owner to nodedesk_owner;
alter table public.whatsapp_messages     owner to nodedesk_owner;
alter table public.whatsapp_templates    owner to nodedesk_owner;

alter sequence public.lead_messages_id_seq      owner to nodedesk_owner;
alter sequence public.whatsapp_messages_id_seq  owner to nodedesk_owner;

grant select, insert, update, delete on
  public.booking_settings, public.leads, public.lead_criteria, public.lead_conversations,
  public.lead_messages, public.appointments, public.whatsapp_channels,
  public.whatsapp_contacts, public.whatsapp_messages, public.whatsapp_templates
  to nodedesk_app;

grant usage, select on all sequences in schema public to nodedesk_app;
grant usage, select on all sequences in schema public to nodedesk_definer;

grant select on public.whatsapp_channels to nodedesk_definer;
