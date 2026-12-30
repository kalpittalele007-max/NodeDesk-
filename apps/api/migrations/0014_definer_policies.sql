-- NodeDesk — cross-tenant access for the SECURITY DEFINER role, without BYPASSRLS.
--
-- The authorisation helpers (app.find_user_by_email, app.add_workspace_member,
-- app.can_access_workspace, ...) are SECURITY DEFINER and owned by
-- nodedesk_definer: they must read across tenants to work. A superuser gives
-- that role BYPASSRLS in 0001. A managed PostgreSQL (Render) administrator
-- cannot create a role with BYPASSRLS, so the same access is granted here with
-- permissive policies scoped TO nodedesk_definer only:
--
--   * no other role is affected — the tenant policies stay exactly as they are;
--   * nodedesk_definer is NOLOGIN, so nothing can connect as it;
--   * the policies are one per table, named <table>_definer_all, and auditable.
--
-- The policies are created as nodedesk_owner (the tables' owner). The migration
-- role is a member of nodedesk_owner (it created it) or a superuser.

set role nodedesk_owner;

do $$
declare
  r record;
begin
  for r in
    select c.relname
    from pg_class c
    join pg_namespace n on n.oid = c.relnamespace
    where n.nspname = 'public'
      and c.relkind = 'r'
      and c.relrowsecurity
  loop
    if not exists (
      select 1 from pg_policies
      where schemaname = 'public'
        and tablename = r.relname
        and policyname = r.relname || '_definer_all'
    ) then
      execute 'create policy ' || quote_ident(r.relname || '_definer_all')
        || ' on public.' || quote_ident(r.relname)
        || ' for all to nodedesk_definer using (true) with check (true)';
    end if;
  end loop;
end $$;

reset role;
