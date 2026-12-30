-- NodeDesk Phase 3 — Module 1: Invoice & Document Processor
-- documents · invoices · invoice_lines · invoice_extractions (processing history)
--
-- Applied by the bootstrap/superuser role only (see scripts/migrate.py).

-- ---------------------------------------------------------------------------
-- Uploaded source documents
-- ---------------------------------------------------------------------------

create table if not exists public.documents (
  id             uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id   uuid not null references public.workspaces(id) on delete cascade,
  filename       text not null,
  content_type   text not null,
  size_bytes     bigint not null,
  storage_key    text not null unique,
  kind           text not null default 'invoice' check (kind in ('invoice', 'receipt', 'other')),
  status         text not null default 'uploaded'
                 check (status in ('uploaded', 'processing', 'extracted', 'needs_review', 'validated', 'failed')),
  uploaded_by    uuid references public.users(id),
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Extracted invoice (one per document)
-- ---------------------------------------------------------------------------

create table if not exists public.invoices (
  id                uuid primary key default gen_random_uuid(),
  organization_id   uuid not null references public.organizations(id) on delete cascade,
  workspace_id      uuid not null references public.workspaces(id) on delete cascade,
  document_id       uuid references public.documents(id) on delete set null,
  vendor_name       text,
  invoice_number    text,
  invoice_date      date,
  due_date          date,
  currency          text,
  subtotal          numeric(14, 2),
  tax_total         numeric(14, 2),
  total             numeric(14, 2),
  cgst              numeric(14, 2),
  sgst              numeric(14, 2),
  igst              numeric(14, 2),
  gstin             text,
  confidence        jsonb not null default '{}'::jsonb,   -- per-field model confidence (never proof)
  evidence          jsonb not null default '{}'::jsonb,   -- quoted source snippet per field
  validation        jsonb not null default '[]'::jsonb,   -- deterministic check results
  validation_status text not null default 'not_run' check (validation_status in ('not_run', 'passed', 'issues')),
  status            text not null default 'extracted'
                    check (status in ('extracted', 'needs_review', 'validated', 'rejected')),
  approval_id       uuid references public.approval_requests(id) on delete set null,
  reviewed_by       uuid references public.users(id),
  reviewed_at       timestamptz,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now()
);

create table if not exists public.invoice_lines (
  id             uuid primary key default gen_random_uuid(),
  invoice_id     uuid not null references public.invoices(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id   uuid not null references public.workspaces(id) on delete cascade,
  line_no        integer not null,
  description    text,
  hsn_sac        text,
  quantity       numeric(14, 3),
  unit_price     numeric(14, 2),
  tax_rate       numeric(6, 2),
  line_total     numeric(14, 2),
  created_at     timestamptz not null default now(),
  unique (invoice_id, line_no)
);

-- Processing history: one row per extraction attempt (AI output kept verbatim).
create table if not exists public.invoice_extractions (
  id             bigserial primary key,
  invoice_id     uuid references public.invoices(id) on delete cascade,
  document_id    uuid references public.documents(id) on delete cascade,
  organization_id uuid not null references public.organizations(id) on delete cascade,
  workspace_id   uuid not null references public.workspaces(id) on delete cascade,
  attempt        integer not null default 1,
  provider       text,
  model          text,
  input_mode     text not null default 'text' check (input_mode in ('text', 'image', 'pdf_image')),
  raw_output     jsonb,
  confidence     jsonb,
  validation     jsonb,
  status         text not null default 'succeeded' check (status in ('succeeded', 'failed')),
  error          text,
  created_at     timestamptz not null default now()
);

create index if not exists documents_workspace_created_idx on public.documents (workspace_id, created_at desc);
create index if not exists invoices_workspace_status_idx on public.invoices (workspace_id, status, created_at desc);
create index if not exists invoices_workspace_number_idx on public.invoices (workspace_id, invoice_number);
create index if not exists invoice_lines_invoice_idx on public.invoice_lines (invoice_id, line_no);
create index if not exists invoice_extractions_invoice_idx on public.invoice_extractions (invoice_id, attempt);

-- ---------------------------------------------------------------------------
-- Row Level Security
-- ---------------------------------------------------------------------------

alter table public.documents           enable row level security;
alter table public.documents           force  row level security;
alter table public.invoices            enable row level security;
alter table public.invoices            force  row level security;
alter table public.invoice_lines       enable row level security;
alter table public.invoice_lines       force  row level security;
alter table public.invoice_extractions enable row level security;
alter table public.invoice_extractions force  row level security;

create policy documents_select on public.documents
  for select using (app.can_access_workspace(workspace_id));
create policy documents_insert on public.documents
  for insert with check (app.can_access_workspace(workspace_id));
create policy documents_update on public.documents
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

create policy invoices_select on public.invoices
  for select using (app.can_access_workspace(workspace_id));
create policy invoices_insert on public.invoices
  for insert with check (app.can_access_workspace(workspace_id));
create policy invoices_update on public.invoices
  for update using (app.can_access_workspace(workspace_id))
  with check (app.can_access_workspace(workspace_id));

create policy invoice_lines_select on public.invoice_lines
  for select using (app.can_access_workspace(workspace_id));
create policy invoice_lines_insert on public.invoice_lines
  for insert with check (app.can_access_workspace(workspace_id));
create policy invoice_lines_delete on public.invoice_lines
  for delete using (app.can_access_workspace(workspace_id));

-- Processing history is append-only: SELECT + INSERT only.
create policy invoice_extractions_select on public.invoice_extractions
  for select using (app.can_access_workspace(workspace_id));
create policy invoice_extractions_insert on public.invoice_extractions
  for insert with check (app.can_access_workspace(workspace_id));

-- ---------------------------------------------------------------------------
-- Ownership and grants
-- ---------------------------------------------------------------------------

alter table public.documents            owner to nodedesk_owner;
alter table public.invoices             owner to nodedesk_owner;
alter table public.invoice_lines        owner to nodedesk_owner;
alter table public.invoice_extractions  owner to nodedesk_owner;

alter sequence public.invoice_extractions_id_seq owner to nodedesk_owner;

grant select, insert, update, delete on
  public.documents, public.invoices, public.invoice_lines, public.invoice_extractions
  to nodedesk_app;

grant usage, select on all sequences in schema public to nodedesk_app;
grant usage, select on all sequences in schema public to nodedesk_definer;
