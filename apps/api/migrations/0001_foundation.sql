-- NodeDesk Phase 1 foundation schema
-- Applied by the bootstrap/superuser role only (never by the runtime role).
--
-- Roles
--   nodedesk_owner   owns the schema objects (migrations only, no runtime use)
--   nodedesk_app     runtime role: non-owner, NOSUPERUSER, NOBYPASSRLS, DML only
--   nodedesk_definer owns the SECURITY DEFINER authorisation helpers (BYPASSRLS)

-- The runtime role's password comes from NODEDESK_APP_PASSWORD, which
-- scripts/migrate.py puts in the session setting nodedesk.app_password.
-- The 'nodedesk_app' fallback is for local development and the test suite only.
do $$
declare
  app_pw text := coalesce(nullif(current_setting('nodedesk.app_password', true), ''), 'nodedesk_app');
begin
  if not exists (select 1 from pg_roles where rolname = 'nodedesk_owner') then
    create role nodedesk_owner nologin nosuperuser nocreatedb nocreaterole nobypassrls;
  end if;
  if not exists (select 1 from pg_roles where rolname = 'nodedesk_app') then
    execute 'create role nodedesk_app login nosuperuser nocreatedb nocreaterole nobypassrls password '
      || quote_literal(app_pw);
  end if;
  -- nodedesk_definer runs the SECURITY DEFINER helpers and must see every tenant.
  -- Only a superuser may create a role with BYPASSRLS; a managed PostgreSQL
  -- (Render) administrator cannot. So the role is created without it, and
  -- 0014_definer_policies.sql grants the same access with policies scoped to it.
  if not exists (select 1 from pg_roles where rolname = 'nodedesk_definer') then
    create role nodedesk_definer nologin nosuperuser nocreatedb nocreaterole;
  end if;
  if (select rolsuper from pg_roles where rolname = current_user) then
    execute 'alter role nodedesk_definer bypassrls';
  else
    -- A non-superuser administrator (managed PostgreSQL) needs membership in
    -- the roles it creates to hand objects over to them (ALTER ... OWNER TO)
    -- and to create the definer policies in 0014.
    execute 'grant nodedesk_owner to ' || quote_ident(current_user) || ' with inherit true, set true';
    execute 'grant nodedesk_definer to ' || quote_ident(current_user) || ' with inherit true, set true';
  end if;
end $$;

create schema if not exists app;

-- A non-superuser administrator cannot hand objects to a role that has no
-- CREATE privilege on the schema (ALTER ... OWNER TO checks it). The owner
-- role owns every object here; the definer role owns the app.* functions.
grant usage, create on schema public to nodedesk_owner;
grant usage, create on schema public to nodedesk_definer;
grant usage, create on schema app to nodedesk_definer;

-- ---------------------------------------------------------------------------
-- Tenant context helpers (transaction-scoped, pool-safe: SET LOCAL / set_config(..., true))
-- ---------------------------------------------------------------------------

create or replace function app.current_user_id() returns uuid
language sql stable as $$
  select nullif(current_setting('app.current_user_id', true), '')::uuid
$$;

create or replace function app.current_organization_id() returns uuid
language sql stable as $$
  select nullif(current_setting('app.current_organization_id', true), '')::uuid
$$;

create or replace function app.current_workspace_id() returns uuid
language sql stable as $$
  select nullif(current_setting('app.current_workspace_id', true), '')::uuid
$$;

-- ---------------------------------------------------------------------------
-- Tables
-- ---------------------------------------------------------------------------

