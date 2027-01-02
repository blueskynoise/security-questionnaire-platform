// M5: AI-assisted drafting and the AI processing admin. Types mirror sqp/api/routes/generation.py and
// sqp/api/routes/processing.py. The server decides every authorization, limit and eligibility question;
// the UI only shows its decisions. No credential value ever reaches the browser: only "configured".
import { api, newIdempotencyKey } from "./api";

/** Something that stands in the way, and who or what resolves it (sqp/ai/readiness.py). */
export interface Problem {
  code: string;
  message: string;
  fix: {
    kind: "ai_settings" | "server" | "limits" | "allow" | "library" | "import" | "wait";
    subject_kind?: AccessKind;
    subject_id?: string;
  };
}
export type Blocking = Problem;

export interface Readiness {
  ready: boolean;
  destination_id: string | null;
  provider: string | null;
  model: string | null;
  problems: Problem[];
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
  /** The person can change AI settings and permissions, so fixes are offered as actions. */
  can_fix: boolean;
  readiness: Readiness;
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

/** What a result means to the person reading it (sqp/generation/outcomes.py): one per distinct next step. */
export type Category =
  | "drafted"
  | "suggested"
  | "no_match"
  | "locked"
  | "ai_not_permitted"
  | "insufficient_evidence"
  | "conflicting"
  | "needs_scope"
  | "false_premise"
  | "changed"
  | "validation_failed"
  | "provider_error"
  | "refused"
  | "stopped"
  | "skipped";

type Tone = "neutral" | "accent" | "success" | "warning" | "danger" | "info";
/** `label` heads the result, `short` is its badge in the list, `next` says what to do about it. */
export const CATEGORY: Record<Category, { label: string; short: string; tone: Tone; next: string }> = {
  drafted: { label: "AI draft", short: "AI draft", tone: "accent", next: "Check it against the statements it cites, then approve." },
  suggested: { label: "AI suggestion", short: "Suggestion", tone: "info", next: "Your answer was not changed. Use the suggestion or dismiss it." },
  no_match: { label: "No matching statement", short: "No match", tone: "neutral", next: "Nothing approved covers this yet. Answer it yourself; on approval you can keep the answer for reuse." },
  locked: { label: "The match can't be used here", short: "Match locked", tone: "warning", next: "See what is missing under Library, fix the statement or this questionnaire's details, then try again." },
  ai_not_permitted: { label: "AI may not read a matching statement", short: "AI not permitted", tone: "warning", next: "You can still insert it yourself from Library, or ask an administrator to allow it for AI." },
  insufficient_evidence: { label: "The statements don't answer this", short: "Not covered", tone: "warning", next: "Insert a close statement and adapt it, or answer it yourself." },
  conflicting: { label: "Approved statements disagree", short: "Conflict", tone: "danger", next: "Decide which one applies before answering, and correct the other." },
  needs_scope: { label: "The question is unclear", short: "Needs clarifying", tone: "warning", next: "It can mean different things. Ask the customer, or answer for the reading you choose and say so." },
  false_premise: { label: "The question assumes something untrue", short: "Check the premise", tone: "warning", next: "Answer by correcting the assumption." },
  changed: { label: "The library changed while drafting", short: "Try again", tone: "warning", next: "A statement stopped being usable before the draft was saved. Draft it again." },
  validation_failed: { label: "Draft discarded by the checks", short: "Draft discarded", tone: "warning", next: "The AI's answer wasn't properly supported, so it was not kept. Try again or answer it yourself." },
  provider_error: { label: "The AI service failed", short: "AI error", tone: "danger", next: "Nothing was saved. Try again." },
  refused: { label: "The AI declined to answer", short: "AI declined", tone: "warning", next: "Answer it yourself." },
  stopped: { label: "Not attempted", short: "Not attempted", tone: "neutral", next: "The run ended first. Draft it again when you're ready." },
  skipped: { label: "Skipped", short: "Skipped", tone: "neutral", next: "It was already resolved or changed." },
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
  choice_needs_review: "Pick the response yourself: the AI's choice isn't one the form accepts",
  citation_withdrawn: "A statement it cited stopped being usable and was removed",
  knowledge_withheld: "Another matching statement was left out because AI may not read it",
  cited_limitations: "A cited statement has limits the draft may not mention",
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
  category: Category;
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
    closer_ineligible?: number;
    closer_ineligible_reasons?: string[];
    withheld?: number;
  };
  cited: CitedStatement[];
  /** The best matches the AI read, when it left the question unanswered. */
  closest: CitedStatement[];
  considered_count: number;
  suggestion: { choice: string | null; text: string | null; base_version_id: string | null } | null;
  answer_version_id: string | null;
  applied: boolean;
  input_tokens: number | null;
  output_tokens: number | null;
  updated_at: string;
}

export interface GenResults {
  results: GenResult[];
  /** Questions a run in progress has still to draft: their earlier result no longer stands. */
  pending: string[];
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
  results: (qn: string) => api<GenResults>(`/api/generation/questionnaires/${qn}/results`),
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
  /** As set in AI settings; null when only the deployment's limit applies. */
  workspace_limit_usd: number | null;
  basis: string;
}

