-- NodeDesk — rotate the runtime role's password.
--
-- Runs on every deployment where NODEDESK_APP_PASSWORD is set (scripts/migrate.py
-- passes it as the session setting nodedesk.app_password). When the variable is
-- absent nothing happens, so local development keeps working.

do $$
declare
  app_pw text := nullif(current_setting('nodedesk.app_password', true), '');
begin
  if app_pw is not null and exists (select 1 from pg_roles where rolname = 'nodedesk_app') then
    execute 'alter role nodedesk_app with password ' || quote_literal(app_pw);
  end if;
end $$;
