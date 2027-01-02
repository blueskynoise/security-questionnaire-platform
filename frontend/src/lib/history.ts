// M3: historical import and candidate review. Types mirror sqp/history (ingest.py, normalize.py).
import { api } from "./api";
import type { Problem } from "./generation";

export type IngestState =
  | "queued"
  | "processing"
  | "extracted"
  | "awaiting_mapping"
  | "duplicate"
  | "expanded"
  | "unsupported"
  | "failed"
  | "rejected"
  | "excluded";

export type ExclusionReason = "not_a_questionnaire" | "not_needed" | "covered_elsewhere" | "unreadable" | "other";
export type WaitingFor = "encoding" | "no_question_column" | "changed_layout" | "unsure";

export interface MetaValue {
  value: string;
  source: "operator" | "batch_default" | "file_name";
  precision?: string;
}

export interface Batch {
  id: string;
  display_id: string;
  label: string;
  status: "open" | "processing" | "completed" | "completed_with_issues";
  defaults: Record<string, string>;
  created_at: string;
  updated_at: string;
  file_states: Partial<Record<IngestState, number>>;
  /** Files a person has to decide about: which columns to read, try again, or leave out. */
  attention: number;
  /** In the list only. */
  questionnaires?: number;
  answers?: number;
}

export interface HistoryFile {
  id: string;
  filename: string | null;
  entry_name: string | null;
  parent_document_id: string | null;
  sha256: string;
  size_bytes: number;
  state: IngestState;
  duplicate_of: string | null;
  detected_type: string | null;
  error: { code?: string; message?: string; line?: number } | null;
  metadata: Record<string, MetaValue>;
  template_fingerprint: string | null;
  /** "automatic": read with a confident detected structure, without an operator confirmation. */
  structure_source?: "automatic" | null;
  waiting_for: WaitingFor | null;
  exclusion: { reason: ExclusionReason; note: string | null; at: string; from: IngestState } | null;
  /** The first copy of a duplicate; `import` is set when that is in another import. */
  original: { id: string; name: string | null; state: IngestState; import: { id: string; label: string } | null } | null;
  archive: {
    entries: number;
    skipped: { name: string; reason: string }[];
  } | null;
  questionnaire: { id: string; display_id: string } | null;
  records: number;
  records_by_kind_status: Record<string, number>;
  questions: number;
  answers: number;
  unanswered_questions: number;
  relations: {
    kind: "copy" | "revision";
    of: string;
    role: "newer" | "older";
  }[];
  created_at: string;
}

export interface Reconciliation {
  batch: Batch;
  summary: {
    files: number;
    files_by_state: Partial<Record<IngestState, number>>;
    archive_entries_skipped: number;
    records: number;
    question_records: number;
    failed_records: number;
    other_records: number;
    questions: number;
    historical_answers: number;
    unanswered_questions: number;
    copies_or_revisions: number;
  };
  checks: {
    every_file_has_one_state: boolean;
    every_record_classified: boolean;
    extracted_files_have_questionnaires: boolean;
    questions_match_question_records: boolean;
    archive_entries_accounted_for: boolean;
    duplicates_point_to_a_kept_original: boolean;
    all_hold: boolean;
    unresolved_files: number;
  };
  check_failures: Record<string, string[]>;
  ingestion_complete: boolean;
  analysis: { covered: boolean; running: boolean };
  files: HistoryFile[];
}

export interface RunStats {
  ai?: {
    wordings: number;
    wordings_not_readable: number;
    groups: number;
    groups_without_result: number;
    groups_reused: number;
    requests: number;
    stopped: string | null;
    stopped_message: string | null;
  };
  topics_new?: number;
  topics_rare?: number;
  [key: string]: unknown;
}

