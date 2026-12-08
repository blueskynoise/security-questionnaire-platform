// M5: AI-assisted drafting and the AI processing admin. Types mirror sqp/api/routes/generation.py and
// sqp/api/routes/processing.py. The server decides every authorization, limit and eligibility question;
// the UI only shows its decisions. No credential value ever reaches the browser: only "configured".
import { api, newIdempotencyKey } from "./api";

export interface Blocking {
  code: string;
  message: string;
}

export interface GenDestination {
  id: string;
  name: string;
  provider: string;
  model: string;
  ready: boolean;
  blocking: Blocking[];
}

export type RunStatus = "queued" | "running" | "cancelling" | "cancelled" | "completed" | "failed";

export interface Run {
  id: string;
  questionnaire_id: string;
  scope: "one" | "selected" | "unresolved";
  status: RunStatus;
  model: string;
  total: number;
  done: number;
  counts: Record<string, number>;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  finished_at: string | null;
}

export const ACTIVE_RUN: RunStatus[] = ["queued", "running", "cancelling"];

export interface GenStatus {
  can_generate: boolean;
  destinations: GenDestination[];
  default_destination_id: string | null;
  latest_run: Run | null;
  usage: { month_estimated_usd: number; monthly_limit_usd: number };
}

export type Outcome =
  | "pending"
  | "drafted"
  | "suggested"
  | "insufficient"
  | "skipped"
  | "not_authorized"
  | "refused"
  | "failed"
  | "budget"
  | "cancelled";

