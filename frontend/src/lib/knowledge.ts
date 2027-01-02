// M4: governed knowledge corpus. Types mirror sqp/knowledge (read.py, retrieval.py); the server decides
// everything (eligibility, visibility, approvals). The UI only explains its decisions.
import { api } from "./api";

export type ItemStatus = "draft" | "approved" | "suspended" | "archived" | "rejected";
export type Applicability = "unknown" | "general" | "scoped" | "customer_specific";
export type Disclosure = "unknown" | "external" | "nda" | "internal" | "restricted";
export type NdaRule = "unknown" | "any_customer_with_nda" | "listed_customers" | "case_by_case";
export type FreshnessState = "current" | "due_soon" | "stale" | "never_verified";
export type Maintenance = "on_demand" | "maintained";
export type Persistence = "archive_only" | "reuse_on_demand" | "promote" | "update_existing";

export interface Freshness {
  state: FreshnessState;
  stale: boolean;
  last_verified_at: string | null;
  review_due_at: string | null;
  interval_days: number;
  interval_source: "item" | "workspace";
}

export interface Readiness {
  ready: boolean;
  blockers: string[];
  labels: string[];
  /** Conditions that depend on the questionnaire (customer, NDA, scope, grants). */
  conditions: string[];
}

export interface PersonRef {
  id: string;
  name: string;
}

export interface ItemSummary {
  id: string;
  display_id: string;
  status: ItemStatus;
  statement: string;
  pending_statement: string | null;
  disclosure: Disclosure;
  applicability: Applicability;
  maintenance: Maintenance;
  topic: string | null;
  owner: PersonRef | null;
  approvals: { accuracy: boolean; disclosure: boolean };
  latest_revision_id: string;
  approved_revision_id: string | null;
  open_flags: number;
  freshness: Freshness;
  readiness: Readiness;
  version: number;
  updated_at: string;
}

