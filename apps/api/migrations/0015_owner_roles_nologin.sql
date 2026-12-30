-- Object ownership and SECURITY DEFINER roles are never application login
-- principals. Harden databases created before 0001 declared nodedesk_owner
-- as NOLOGIN.
alter role nodedesk_owner nologin;
alter role nodedesk_definer nologin;