create table if not exists public.organizations (
  id          uuid primary key default gen_random_uuid(),
  name        text not null,
  slug        text not null unique,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

create table if not exists public.users (
  id             uuid primary key default gen_random_uuid(),
  email          text not null,
  password_hash  text not null,
  full_name      text not null default '',
  is_active      boolean not null default true,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);

create unique index if not exists users_email_lower_key on public.users (lower(email));

create table if not exists public.workspaces (
  id               uuid primary key default gen_random_uuid(),
  organization_id  uuid not null references public.organizations(id) on delete cascade,
  name             text not null,
  slug             text not null,
  kind             text not null default 'client' check (kind in ('agency', 'client')),
  status           text not null default 'active' check (status in ('active', 'paused', 'archived')),
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  unique (organization_id, slug)
);

create table if not exists public.organization_members (
  id               uuid primary key default gen_random_uuid(),
  organization_id  uuid not null references public.organizations(id) on delete cascade,
  user_id          uuid not null references public.users(id) on delete cascade,
  role             text not null default 'member' check (role in ('owner', 'admin', 'member')),
  created_at       timestamptz not null default now(),
  unique (organization_id, user_id)
);

create table if not exists public.workspace_members (
  id               uuid primary key default gen_random_uuid(),
  organization_id  uuid not null references public.organizations(id) on delete cascade,
  workspace_id     uuid not null references public.workspaces(id) on delete cascade,
  user_id          uuid not null references public.users(id) on delete cascade,
  role             text not null default 'viewer' check (role in ('manager', 'operator', 'viewer')),
  created_at       timestamptz not null default now(),
  unique (workspace_id, user_id)
);

create table if not exists public.permissions (
  code         text primary key,
  description  text not null
);

create table if not exists public.role_permissions (
  role_code        text not null,
  permission_code  text not null references public.permissions(code) on delete cascade,
  primary key (role_code, permission_code)
);

create table if not exists public.invitations (
  id               uuid primary key default gen_random_uuid(),
  organization_id  uuid not null references public.organizations(id) on delete cascade,
  workspace_id     uuid references public.workspaces(id) on delete cascade,
  email            text not null,
  role             text not null,
  token_hash       text not null unique,
  status           text not null default 'pending' check (status in ('pending', 'accepted', 'revoked', 'expired')),
  invited_by       uuid references public.users(id),
  expires_at       timestamptz not null,
  accepted_at      timestamptz,
  created_at       timestamptz not null default now()
);

-- Append-only. No UPDATE/DELETE policy exists, so the runtime role cannot change history.
create table if not exists public.audit_logs (
  id               bigserial primary key,
  organization_id  uuid not null references public.organizations(id) on delete cascade,
  workspace_id     uuid references public.workspaces(id) on delete set null,
  actor_user_id    uuid references public.users(id),
  action           text not null,
  entity_type      text not null,
  entity_id        uuid,
  metadata         jsonb not null default '{}'::jsonb,
  created_at       timestamptz not null default now()
);

create table if not exists public.idempotency_records (
  id               uuid primary key default gen_random_uuid(),
  organization_id  uuid not null references public.organizations(id) on delete cascade,
  workspace_id     uuid references public.workspaces(id) on delete cascade,
  scope            text not null,
  idempotency_key  text not null,
  request_hash     text not null,
  response_ref     text,
  created_at       timestamptz not null default now(),
  unique (scope, idempotency_key)
);

create index if not exists workspaces_org_idx on public.workspaces (organization_id);
create index if not exists organization_members_user_idx on public.organization_members (user_id);
create index if not exists workspace_members_user_idx on public.workspace_members (user_id);
create index if not exists workspace_members_workspace_idx on public.workspace_members (workspace_id);
create index if not exists audit_logs_org_created_idx on public.audit_logs (organization_id, created_at desc);
create index if not exists audit_logs_workspace_idx on public.audit_logs (workspace_id);

-- ---------------------------------------------------------------------------
-- Reference data (platform-level, read-only for the runtime role)
-- ---------------------------------------------------------------------------

insert into public.permissions (code, description) values
  ('organization.manage', 'Create, update and archive the organization'),
  ('workspace.manage',    'Create, update and archive client workspaces'),
  ('workspace.view',      'View a client workspace and its activity'),
  ('member.manage',       'Add, change and remove members'),
  ('approval.decide',     'Approve or reject queued actions'),
  ('module.configure',    'Enable and configure modules for a workspace')
on conflict (code) do nothing;

insert into public.role_permissions (role_code, permission_code) values
  ('owner', 'organization.manage'), ('owner', 'workspace.manage'), ('owner', 'workspace.view'),
  ('owner', 'member.manage'), ('owner', 'approval.decide'), ('owner', 'module.configure'),
  ('admin', 'workspace.manage'), ('admin', 'workspace.view'), ('admin', 'member.manage'),
  ('admin', 'approval.decide'), ('admin', 'module.configure'),
  ('member', 'workspace.view'),
  ('manager', 'workspace.view'), ('manager', 'approval.decide'),
  ('operator', 'workspace.view'),
  ('viewer', 'workspace.view')
on conflict do nothing;

-- ---------------------------------------------------------------------------
-- Authorisation helpers (SECURITY DEFINER, owned by nodedesk_definer so they
-- can read membership tables without triggering RLS recursion)
-- ---------------------------------------------------------------------------

create or replace function app.is_org_member(p_org uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1 from public.organization_members m
    where m.organization_id = p_org and m.user_id = app.current_user_id()
  )
$$;

create or replace function app.org_role(p_org uuid) returns text
language sql stable security definer set search_path = public, pg_temp as $$
  select m.role from public.organization_members m
  where m.organization_id = p_org and m.user_id = app.current_user_id()
  limit 1
$$;

create or replace function app.is_org_admin(p_org uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce(app.org_role(p_org) in ('owner', 'admin'), false)
$$;

create or replace function app.workspace_role(p_ws uuid) returns text
language sql stable security definer set search_path = public, pg_temp as $$
  select wm.role from public.workspace_members wm
  where wm.workspace_id = p_ws and wm.user_id = app.current_user_id()
  limit 1
$$;

create or replace function app.can_access_workspace(p_ws uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1 from public.workspaces w
    where w.id = p_ws
      and (app.is_org_admin(w.organization_id) or app.workspace_role(p_ws) is not null)
  )
$$;

-- ---------------------------------------------------------------------------
-- Controlled creation paths
-- ---------------------------------------------------------------------------

-- Creating an organization also creates its first owner membership and an
-- audit record. Doing it in one definer function avoids a bootstrap hole in
-- the RLS policies (an org with zero members would be invisible forever).
create or replace function app.create_organization(p_name text, p_slug text)
returns public.organizations
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_user uuid := app.current_user_id();
  v_org  public.organizations;
begin
  if v_user is null then
    raise exception 'authentication required' using errcode = '28000';
  end if;
  insert into public.organizations (name, slug) values (p_name, p_slug) returning * into v_org;
  insert into public.organization_members (organization_id, user_id, role)
  values (v_org.id, v_user, 'owner');
  insert into public.audit_logs (organization_id, actor_user_id, action, entity_type, entity_id, metadata)
  values (v_org.id, v_user, 'organization.created', 'organization', v_org.id,
          jsonb_build_object('name', p_name, 'slug', p_slug));
  return v_org;
end $$;

-- Login lookup: the only way to resolve an email before a session exists.
create or replace function app.find_user_by_email(p_email text)
returns table (id uuid, email text, password_hash text, full_name text, is_active boolean)
language sql stable security definer set search_path = public, pg_temp as $$
  select u.id, u.email, u.password_hash, u.full_name, u.is_active
  from public.users u
  where lower(u.email) = lower(p_email)
  limit 1
$$;

create or replace function app.add_workspace_member(p_workspace uuid, p_email text, p_role text)
returns public.workspace_members
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_org    uuid;
  v_user   uuid;
  v_member public.workspace_members;
begin
  select w.organization_id into v_org from public.workspaces w where w.id = p_workspace;
  if v_org is null then
    raise exception 'workspace not found' using errcode = 'P0002';
  end if;
  if not app.is_org_admin(v_org) then
    raise exception 'forbidden' using errcode = '42501';
  end if;
  select u.id into v_user from public.users u where lower(u.email) = lower(p_email);
  if v_user is null then
    raise exception 'user not found' using errcode = 'P0002';
  end if;
  insert into public.workspace_members (organization_id, workspace_id, user_id, role)
  values (v_org, p_workspace, v_user, p_role)
  on conflict (workspace_id, user_id) do update set role = excluded.role
  returning * into v_member;
  insert into public.audit_logs (organization_id, workspace_id, actor_user_id, action, entity_type, entity_id, metadata)
  values (v_org, p_workspace, app.current_user_id(), 'workspace.member_added', 'workspace_member',
          v_member.id, jsonb_build_object('email', p_email, 'role', p_role));
  return v_member;
end $$;

-- Member listing needs to show colleagues' emails, which the users table
-- hides from everyone but the row's own owner. This helper checks access first.
create or replace function app.list_workspace_members(p_workspace uuid)
returns table (id uuid, workspace_id uuid, user_id uuid, role text, email text)
language sql stable security definer set search_path = public, pg_temp as $$
  select wm.id, wm.workspace_id, wm.user_id, wm.role, u.email
  from public.workspace_members wm
  join public.users u on u.id = wm.user_id
  where wm.workspace_id = p_workspace
    and app.can_access_workspace(p_workspace)
  order by wm.created_at
$$;

-- ---------------------------------------------------------------------------
-- Row Level Security: every business table, ENABLE + FORCE
-- ---------------------------------------------------------------------------

alter table public.organizations       enable row level security;
alter table public.organizations       force  row level security;
alter table public.users               enable row level security;
alter table public.users               force  row level security;
alter table public.workspaces          enable row level security;
alter table public.workspaces          force  row level security;
alter table public.organization_members enable row level security;
alter table public.organization_members force  row level security;
alter table public.workspace_members   enable row level security;
alter table public.workspace_members   force  row level security;
alter table public.invitations         enable row level security;
alter table public.invitations         force  row level security;
alter table public.audit_logs          enable row level security;
alter table public.audit_logs          force  row level security;
alter table public.idempotency_records enable row level security;
alter table public.idempotency_records force  row level security;

-- organizations -------------------------------------------------------------
create policy organizations_select on public.organizations
  for select using (app.is_org_member(id));
create policy organizations_update on public.organizations
  for update using (app.is_org_admin(id)) with check (app.is_org_admin(id));
-- INSERT/DELETE: no policy on purpose. Creation goes through app.create_organization().

-- users (platform-level identity) -------------------------------------------
create policy users_select_self on public.users
  for select using (id = app.current_user_id());
create policy users_update_self on public.users
  for update using (id = app.current_user_id()) with check (id = app.current_user_id());
create policy users_insert_signup on public.users
  for insert with check (true);   -- signup happens before any session exists

-- workspaces ----------------------------------------------------------------
create policy workspaces_select on public.workspaces
  for select using (app.can_access_workspace(id));
create policy workspaces_insert on public.workspaces
  for insert with check (app.is_org_admin(organization_id));
create policy workspaces_update on public.workspaces
  for update using (app.is_org_admin(organization_id)) with check (app.is_org_admin(organization_id));
create policy workspaces_delete on public.workspaces
  for delete using (app.is_org_admin(organization_id));

-- organization_members ------------------------------------------------------
create policy organization_members_select on public.organization_members
  for select using (app.is_org_member(organization_id));
create policy organization_members_insert on public.organization_members
  for insert with check (app.is_org_admin(organization_id));
create policy organization_members_update on public.organization_members
  for update using (app.is_org_admin(organization_id)) with check (app.is_org_admin(organization_id));
create policy organization_members_delete on public.organization_members
  for delete using (app.is_org_admin(organization_id));

-- workspace_members ---------------------------------------------------------
create policy workspace_members_select on public.workspace_members
  for select using (app.can_access_workspace(workspace_id));
create policy workspace_members_insert on public.workspace_members
  for insert with check (app.is_org_admin(organization_id));
create policy workspace_members_update on public.workspace_members
  for update using (app.is_org_admin(organization_id)) with check (app.is_org_admin(organization_id));
create policy workspace_members_delete on public.workspace_members
  for delete using (app.is_org_admin(organization_id));

-- invitations ---------------------------------------------------------------
create policy invitations_select on public.invitations
  for select using (app.is_org_member(organization_id));
create policy invitations_insert on public.invitations
  for insert with check (app.is_org_admin(organization_id));
create policy invitations_update on public.invitations
  for update using (app.is_org_admin(organization_id)) with check (app.is_org_admin(organization_id));

-- audit_logs (append-only: SELECT + INSERT policies only) -------------------
create policy audit_logs_select on public.audit_logs
  for select using (app.is_org_member(organization_id));
create policy audit_logs_insert on public.audit_logs
  for insert with check (app.is_org_member(organization_id));

-- idempotency_records -------------------------------------------------------
create policy idempotency_records_select on public.idempotency_records
  for select using (app.is_org_member(organization_id));
create policy idempotency_records_insert on public.idempotency_records
  for insert with check (app.is_org_member(organization_id));

-- ---------------------------------------------------------------------------
-- Ownership and grants
-- ---------------------------------------------------------------------------

-- Tables belong to nodedesk_owner (migration role), never to the runtime role.
alter table public.organizations        owner to nodedesk_owner;
alter table public.users                owner to nodedesk_owner;
alter table public.workspaces           owner to nodedesk_owner;
alter table public.organization_members owner to nodedesk_owner;
alter table public.workspace_members    owner to nodedesk_owner;
alter table public.permissions          owner to nodedesk_owner;
alter table public.role_permissions     owner to nodedesk_owner;
alter table public.invitations          owner to nodedesk_owner;
alter table public.audit_logs           owner to nodedesk_owner;
alter table public.idempotency_records  owner to nodedesk_owner;
alter sequence public.audit_logs_id_seq owner to nodedesk_owner;

-- The authorisation helpers run as nodedesk_definer (BYPASSRLS).
alter function app.is_org_member(uuid)   owner to nodedesk_definer;
alter function app.org_role(uuid)        owner to nodedesk_definer;
alter function app.is_org_admin(uuid)    owner to nodedesk_definer;
alter function app.workspace_role(uuid)  owner to nodedesk_definer;
alter function app.can_access_workspace(uuid) owner to nodedesk_definer;
alter function app.create_organization(text, text) owner to nodedesk_definer;
alter function app.find_user_by_email(text) owner to nodedesk_definer;
alter function app.add_workspace_member(uuid, text, text) owner to nodedesk_definer;
alter function app.list_workspace_members(uuid) owner to nodedesk_definer;

grant usage on schema public to nodedesk_definer;
grant usage on schema app to nodedesk_definer;
grant select on public.organizations, public.workspaces, public.organization_members,
                public.workspace_members, public.users, public.audit_logs
  to nodedesk_definer;
grant insert, update, delete on public.organizations, public.workspaces,
                public.organization_members, public.workspace_members
  to nodedesk_definer;
grant insert on public.audit_logs to nodedesk_definer;
grant usage, select on all sequences in schema public to nodedesk_definer;

-- Runtime role: DML on business tables only. No DDL, no ownership, no BYPASSRLS.
grant usage on schema public to nodedesk_app;
grant usage on schema app to nodedesk_app;
grant select, insert, update, delete on
  public.organizations, public.users, public.workspaces, public.organization_members,
  public.workspace_members, public.invitations, public.audit_logs, public.idempotency_records
  to nodedesk_app;
grant select on public.permissions, public.role_permissions to nodedesk_app;
grant usage, select on all sequences in schema public to nodedesk_app;
grant execute on all functions in schema app to nodedesk_app;

revoke create on schema public from public;
revoke all on schema app from public;
grant usage on schema app to nodedesk_app;