export interface AISettings {
  monthly_limit_usd: number | null;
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
  standing: Record<string, string[]>;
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

// --- One setup, and access by name -----------------------------------------------------------------------

export type Purpose = "answers" | "library";
export const PROVIDER_LABEL: Record<string, string> = { anthropic: "Anthropic", deterministic: "Built-in test provider (no AI)" };

export interface Setup {
  connection: {
    id: string;
    provider: string;
    model: string;
    credential_ref: string | null;
    key_configured: boolean;
    last_check: { ok: boolean; code: string | null; message: string; at: string } | null;
    last_success_at: string | null;
  } | null;
  purposes: Record<Purpose, boolean>;
  /** On, but covering only what was allowed item by item: nothing added since is read. */
  one_by_one: Record<Purpose, boolean>;
  /** Whether AI may read approved statements for customers under NDA. Independent of who they may be shared with. */
  include_nda: boolean;
  readiness: Record<Purpose, Readiness>;
  usage: Usage;
  pending: { version: number; created_by: string | null; mine: boolean; summary: string[] } | null;
  can: { manage: boolean; connection: boolean; limits: boolean };
  options: { providers: string[]; models: Record<string, string[]>; prices: Record<string, { input_per_mtok: number; output_per_mtok: number }> };
}

export type AccessKind = "import_batch" | "questionnaire" | "knowledge_item" | "question" | "answer_version" | "proposal" | "cluster";

export interface AccessEntry {
  kind: AccessKind;
  id: string;
  title: string;
  detail: string;
  state: "allowed" | "stopped" | "not_included";
  reads: Partial<Record<Purpose, boolean>>;
  reason: string | null;
  changed_at: string | null;
  changed_by: string | null;
}

/** Why AI may, or may not, read one statement: the AI settings for its kind, or a decision about this one. */
export type AccessRule = "policy" | "allowed_itself" | "nda" | "internal" | "restricted" | "undecided" | "one_by_one" | "not_approved";

export interface Access {
  imports: AccessEntry[];
  questionnaires: AccessEntry[];
  questionnaires_total: number;
  statements: { approved: number; /** Null while AI is off, or when there are too many to count. */ usable: number | null; stopped: AccessEntry[] };
  other_holds: AccessEntry[];
}

export interface ActivityRow {
  run_id: string | null;
  workload: string;
  at: string;
  requests: number;
  not_completed: number;
  estimated_usd: number;
  model: string;
  questionnaire_id: string | null;
  title: string | null;
}

export const AI_KEY = ["ai-admin"] as const;

export const aiAdminApi = {
  setup: () => api<Setup>("/api/processing/setup"),
  saveSetup: (body: { provider: string; model: string; credential_ref: string | null; answers: boolean; library: boolean; include_nda: boolean; confirm: boolean; confirmed_version?: number }) =>
    api<{ status: string; version: number | null }>("/api/processing/setup", { method: "PUT", body }),
  testConnection: () => api<{ ok: boolean; message: string }>("/api/processing/setup/test", { method: "POST" }),
  access: () => api<Access>("/api/processing/access"),
  accessOf: (kind: AccessKind, id: string) => api<AccessEntry & { ai_on: boolean; can_allow: boolean; can_stop: boolean; rule: AccessRule | null }>(`/api/processing/access/${kind}/${id}`),
  stop: (kind: AccessKind, id: string, reason: string | null) => api<unknown>("/api/processing/access/stop", { method: "POST", body: { kind, id, reason } }),
  /** The person has just confirmed, by pressing a button that says what it allows. */
  allow: (kind: AccessKind, id: string) => api<unknown>("/api/processing/access/allow", { method: "POST", body: { kind, id, confirm: true } }),
  activity: () => api<ActivityRow[]>("/api/processing/activity?limit=10"),
  status: () => api<AIStatus>("/api/processing/ai-status"),
  policy: () => api<PolicyResponse>("/api/processing/policy"),
  decisions: () => api<Decision[]>("/api/processing/decisions?limit=100"),
  usage: () => api<UsageRow[]>("/api/processing/usage?limit=100"),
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
    standing?: Record<string, string[]>;
    confirm_expansion: boolean;
  }) => api<Policy>("/api/processing/policy", { method: "POST", body }),
  approvePolicy: (v: number) => api<Policy>(`/api/processing/policy/${v}/approve`, { method: "POST" }),
  rejectPolicy: (v: number) => api<Policy>(`/api/processing/policy/${v}/reject`, { method: "POST" }),
  suspend: (note: string | null) => api<Policy>("/api/processing/suspend", { method: "POST", body: { note } }),
  saveSettings: (ai: Partial<AISettings>) => api<unknown>("/api/settings", { method: "PATCH", body: { settings: { ai } } }),
};

export function usd(n: number | null | undefined): string {
  if (n == null) return "—";
  return n < 0.01 && n > 0 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`;
}
