export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "";

// The backend address can also be set at runtime (the sign-in screen's "Server
// settings") and is kept in localStorage under this key — a build made for
// Netlify then works with any backend address.
export const API_URL_KEY = "nodedesk_api";

export function getApiUrl(): string {
  if (typeof window !== "undefined") {
    const saved = window.localStorage.getItem(API_URL_KEY);
    if (saved) return saved;
  }
  return API_URL;
}

export function setApiUrl(value: string | null) {
  if (typeof window === "undefined") return;
  if (value) window.localStorage.setItem(API_URL_KEY, value);
  else window.localStorage.removeItem(API_URL_KEY);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export const TOKEN_KEY = "nodedesk_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (typeof window === "undefined") return;
  if (token) window.localStorage.setItem(TOKEN_KEY, token);
  else window.localStorage.removeItem(TOKEN_KEY);
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const base = getApiUrl();
  if (!base) {
    throw new ApiError(0, "No backend URL is set — open Server settings on this screen and enter it.");
  }
  const token = getToken();
  const res = await fetch(`${base}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init.headers ?? {}),
    },
  });

  if (!res.ok) {
    let detail = res.statusText || "Request failed";
    try {
      const body = (await res.json()) as { detail?: string };
      if (body?.detail) detail = body.detail;
    } catch {
      /* response was not JSON */
    }
    throw new ApiError(res.status, detail);
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export type User = { id: string; email: string; full_name: string };
export type Membership = {
  organization_id: string;
  organization_name: string;
  organization_slug: string;
  role: string;
};
export type Me = { user: User; memberships: Membership[] };
export type Workspace = {
  id: string;
  organization_id: string;
  name: string;
  slug: string;
  kind: string;
  status: string;
  created_at: string;
};
export type Organization = {
  id: string;
  name: string;
  slug: string;
  role?: string | null;
  created_at: string;
};

export type Approval = {
  id: string;
  workspace_id: string;
  module: string;
  title: string;
  summary: string | null;
  proposed_action: Record<string, unknown>;
  validation: unknown[];
  risk_level: string;
  priority: string;
  status: string;
  requested_by: string;
  created_at: string;
};

export type Fact = {
  id: string;
  key: string;
  category: string;
  value: unknown;
  status: string;
  source_type: string;
  verified_at: string | null;
};

export type ExceptionItem = {
  id: string;
  category: string;
  severity: string;
  title: string;
  explanation: string;
  suggested_resolution: string | null;
  status: string;
  occurrence_count: number;
  last_seen_at: string;
};

export type InvoiceLine = {
  line_no: number;
  description: string | null;
  hsn_sac: string | null;
  quantity: number | null;
  unit_price: number | null;
  tax_rate: number | null;
  line_total: number | null;
};

export type ValidationCheck = {
  code: string;
  ok: boolean;
  severity: string;
  message: string;
};

export type Invoice = {
  id: string;
  workspace_id: string;
  document_id: string | null;
  vendor_name: string | null;
  invoice_number: string | null;
  invoice_date: string | null;
  due_date: string | null;
  currency: string | null;
  subtotal: number | null;
  tax_total: number | null;
  total: number | null;
  cgst: number | null;
  sgst: number | null;
  igst: number | null;
  gstin: string | null;
  confidence: Record<string, number>;
  evidence: Record<string, string>;
  validation: ValidationCheck[];
  validation_status: string;
  status: string;
  approval_id: string | null;
  created_at: string;
  lines: InvoiceLine[];
  document: { id: string; filename: string; content_type: string } | null;
  document_url: string | null;
};

export type KnowledgeDocument = {
  id: string;
  source_id: string | null;
  title: string;
  content_type: string;
  status: string;
  version: number;
  chunk_count: number;
  error: string | null;
  created_at: string;
};

export type RetrievedChunk = {
  chunk_id: number;
  document_id: string;
  document_title: string;
  chunk_index: number;
  content: string;
  score: number;
  similarity: number | null;
  keyword_rank: number | null;
  vector_rank: number | null;
};

export type Citation = {
  chunk_id: number;
  document_title: string | null;
  chunk_index: number | null;
  quote: string | null;
};

export type TestQueryResult = {
  question: string;
  answer: string;
  supported: boolean;
  escalate: boolean;
  escalation_reason: string | null;
  category: string;
  confidence: number;
  citations: Citation[];
  retrieved: RetrievedChunk[];
};

export type SupportMessage = {
  id: number;
  role: string;
  content: string;
  citations: Citation[];
  grounded: boolean | null;
  confidence: number | null;
  created_at: string;
};

export type Conversation = {
  id: string;
  channel: string;
  customer_ref: string | null;
  subject: string | null;
  status: string;
  assigned_to: string | null;
  created_at: string;
};

export type ConversationDetail = Conversation & { messages: SupportMessage[] };

export type Lead = {
  id: string;
  name: string | null;
  phone: string | null;
  email: string | null;
  channel: string;
  intent: string | null;
  answers: Record<string, string>;
  score: number;
  status: string;
  created_at: string;
};

export type LeadConversation = {
  id: string;
  lead_id: string;
  channel: string;
  status: string;
  offered_slots: string[];
  created_at: string;
};

export type LeadMessage = { id: number; role: string; content: string; created_at: string };

export type Appointment = {
  id: string;
  lead_id: string | null;
  contact_name: string | null;
  contact_phone: string | null;
  contact_email: string | null;
  starts_at: string;
  ends_at: string;
  timezone: string;
  status: string;
  notes: string | null;
  created_at: string;
};

export type LeadReply = {
  conversation: LeadConversation;
  lead: Lead;
  reply: string;
  offered_slots: string[];
  appointment: Appointment | null;
};

export type Availability = { timezone: string; slots: string[] };

export type WhatsAppMessage = {
  id: number;
  wa_message_id: string | null;
  phone: string;
  direction: string;
  type: string;
  body: string | null;
  template_name: string | null;
  status: string;
  error: string | null;
  created_at: string;
};

export type MonitorSource = {
  id: string;
  kind: string;
  name: string;
  url: string;
  enabled: boolean;
  interval_minutes: number;
  last_run_at: string | null;
  last_status: string;
  last_error: string | null;
  created_at: string;
};

export type MonitorChange = {
  id: number;
  source_id: string;
  source_name: string | null;
  summary: string;
  importance: string;
  meaningful: boolean;
  details: { diff?: string; changes?: string[] };
  created_at: string;
};

export type Alert = {
  id: string;
  source_id: string | null;
  change_id: number | null;
  title: string;
  body: string | null;
  severity: string;
  status: string;
  created_at: string;
};

export type ReviewReply = {
  id: string;
  source_id: string | null;
  review_text: string;
  review_ref: string | null;
  draft_text: string;
  tone: string;
  status: string;
  approval_id: string | null;
  created_at: string;
  published_at: string | null;
};

export type VoiceSettings = {
  enabled: boolean;
  greeting: string;
  voice: string;
  language: string;
  recording_disclosure: string;
  require_consent: boolean;
  transfer_number: string | null;
  max_call_seconds: number;
};

export type VoiceCall = {
  id: string;
  provider: string;
  provider_call_id: string | null;
  direction: string;
  from_number: string | null;
  to_number: string | null;
  started_at: string;
  ended_at: string | null;
  duration_seconds: number | null;
  outcome: string;
  consent: string;
  handoff: boolean;
  appointment_id: string | null;
  error: string | null;
  metrics: { ttfa_ms?: number[]; turn_ms?: number[]; turns?: number };
};

export type CallTranscript = {
  id: number;
  role: string;
  content: string;
  at_ms: number | null;
  created_at: string;
};

export type VoiceCallDetail = VoiceCall & { transcript: CallTranscript[] };

export type VoiceMetrics = {
  days: number;
  calls: number;
  answered: number;
  booked: number;
  handoff: number;
  failed: number;
  missed: number;
  consent_declined: number;
  booking_completion_rate: number;
  ttfa_p50_ms: number | null;
  ttfa_p95_ms: number | null;
  turn_p50_ms: number | null;
  turn_p95_ms: number | null;
  turns_measured: number;
};

export type Health = { status: string; score: number; reasons: string[] };

export type PortfolioCard = {
  workspace_id: string;
  name: string;
  workspace_status: string;
  active_modules: string[];
  health: Health;
  invoices_processed: number;
  appointments_booked: number;
  conversations_handled: number;
  approvals_pending: number;
  open_exceptions: number;
  ai_cost_usd: number;
  ai_requests: number;
  monthly_fee: number | null;
  currency: string | null;
  last_activity: string | null;
};

export type PortfolioSummary = {
  days: number;
  clients: number;
  active_clients: number;
  health: Record<string, number>;
  invoices_processed: number;
  appointments_booked: number;
  conversations_handled: number;
  approvals_pending: number;
  open_exceptions: number;
  ai_cost_usd: number;
  monthly_fees_recorded: number;
};

export type ExceptionSummaryRow = {
  category: string;
  exceptions: number;
  clients: number;
  has_high_severity: boolean;
  client_names: string[];
};

export type Profitability = {
  workspace_id: string;
  workspace_name: string;
  monthly_fee: number | null;
  currency: string;
  ai_cost_usd: number;
  ai_cost_local: number | null;
  margin: number | null;
  margin_note: string;
  ai_requests: number;
  human_interventions: number;
};

export type Roi = {
  workspace_id: string;
  workspace_name: string;
  days: number;
  measured: Record<string, number>;
  estimated: { assumptions: Record<string, number | null>; estimated_minutes_saved: number; estimated_hours_saved: number; estimated_cost_saved: number | null; note: string };
};

export type WorkflowStep = {
  name: string;
  kind: string;
  module: string | null;
  description: string;
  requires_approval: boolean;
  on_failure: string | null;
};

export type WorkflowDefinition = {
  trigger: string;
  trigger_detail?: string | null;
  summary?: string;
  steps: WorkflowStep[];
  approval_gates: string[];
  failure_paths: string[];
  required_integrations: string[];
  missing_configuration: string[];
  estimated_cost_per_run_micros: number;
};

export type Workflow = {
  id: string;
  name: string;
  description: string | null;
  status: string;
  version: number;
  definition: WorkflowDefinition;
  activation_approval_id: string | null;
  created_at: string;
  updated_at: string;
  versions?: { version: number; note: string | null; created_at: string }[];
};

export type Simulation = {
  id: string;
  workflow_id: string;
  scenario: string;
  passed: boolean;
  summary: string;
  steps: { name: string; kind: string; status: string; note?: string }[];
  estimated_cost_micros: number;
  created_at: string;
};

export type WorkflowRun = {
  id: string;
  workflow_id: string;
  status: string;
  is_simulation: boolean;
  replay_of: string | null;
  input: Record<string, unknown>;
  result: Record<string, unknown>;
  started_at: string;
  finished_at: string | null;
  steps?: { step_index: number; name: string; kind: string; status: string; detail: Record<string, unknown> }[];
};

export type WorkflowTemplate = {
  id: string;
  key: string;
  name: string;
  description: string | null;
  category: string;
  definition: WorkflowDefinition;
  is_builtin: boolean;
};

export type Plan = { key: string; name: string; description: string | null; monthly_price: number; currency: string; limits: Record<string, number | null> };

export type Entitlement = {
  workspace_id: string;
  name: string | null;
  plan_key: string | null;
  plan_name: string | null;
  status: string | null;
  limits: Record<string, number | null> | null;
  usage: { ai_cost_usd: number; conversations: number } | null;
};

export type Branding = {
  organization_id: string;
  display_name: string | null;
  logo_url: string | null;
  primary_color: string;
  accent_color: string;
  custom_domain: string | null;
  support_email: string | null;
  portal_enabled: boolean;
};

export type Onboarding = {
  workspace_id: string;
  steps: { key: string; label: string; done: boolean }[];
  completed: number;
  total: number;
  percent: number;
};

export type InboxItem = {
  kind: string;
  id: string;
  channel: string;
  status: string;
  subject: string | null;
  last_message: string | null;
  last_role: string | null;
  updated_at: string;
};

export type Integration = {
  id: string;
  provider: string;
  display_name: string | null;
  status: string;
  config: Record<string, unknown>;
  last_checked_at: string | null;
  created_at: string;
};