export interface ListResult {
  items: ItemSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface Revision {
  id: string;
  rev: number;
  statement: string;
  assertion_kind: string | null;
  applicability: Applicability;
  scopes: { id: string; name: string }[];
  customer_refs: string[];
  disclosure: Disclosure;
  nda_authorization: NdaRule;
  nda_customer_refs: string[];
  disclosure_restrictions: string | null;
  limitations: string | null;
  change_reason: string | null;
  author_id: string | null;
  created_at: string;
}

export interface RevisionWithApprovals extends Revision {
  author: string | null;
  is_latest: boolean;
  is_approved: boolean;
  approvals: { accuracy: string[]; disclosure: string[]; accuracy_ids: string[]; disclosure_ids: string[] };
}

export interface Source {
  id: string;
  type: "historical_answer" | "live_answer" | "proposal" | "knowledge_item" | "note";
  visible: boolean;
  label: string;
  added_at: string;
  via_item_id: string | null;
  note?: string | null;
  text?: string | null;
  choice?: string | null;
  question?: string | null;
  customer?: string | null;
  questionnaire?: string | null;
  questionnaire_id?: string | null;
  question_id?: string | null;
  verified?: boolean;
  status?: string | null;
  ref?: string | null;
}

export interface ItemDetail {
  id: string;
  display_id: string;
  status: ItemStatus;
  status_reason: string | null;
  maintenance: Maintenance;
  topic: string | null;
  owner: PersonRef | null;
  review_interval_days: number | null;
  version: number;
  created_at: string;
  created_by: string | null;
  consolidated_into: { id: string; display_id: string } | null;
  suggested_customer: string | null;
  latest_revision_id: string | null;
  /** Restricted revisions left out for a reader without restricted access. */
  hidden_revisions: number;
  approved_revision_id: string | null;
  freshness: Freshness;
  readiness: Readiness;
  separation: { required_always: boolean; required_for: string[] };
  revisions: RevisionWithApprovals[];
  decisions: {
    id: string;
    revision_id: string;
    rev: number | null;
    kind: "accuracy" | "disclosure";
    decision: "approved" | "rejected";
    approver: string | null;
    comment: string | null;
    carried: boolean;
    created_at: string;
  }[];
  sources: Source[];
  flags: {
    id: string;
    trigger: string;
    note: string | null;
    opened_at: string;
    opened_by: string | null;
    resolved_at: string | null;
    resolution: string | null;
    resolved_by: string | null;
  }[];
  relations: {
    id: string;
    kind: string;
    note: string | null;
    item: { id: string | null; display_id: string | null; status: string | null; statement: string | null; visible: boolean };
    decided_by: string | null;
    created_at: string;
  }[];
  usage: {
    answer_version_id: string;
    question_id: string;
    question: string;
    questionnaire_id: string;
    questionnaire: string;
    customer: string | null;
    at: string;
  }[];
  grants: { id: string; revision_id: string; questionnaire_id: string; questionnaire: string; reason: string | null }[];
  latest: Revision | null;
  approved: Revision | null;
}

export interface Summary {
  by_status: Record<ItemStatus, number>;
  approved_stale: number;
  pending_revisions: number;
  maintained_unowned: number;
  flagged: number;
  /** Approved statements kept out of answers because another approved one says otherwise. */
  contradicting: number;
  /** Suggestions accepted before review led straight to a statement, and not added yet. */
  accepted_unadded: number;
  freshness: { on_demand_days: number; maintained_days: number };
}

export interface RelatedItem {
  id: string;
  display_id: string;
  status: ItemStatus;
  latest_revision_id: string;
  statement: string;
  disclosure: Disclosure;
  applicability: Applicability;
  score: number;
  label: "possible_duplicate" | "potential_conflict" | "related";
}

export interface RetrievalResult {
  eligible: {
    item_id: string;
    display_id: string;
    revision_id: string;
    rev: number;
    statement: string;
    limitations: string | null;
    disclosure: Disclosure;
    applicability: Applicability;
    /** It rests on answers to this same question. */
    asked_before: boolean;
  }[];
  ineligible: {
    item_id: string;
    display_id: string;
    revision_id: string;
    statement: string;
    reasons: string[];
    labels: string[];
    /** Written down with the statement: what to check before it is shared. */
    sharing_conditions: string | null;
    /** Only permission for this one questionnaire is missing. */
    allowable: boolean;
  }[];
}

export interface Citation {
  item_id: string;
  display_id: string;
  revision_id: string;
  rev: number;
  statement: string;
  current: boolean;
}

export interface RevisionBody {
  statement: string;
  assertion_kind?: string | null;
  applicability: Applicability;
  scope_ids: string[];
  customer_refs: string[];
  disclosure: Disclosure;
  nda_authorization: NdaRule;
  nda_customer_refs: string[];
  disclosure_restrictions: string | null;
  limitations: string | null;
}

export interface ListParams {
  q?: string;
  status?: ItemStatus[];
  disclosure?: Disclosure[];
  freshness?: FreshnessState | "";
  maintenance?: Maintenance | "";
  owner?: string;
  topic?: string;
  /** Drafts, and changes to approved statements. */
  awaiting_approval?: boolean;
  flagged?: boolean;
  contradicting?: boolean;
  sort?: "updated" | "id" | "stale" | "relevance";
  limit?: number;
}

export const KNOWLEDGE_KEY = ["knowledge"] as const;

function qs(p: ListParams): string {
  const u = new URLSearchParams();
  if (p.q) u.set("q", p.q);
  p.status?.forEach((s) => u.append("status", s));
  p.disclosure?.forEach((d) => u.append("disclosure", d));
  if (p.freshness) u.set("freshness", p.freshness);
  if (p.maintenance) u.set("maintenance", p.maintenance);
  if (p.owner) u.set("owner", p.owner);
  if (p.topic) u.set("topic", p.topic);
  if (p.awaiting_approval) u.set("awaiting_approval", "true");
  if (p.flagged) u.set("flagged", "true");
  if (p.contradicting) u.set("contradicting", "true");
  if (p.sort) u.set("sort", p.sort);
  u.set("limit", String(p.limit ?? 200));
  return u.toString();
}

const post = <T,>(path: string, body: unknown) => api<T>(path, { method: "POST", body });

export const knowledgeApi = {
  list: (p: ListParams) => api<ListResult>(`/api/knowledge?${qs(p)}`),
  summary: () => api<Summary>("/api/knowledge/summary"),
  get: (id: string) => api<ItemDetail>(`/api/knowledge/${id}`),
  historicalConflicts: (id: string) =>
    api<{ items: { kind: string; detail: string; historical: true }[] }>(`/api/knowledge/${id}/historical-conflicts`),
  related: (statement: string, exclude_item_id?: string) =>
    post<{ heuristic: true; items: RelatedItem[] }>("/api/knowledge/related", { statement, exclude_item_id }),
  create: (body: RevisionBody & { maintenance: Maintenance; topic?: string | null; note?: string | null; review_interval_days?: number | null }) =>
    post<ItemDetail>("/api/knowledge", body),
  fromAccepted: () => post<{ created: number }>("/api/knowledge/from-accepted", {}),
  fromHistory: (answer_version_ids: string[], revision: Partial<RevisionBody> & { statement: string }) =>
    post<ItemDetail>("/api/knowledge/from-history", { answer_version_ids, revision }),
  revise: (id: string, body: RevisionBody & { base_revision_id: string; change_reason?: string | null }) =>
    post<ItemDetail>(`/api/knowledge/${id}/revisions`, body),
  decide: (id: string, body: { revision_id: string; kind: "accuracy" | "disclosure"; decision: "approved" | "rejected"; comment?: string }) =>
    post<ItemDetail>(`/api/knowledge/${id}/decisions`, body),
  patch: (id: string, body: { version: number; set: string[]; owner_id?: string | null; maintenance?: Maintenance; review_interval_days?: number | null; topic?: string | null }) =>
    api<ItemDetail>(`/api/knowledge/${id}`, { method: "PATCH", body }),
  suspend: (id: string, reason: string) => post<ItemDetail>(`/api/knowledge/${id}/suspend`, { reason }),
  reinstate: (id: string, reason?: string) => post<ItemDetail>(`/api/knowledge/${id}/reinstate`, { reason }),
  archive: (id: string, reason?: string) => post<ItemDetail>(`/api/knowledge/${id}/archive`, { reason }),
  reactivate: (id: string, reason?: string) => post<ItemDetail>(`/api/knowledge/${id}/reactivate`, { reason }),
  verify: (id: string, reason?: string) => post<ItemDetail>(`/api/knowledge/${id}/verify`, { reason }),
  consolidate: (id: string, item_ids: string[], reason?: string) =>
    post<ItemDetail>(`/api/knowledge/${id}/consolidate`, { item_ids, reason }),
  flag: (id: string, trigger: string, note?: string) => post<ItemDetail>(`/api/knowledge/${id}/flags`, { trigger, note }),
  resolveFlag: (flagId: string, resolution: string, note?: string) =>
    post<ItemDetail>(`/api/knowledge/flags/${flagId}/resolve`, { resolution, note }),
  relate: (item_a_id: string, item_b_id: string, kind: string, note?: string) =>
    post<{ id: string; kind: string }>("/api/knowledge/relations", { item_a_id, item_b_id, kind, note }),
  withdrawRelation: (id: string) => post<{ ok: true }>(`/api/knowledge/relations/${id}/withdraw`, {}),
  grant: (revision_id: string, questionnaire_id: string, reason?: string) =>
    post<{ id: string }>("/api/knowledge/grants", { revision_id, questionnaire_id, reason }),
  revokeGrant: (id: string) => post<{ ok: true }>(`/api/knowledge/grants/${id}/revoke`, {}),
  bulk: (ids: string[], action: "suspend" | "archive" | "verify", reason?: string) =>
    post<{ done: string[]; skipped: { id: string; code: string; message: string }[] }>("/api/knowledge/bulk", { ids, action, reason }),
  forQuestionnaire: (qid: string, q: string) =>
    api<RetrievalResult>(`/api/knowledge/for-questionnaire/${qid}?q=${encodeURIComponent(q.slice(0, 2000))}`),
  insert: (questionId: string, base_version_id: string | null, revision_ids: string[]) =>
    post<{ question: unknown }>(`/api/questions/${questionId}/insert-knowledge`, { base_version_id, revision_ids }),
};

export const STATUS_LABELS: Record<ItemStatus, string> = {
  draft: "Draft",
  approved: "Approved",
  suspended: "Suspended",
  archived: "Archived",
  rejected: "Rejected",
};

export const APPLICABILITY_LABELS: Record<Applicability, string> = {
  unknown: "Not decided",
  general: "Everything",
  scoped: "Some products",
  customer_specific: "One customer",
};

export const DISCLOSURE_LABELS: Record<Disclosure, string> = {
  unknown: "Not decided",
  external: "Anyone",
  nda: "Under NDA",
  internal: "Internal only",
  restricted: "Restricted",
};

export const NDA_LABELS: Record<NdaRule, string> = {
  unknown: "Not decided",
  any_customer_with_nda: "Any customer with an NDA",
  listed_customers: "Only the listed customers",
  case_by_case: "Case by case, per questionnaire",
};

export const FRESHNESS_LABELS: Record<FreshnessState, string> = {
  current: "Up to date",
  due_soon: "Review due soon",
  stale: "Review overdue",
  never_verified: "Never reviewed",
};

export const PERSISTENCE_LABELS: Record<Persistence, { label: string; hint: string }> = {
  archive_only: { label: "This questionnaire only", hint: "Kept here and in history. Creates nothing to maintain." },
  reuse_on_demand: { label: "Also keep for reuse", hint: "Creates a draft statement. It needs approval before it is reused." },
  promote: { label: "Keep for reuse, reviewed regularly", hint: "Creates a draft statement with a review cycle. It needs approval before it is reused." },
  update_existing: { label: "Update an existing statement", hint: "Proposes new wording for it. The current wording stays in use until that is approved." },
};

export const RELATION_LABELS: Record<string, string> = {
  contradiction: "Confirmed contradiction",
  overlap: "Overlap",
  scope_difference: "Different scope",
  historical_change: "Changed over time",
  duplicate: "Duplicate",
  possible_duplicate: "Possible duplicate",
  potential_conflict: "Possible conflict",
  related: "Related",
};

export const SOURCE_LABELS: Record<Source["type"], string> = {
  historical_answer: "Past answer",
  live_answer: "Completed answer",
  proposal: "Suggested statement",
  knowledge_item: "Merged statement",
  note: "Note",
};

export const FLAG_TRIGGER_LABELS: Record<string, string> = {
  source_conflict: "A source disagrees",
  owner_correction: "Corrected by its owner",
  scope_changed: "Scope changed",
  renewed_demand: "Asked again",
  manual: "Flagged by hand",
};

export function emptyRevision(statement = ""): RevisionBody {
  return {
    statement,
    assertion_kind: null,
    applicability: "unknown",
    scope_ids: [],
    customer_refs: [],
    disclosure: "unknown",
    nda_authorization: "unknown",
    nda_customer_refs: [],
    disclosure_restrictions: null,
    limitations: null,
  };
}

export function revisionBody(r: Revision): RevisionBody {
  return {
    statement: r.statement,
    assertion_kind: r.assertion_kind,
    applicability: r.applicability,
    scope_ids: r.scopes.map((s) => s.id),
    customer_refs: r.customer_refs,
    disclosure: r.disclosure,
    nda_authorization: r.nda_authorization,
    nda_customer_refs: r.nda_customer_refs,
    disclosure_restrictions: r.disclosure_restrictions,
    limitations: r.limitations,
  };
}

/** Mirrors KNOWLEDGE_EDIT etc. in sqp/core/authz.py (display only; the server decides). */
export const knowledgeCan = {
  read: (roles: string[]) => roles.some((r) => ["admin", "compliance", "approver", "viewer"].includes(r)),
  edit: (roles: string[]) => roles.some((r) => ["admin", "compliance"].includes(r)),
  approve: (roles: string[]) => roles.some((r) => ["admin", "compliance", "approver"].includes(r)),
  suspend: (roles: string[]) => roles.some((r) => ["admin", "compliance", "approver"].includes(r)),
  retire: (roles: string[]) => roles.some((r) => ["admin", "compliance"].includes(r)),
};