export interface Run {
  id: string;
  display_id: string;
  status: "queued" | "running" | "cancelling" | "cancelled" | "completed" | "failed";
  mode: "deterministic" | "ai_assisted";
  engine_version: string;
  config: Record<string, number>;
  input_count: number;
  stats: RunStats;
  progress: { stage: "sorting" | "reading" | "storing"; done: number; total: number; at: string } | null;
  error: { message: string } | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface Representative {
  claim: string | null;
  hist_id?: string;
  questionnaire?: string;
  customer?: string | null;
  date?: string | null;
}

export type CandidateStatus =
  | "open"
  | "accepted"
  | "edited_accepted"
  | "rejected"
  | "deferred"
  | "history_only"
  | "superseded"
  | "merged";

export interface Candidate {
  id: string;
  display_id: string;
  route: "recurrence" | "explicit" | "live_demand" | "attention";
  kind: "new_item" | "conflict";
  status: CandidateStatus;
  statement: string | null;
  proposed_statement: string | null;
  edited_statement: string | null;
  redacted: boolean;
  notes: string[];
  priority: {
    occurrences?: number;
    questionnaires?: number;
    sources?: number;
    distinct_wordings?: number;
    newest?: string | null;
    contradictions?: number;
    flags?: string[];
    reasons?: string[];
  };
  flags: string[];
  explicit_reason: string | null;
  decision_reason: string | null;
  derived_from: string[];
  revision: number;
  decided_at: string | null;
  representatives: Representative[];
  standing: string;
}

export interface Source {
  claim: string | null;
  sentence_index: number;
  representative: boolean;
  /** The whole answer is withheld: it holds restricted wording (this sentence may still be shown). */
  answer_redacted?: boolean;
  hist_id: string;
  choice?: string | null;
  answer?: string;
  question: string;
  question_id: string;
  questionnaire: string;
  questionnaire_title: string;
  customer: string | null;
  date: string | null;
}

export interface Related {
  kind: string;
  detail: string;
  surfaced: boolean;
  this_is_stronger: boolean | null;
  other: {
    statement: string | null;
    features: Record<string, unknown>;
    sources: number;
    questionnaires: number;
    candidate: { id: string; display_id: string; status: string } | null;
    examples: { claim: string; hist_id: string }[];
  };
}

export interface CandidateDetail extends Candidate {
  sources: Source[];
  source_count: number;
  questionnaire_count: number;
  features: {
    inferred_from_wording: Record<string, unknown>;
    cues: Record<string, string[]>;
    basis: string;
  } | null;
  related: Related[];
}

export interface SearchHit {
  answer_version_id: string;
  hist_id: string;
  question: string;
  choice: string | null;
  answer: string | null;
  /** Only people with restricted access ever receive restricted rows; this marks which ones they are. */
  restricted: boolean;
  questionnaire: string;
  questionnaire_title: string;
  customer: string | null;
  date: string | null;
  candidates: { display_id: string; status: string }[];
}

/** The decision a past answer is part of, open or made. */
export interface Decision {
  topic_id: string;
  display_id: string;
  category: TopicCategory;
  status: "open" | "waiting" | "deferred" | "settled";
}

/** One wording, and how often it was given. Counts describe the past, not what is true. */
export interface PastGroup extends Omit<SearchHit, "candidates"> {
  times: number;
  questionnaires: number;
  customers: number;
  since: string | null;
  decision: Decision | null;
}

export interface PastGroups {
  total: number;
  answers: number;
  items: PastGroup[];
  /** Nothing had every word, so these share the rarer half of them. */
  closest: boolean;
  /** Whether the best of them was given to something like this question, or is only the nearest there is. */
  asked_before: boolean;
}

export interface Coverage {
  run: Run | null;
  answers?: number;
  answers_with_claims?: number;
  answers_excluded?: number;
  excluded_by_reason?: Record<string, number>;
  claims?: number;
  claims_by_state?: Record<string, number>;
  reconciles?: boolean;
  note?: string;
}

export type TopicCategory = "ready" | "choice" | "conflict" | "outdated" | "scope" | "expert" | "kept_out";

export const CATEGORY_ORDER: TopicCategory[] = ["conflict", "expert", "outdated", "scope", "choice", "ready"];
/** After a count: "3 with conflicting answers". */
export const CATEGORY_PHRASES: Record<TopicCategory, string> = {
  conflict: "with conflicting answers",
  expert: "needing expert input",
  outdated: "possibly outdated",
  scope: "differing in scope",
  choice: "with several answers",
  ready: "ready to confirm",
  kept_out: "restricted",
};

/** What past answers hold, what is left to decide, and what building the library would do now. */
export interface LibraryState {
  answers: number;
  questionnaires: number;
  /** Something was imported, or left out, since the last time the library was built, or that was done the earlier way. */
  behind: boolean;
  /** Built before answers were grouped by question: every sentence is still a decision of its own. */
  older: boolean;
  ai: {
    ready: boolean;
    model: string | null;
    problems: Problem[];
    estimate: { wordings: number; requests: number; usd: number | null } | null;
  };
  active: Run | null;
  last: Run | null;
  failed: Run | null;
  decisions: {
    open: number;
    waiting: number;
    deferred: number;
    settled: number;
    kept_out: number;
    by_category: Partial<Record<TopicCategory, number>>;
  };
}

export const HISTORY_KEY = ["history"] as const;
export const LIBRARY_KEY = [...HISTORY_KEY, "library"] as const;

export const EXCLUSION_REASONS: Record<ExclusionReason, string> = {
  not_a_questionnaire: "It isn't a questionnaire",
  not_needed: "We don't need its answers",
  covered_elsewhere: "Its answers are in another file",
  unreadable: "It can't be read",
  other: "Another reason",
};

export const META_SOURCE: Record<string, string> = {
  operator: "entered at upload",
  batch_default: "set for the import",
  file_name: "read from the file name",
};

export const FLAG_LABELS: Record<string, string> = {
  universal_claim: "Sweeping wording",
  customer_commitment: "Promise to one customer",
  time_specific: "Tied to a date",
  sensitive: "May be sensitive",
  possible_gap: "May admit a gap",
  embedded_instructions: "Embedded instructions (not followed)",
  contradiction: "Contradicted",
  value_conflict: "Different values",
  overstatement: "Limited elsewhere",
};

export const RELATION_LABELS: Record<string, string> = {
  contradiction: "Contradicts",
  value_conflict: "Different value",
  overstatement: "Universal vs limited",
  stronger_weaker: "Stronger or weaker assertion",
  outdated: "Different time",
};

export const COVERAGE_LABELS: Record<string, string> = {
  accepted_as_stated: "Accepted as stated",
  accepted_after_correction: "Accepted after correction",
  awaiting_review: "Awaiting review",
  deferred: "Set aside for later",
  kept_as_history_or_rejected: "Decided: not used",
  needs_scope_or_contradiction_review: "Scope or contradiction still open",
  history_only_never_proposed: "Too rare to suggest; still searchable",
};

export const EXCLUSION_LABELS: Record<string, string> = {
  not_applicable: "Not applicable",
  empty: "Empty",
  boilerplate: "No statement (e.g. “see attached”)",
  language_unsupported: "Language not supported",
  embedded_instructions: "Embedded instructions",
  no_claim: "No statement found",
};

export const historyApi = {
  batches: () => api<Batch[]>("/api/history/batches"),
  batch: (id: string) => api<Reconciliation>(`/api/history/batches/${id}`),
  createBatch: (body: {
    label: string;
    defaults: Record<string, string | null>;
  }) => api<Batch>("/api/history/batches", { method: "POST", body }),
  rename: (id: string, label: string) => api<Batch>(`/api/history/batches/${id}`, { method: "PATCH", body: { label } }),
  setCustomers: (files: { id: string; customer_name: string | null }[]) =>
    api<{ files: HistoryFile[] }>("/api/history/files/customers", { method: "POST", body: { files } }),
  exclude: (body: { ids: string[]; reason: ExclusionReason; note: string | null }) =>
    api<{ files: HistoryFile[] }>("/api/history/files/exclude", { method: "POST", body }),
  restore: (ids: string[]) => api<{ files: HistoryFile[] }>("/api/history/files/restore", { method: "POST", body: { ids } }),
  retry: (id: string) =>
    api<HistoryFile>(`/api/history/files/${id}/retry`, { method: "POST" }),
  runs: () => api<Run[]>("/api/history/runs"),
  library: () => api<LibraryState>("/api/history/library"),
  build: (withAi?: boolean) => api<Run>("/api/history/library/build", { method: "POST", body: { with_ai: withAi ?? null } }),
  cancelRun: (id: string) => api<Run>(`/api/history/runs/${id}/cancel`, { method: "POST" }),
  coverage: () => api<Coverage>("/api/history/coverage"),
  candidate: (id: string) =>
    api<CandidateDetail>(`/api/history/candidates/${id}`),
  split: (
    id: string,
    body: { sources: string[]; revision: number; statement?: string },
  ) =>
    api<{ original: Candidate; new: Candidate }>(
      `/api/history/candidates/${id}/split`,
      { method: "POST", body },
    ),
  promote: (body: {
    answer_version_id: string;
    category: string;
    reason: string;
    sentence_index?: number;
  }) =>
    api<Candidate>("/api/history/candidates/promote", { method: "POST", body }),
  // Restriction is stored state set by people with authority; a classifier never clears it.
  markAnswerRestricted: (id: string, reason: string) =>
    api<unknown>(`/api/history/answers/${id}/restriction`, { method: "POST", body: { reason, same_wording: true } }),
  clearAnswerRestriction: (id: string, reason: string) =>
    api<unknown>(`/api/history/answers/${id}/restriction`, { method: "DELETE", body: { reason, same_wording: true } }),
  markCandidateRestricted: (id: string, reason: string) =>
    api<unknown>(`/api/history/candidates/${id}/restriction`, { method: "POST", body: { reason } }),
  clearCandidateRestriction: (id: string, reason: string) =>
    api<{ decision: { id: string; status: string } | null }>(`/api/history/candidates/${id}/restriction`, { method: "DELETE", body: { reason } }),
  /** Past answers, equal wordings once. */
  grouped: (p: { q?: string; rare?: boolean; questionnaire?: string | null; closest?: boolean; limit?: number; offset?: number }) => {
    const s = new URLSearchParams({ q: (p.q ?? "").slice(0, 1000), limit: String(p.limit ?? 20), offset: String(p.offset ?? 0) });
    if (p.rare) s.set("coverage", "history_only");
    if (p.questionnaire) s.set("questionnaire", p.questionnaire);
    if (p.closest) s.set("closest", "true");
    return api<PastGroups>(`/api/history/search/grouped?${s}`);
  },
  /** Every time one wording was given. */
  said: (answerVersionId: string) => api<{ total: number; items: SearchHit[] }>(`/api/history/search?same_as=${answerVersionId}&limit=50`),
};

/** A past answer in one line: what was picked, and what was said. */
export const pastText = (h: { choice: string | null; answer: string | null }) => [h.choice?.trim() && `${h.choice.trim()}.`, h.answer].filter(Boolean).join(" ");

interface Written {
  choice?: string | null;
  text: string;
}
/** A past answer as the beginning of a draft. The yes or no goes where the question wants it, and stays in the text
 *  when it has no place for one: "Partial" is half of what was said. A choice already made is kept. */
export function beginWith(h: { choice: string | null; answer: string | null }, options: string[], before: Written): Written {
  const option = h.choice ? options.find((o) => o.toLowerCase() === h.choice!.trim().toLowerCase()) : undefined;
  const said = (option && h.answer?.trim()) || pastText(h);
  const text = before.text.trim() ? `${before.text.trimEnd()}\n${said}` : said;
  return option && !before.choice?.trim() ? { text, choice: option } : { text };
}
/** Takes that out again. What was written or picked since is the person's own: then nothing is taken out of the text,
 *  and a choice they changed stays. */
export function takeBack(added: Written, before: Written, now: Written): Written | null {
  if (now.text !== added.text) return null;
  return added.choice && now.choice === added.choice ? { text: before.text, choice: null } : { text: before.text };
}
