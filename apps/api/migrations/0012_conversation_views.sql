-- NodeDesk Phase 11 — the master prompt's table list names `conversations` and
-- `messages`; the schema splits them per module (support_* and lead_*).
-- These two security_invoker views give the generic names without moving data:
-- RLS of the underlying tables still applies to the querying user.

create or replace view public.conversations
with (security_invoker = true) as
  select 'support'::text as kind, id, organization_id, workspace_id, channel, status, created_at, updated_at
  from public.support_conversations
  union all
  select 'lead'::text as kind, id, organization_id, workspace_id, channel, status, created_at, updated_at
  from public.lead_conversations;

create or replace view public.messages
with (security_invoker = true) as
  select 'support'::text as kind, id, conversation_id, organization_id, workspace_id, role, content, created_at
  from public.support_messages
  union all
  select 'lead'::text as kind, id, conversation_id, organization_id, workspace_id, role, content, created_at
  from public.lead_messages;

alter view public.conversations owner to nodedesk_owner;
alter view public.messages      owner to nodedesk_owner;

grant select on public.conversations, public.messages to nodedesk_app;