export const OUTCOME_LABEL: Record<Outcome, { label: string; tone: "neutral" | "accent" | "success" | "warning" | "danger" | "info" }> = {
  pending: { label: "Pending", tone: "neutral" },
  drafted: { label: "AI draft saved", tone: "accent" },
  suggested: { label: "AI suggestion", tone: "info" },
  insufficient: { label: "Not enough knowledge", tone: "warning" },
  skipped: { label: "Skipped", tone: "neutral" },
  not_authorized: { label: "Not authorized for AI", tone: "warning" },
  refused: { label: "Provider declined", tone: "warning" },
  failed: { label: "Failed", tone: "danger" },
  budget: { label: "Stopped by limit", tone: "warning" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

export const FLAG_LABEL: Record<string, string> = {
  unknown_citation: "Cited something it was not given (removed)",
  uncited: "No citation: check every statement",
  empty_answer: "No answer text",
  unsupported_number: "Contains a number not in the cited knowledge",
  stronger_assertion: "Asserts more strongly than the knowledge (always, all, guaranteed…)",
  new_commitment: "May promise something new (will, commit, agree…)",
  long_answer: "Longer than the template allows",
  partial_support: "The knowledge covers only part of the question",
  false_premise: "The question may assume something the knowledge contradicts",
  unrecognized_customer_reference: "Mentions an identifier the knowledge does not",
};

export interface CitedStatement {
  revision_id: string;
  eligible: boolean;
  labels: string[];
  item_id?: string;
  display_id?: string;
  rev?: number;
  statement?: string;
  limitations?: string | null;
}

export interface GenResult {
  id: string;
  run_id: string;
  question_id: string;
  outcome: Outcome;
  reason: string | null;
  explanation: string | null;
  flags: string[];
  model_status: string | null;
  retrieval: {
    method?: string;
    eligible?: number;
    ineligible?: number;
    ineligible_reasons?: string[];
    candidates?: number | null;
    eligible_total?: number | null;
    ranking_limit_applied?: boolean | null;
    discovery_complete?: boolean | null;
  };
  cited: CitedStatement[];
  considered_count: number;
  suggestion: { choice: string | null; text: string | null; base_version_id: string | null } | null;
  answer_version_id: string | null;
  applied: boolean;
  input_tokens: number | null;
  output_tokens: number | null;
  updated_at: string;
}

export interface Metrics {
  observed: Record<string, unknown>;
  derived: Record<string, number | null>;
  notes: string[];
}

export const GEN_KEY = ["generation"] as const;

export const generationApi = {
  status: (qn: string) => api<GenStatus>(`/api/generation/status/${qn}`),
  start: (body: { questionnaire_id: string; scope: Run["scope"]; question_ids?: string[]; destination_id: string }) =>
    api<Run>("/api/generation/runs", { method: "POST", body, idempotencyKey: newIdempotencyKey() }),
  run: (id: string) => api<Run>(`/api/generation/runs/${id}`),
  cancel: (id: string) => api<Run>(`/api/generation/runs/${id}/cancel`, { method: "POST" }),
  results: (qn: string) => api<{ results: GenResult[] }>(`/api/generation/questionnaires/${qn}/results`),
  apply: (id: string, base_version_id: string | null) =>
    api<unknown>(`/api/generation/results/${id}/apply`, { method: "POST", body: { base_version_id } }),
  dismiss: (id: string) => api<void>(`/api/generation/results/${id}/dismiss`, { method: "POST" }),
  metrics: (qn?: string) => api<Metrics>(`/api/generation/metrics${qn ? `?questionnaire_id=${qn}` : ""}`),
};

// --- AI processing admin -------------------------------------------------------------------------------

export interface AdminDestination {
  id: string;
  name: string;
  provider: string;
  model: string;
  status: "enabled" | "disabled";
  credential_ref: string | null;
  credential_configured: boolean;
  authorized_workloads: string[];
  authorization_lapsed: boolean;
  price_known: boolean;
  generation_blocking: Blocking[];
}

export interface Usage {
  month_estimated_usd: number;
  day_estimated_usd: number;
  day_requests: number;
  attempts_with_unknown_usage: number;
  reported_input_tokens: number;
  reported_output_tokens: number;
  monthly_limit_usd: number;
  daily_limit_usd: number | null;
  max_requests_per_day: number;
  deployment_ceiling_usd: number;
  basis: string;
}

export interface AISettings {
  monthly_limit_usd: number;
  daily_limit_usd: number | null;
  max_requests_per_day: number;
  max_output_tokens: number;
  effort: "low" | "medium" | "high";
  max_questions_per_run: number;
}

export interface AIStatus {
  destinations: AdminDestination[];
  policy: { version: number; mode: string } | null;
  usage: Usage;
  stale_reservations: number;
  settings: AISettings;
  selectable_models: string[];
  providers: string[];
  credential_refs: string[];
  prices: Record<string, { input_per_mtok: number; output_per_mtok: number }>;
}

export interface Policy {
  version: number;
  status: string;
  mode: string;
  sensitivity: string;
  identifiers: string;
  dual_approval: boolean;
  destinations: Record<string, { workloads: string[]; config_digest: string }>;
  change: string | null;
  note: string | null;
  created_by: string | null;
  approved_by: string | null;
  created_at: string;
  effective_at: string | null;
}

export interface PolicyResponse {
  current: Policy | null;
  effective_mode: string;
  versions: Policy[];
}

export interface Decision {
  id: string;
  decided_at: string;
  workload: string;
  destination_id: string | null;
  policy_version: number | null;
  outcome: string;
  reasons: string[];
  items: { kind?: string; id?: string; allowed?: boolean; reasons?: string[]; [k: string]: unknown }[];
  caller_ref: string | null;
  attempt: number;
}

export interface UsageRow {
  id: string;
  created_at: string;
  workload: string;
  provider: string;
  model: string;
  status: string;
  cost_basis: string;
  estimated_usd: number;
  reserved_usd: number;
  input_tokens: number | null;
  output_tokens: number | null;
  usage_reported: boolean;
  error_code: string | null;
  duration_ms: number | null;
}

export interface Hold {
  subject_kind: string;
  subject_id: string;
  active: boolean;
  reason: string | null;
  created_at: string;
}

export const WORKLOADS = ["generation", "interpretation", "validation", "normalization", "embeddings", "sme_translation"] as const;

export const AI_KEY = ["ai-admin"] as const;

export const aiAdminApi = {
  status: () => api<AIStatus>("/api/processing/ai-status"),
  policy: () => api<PolicyResponse>("/api/processing/policy"),
  decisions: () => api<Decision[]>("/api/processing/decisions?limit=100"),
  usage: () => api<UsageRow[]>("/api/processing/usage?limit=100"),
  holds: () => api<Hold[]>("/api/processing/holds"),
  saveDestination: (
    id: string | null,
    body: { name: string; provider: string; model: string; credential_ref: string | null; status: "enabled" | "disabled"; region?: string | null; retention_terms?: string | null },
  ) => api<unknown>(id ? `/api/processing/destinations/${id}` : "/api/processing/destinations", { method: id ? "PUT" : "POST", body }),
  proposePolicy: (body: {
    mode: string;
    sensitivity?: string;
    identifiers?: string;
    dual_approval?: boolean;
    destinations: Record<string, string[]>;
    note?: string | null;
    confirm_expansion: boolean;
  }) => api<Policy>("/api/processing/policy", { method: "POST", body }),
  approvePolicy: (v: number) => api<Policy>(`/api/processing/policy/${v}/approve`, { method: "POST" }),
  rejectPolicy: (v: number) => api<Policy>(`/api/processing/policy/${v}/reject`, { method: "POST" }),
  suspend: (note: string | null) => api<Policy>("/api/processing/suspend", { method: "POST", body: { note } }),
  bulkSources: (subject_kind: "import_batch" | "questionnaire", workloads: string[] | null, confirm: boolean) =>
    api<{ authorized: number; already: number }>("/api/processing/sources/bulk", { method: "POST", body: { subject_kind, workloads, confirm } }),
  bulkKnowledge: (confirm: boolean) =>
    api<{ authorized: number; already: number; items: number; not_externally_disclosable?: number }>("/api/processing/records/bulk-knowledge", { method: "POST", body: { confirm } }),
  sourceRevoke: (subject_kind: "import_batch" | "questionnaire", subject_id: string, reason: string | null) =>
    api<unknown>("/api/processing/sources/revoke", { method: "POST", body: { subject_kind, subject_id, reason } }),
  hold: (subject_kind: string, subject_id: string, reason: string | null) =>
    api<unknown>("/api/processing/holds", { method: "POST", body: { subject_kind, subject_id, reason } }),
  release: (subject_kind: string, subject_id: string, confirm: boolean) =>
    api<unknown>("/api/processing/holds/release", { method: "POST", body: { subject_kind, subject_id, reason: null, confirm } }),
  saveSettings: (ai: Partial<AISettings>) => api<unknown>("/api/settings", { method: "PATCH", body: { settings: { ai } } }),
};

export function usd(n: number | null | undefined): string {
  if (n == null) return "—";
  return n < 0.01 && n > 0 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`;
}
