// Types and helpers for the M2 questionnaire API (imports, answers, approvals, exports).
import { ApiError } from "./api";

export type Role =
  | "question_id"
  | "question_text"
  | "section"
  | "response"
  | "explanation"
  | "allowed_values"
  | "required"
  | "guidance"
  | "vendor_metadata"
  | "ignored";

// `label` names the role in the column picker; `help` says in one line what the column must hold. The two
// answer roles differ by shape: a response is a short pick from a fixed list (stored as the answer's choice),
// an explanation is free text (stored as the narrative). A file with a single free-text answer column maps it
// as the explanation.
export const ROLE_OPTIONS: { value: Role; label: string; help: string }[] = [
  { value: "question_text", label: "Question text", help: "The question being asked." },
  { value: "question_id", label: "Question ID", help: "A number or reference such as 1.2 or AC-01." },
  { value: "section", label: "Section", help: "A heading that groups questions, such as Access control." },
  {
    value: "response",
    label: "Answer: short choice (Yes / No / N/A)",
    help: "A pick from a fixed list, such as Yes, No, Partial or N/A. Not sentences.",
  },
  {
    value: "explanation",
    label: "Answer: explanation (free text)",
    help: "The written answer or supporting detail, in sentences. Use this when there is only one answer column.",
  },
  { value: "allowed_values", label: "Allowed choices (per row)", help: "The list of choices each question accepts." },
  { value: "required", label: "Required flag", help: "Marks whether a question must be answered." },
  { value: "guidance", label: "Guidance for the answerer", help: "Instructions or hints shown with the question." },
  { value: "vendor_metadata", label: "Other information (kept)", help: "Kept with the question but not used as an answer." },
  { value: "ignored", label: "Ignore", help: "Not read." },
];
export const ROLE_HELP: Record<Role, string> = Object.fromEntries(ROLE_OPTIONS.map((o) => [o.value, o.help])) as Record<Role, string>;
export const WRITABLE_ROLES: Role[] = ["response", "explanation"];

export interface ColumnConstraint {
  allowed_values?: string[] | null;
  max_length?: number | null;
  match?: "exact" | "case_insensitive";
}

export interface Mapping {
  header_row: number;
  roles: Role[];
  write_authorized: number[];
  constraints: Record<string, ColumnConstraint>;
  confirmed_needs?: string[];
}

export interface ColumnProposal {
  index: number;
  label: string;
  role: Role;
  confidence: number;
  hints: string[];
}

export interface Proposal {
  header_row: number;
  header: string[];
  columns: ColumnProposal[];
  mapping: Mapping;
  confident: boolean;
  reasons: string[];
}

export interface TemplateRef {
  template_id: string;
  label: string;
  version: number;
  mapping_id: string;
  mapping: Mapping;
  compatibility: string;
  platform_label: string | null;
}

export interface Problem {
  code: string;
  message: string;
  line?: number | null;
  [k: string]: unknown;
}

export interface DocumentInfo {
  id: string;
  filename: string | null;
  size_bytes: number;
  sha256: string;
  parse_status: string;
  parse_error: Problem | null;
  detected_type: string | null;
  adapter: string | null;
  created_at: string | null;
}

export interface PreviewRecord {
  ordinal: number;
  values: string[];
  kind: string | null;
}

export interface HeaderDiff {
  added: string[];
  removed: string[];
  renamed: { position: number; from: string; to: string }[];
  reordered: string[];
  old_width: number;
  new_width: number;
}

export type ImportState =
  | "recognized"
  | "new_template"
  | "revalidation_required"
  | "confirm_profile"
  | "unsupported"
  | "failed";

export interface ImportResult {
  document: DocumentInfo;
  duplicate_of: string | null;
  state: ImportState;
  reason?: string;
  detection?: {
    adapter: string;
    confidence: number;
    profile: Record<string, unknown>;
    needs_confirmation: string[];
    delimiter_candidates?: Record<string, Record<string, number>> | null;
    non_ascii?: { char: string; codepoint: string; context: string }[] | null;
  };
  records?: PreviewRecord[];
  template?: TemplateRef;
  proposal?: Proposal;
  suggestion?: Mapping & { basis?: string[] };
  header_diff?: HeaderDiff;
  similarity?: number;
  counts?: Record<string, number>;
  questions?: number;
  prefilled?: number;
  warnings?: Problem[];
  needs_confirmation?: string[];
}

export interface PreviewResult {
  profile: Record<string, unknown>;
  proposal: Proposal;
  records: PreviewRecord[];
  counts?: Record<string, number>;
  questions?: number;
  prefilled?: number;
  warnings?: Problem[];
  mapping_errors?: string[];
}

export interface ImportListItem {
  id: string;
  filename: string | null;
  parse_status: string;
  created_at: string | null;
  questionnaire_id?: string | null;
  [k: string]: unknown;
}

export type QuestionStatus = "open" | "drafted" | "approved" | "not_applicable" | "restricted";

export interface Questionnaire {
  id: string;
  display_id: string;
  title: string;
  customer_name: string | null;
  status: "open" | "completed";
  origin: string;
  due_at: string | null;
  received_at: string | null;
  completed_at: string | null;
  nda_in_place: string;
  scope_ids?: string[];
  created_at: string;
  has_template: boolean;
  progress: { total: number; resolved: number; by_status: Partial<Record<QuestionStatus, number>> };
  source?: {
    filename: string | null;
    encoding_label: string | null;
    template_label: string | null;
    mapping_version: number | null;
    compatibility: string | null;
  };
}

export interface AnswerVersion {
  id: string;
  version: number;
  choice: string | null;
  text: string;
  origin: "manual" | "prefilled" | "knowledge_insert" | "ai_draft" | "ai_draft_edited";
  author_id: string | null;
  parent_version_id: string | null;
  created_at: string | null;
  approvals?: { decision: string; bulk: boolean; approver_id: string; at: string }[];
}

export interface Question {
  id: string;
  display_id: string;
  ordinal: number;
  section: string | null;
  text: string;
  guidance: string | null;
  vendor_question_id: string | null;
  constraints: {
    choice?: { allowed_values: string[] | null; source: string | null; match: string; max_length: number | null };
    text?: { max_length: number | null };
    required?: boolean;
  };
  slots: ("choice" | "text")[];
  status: QuestionStatus;
  revision: number;
  is_follow_up: boolean;
  current: AnswerVersion | null;
  approved_version_id: string | null;
  /** M4: knowledge revisions the current answer cites, and the derived disposition. */
  citations?: import("./knowledge").Citation[];
  disposition?: string | null;
}

export interface ValidationIssue {
  check: string;
  slot: "choice" | "text";
  message: string;
}

export interface SaveResult {
  question: Question;
  validation: ValidationIssue[];
  saved: boolean;
}

export interface ExportIssue {
  check: string;
  severity: "block" | "warn" | "info";
  message: string;
  question: string | null;
  question_uuid: string | null;
  slot: string | null;
  detail: Record<string, unknown>;
}

export interface ExportChange {
  question_id: string;
  display_id: string;
  slot: string;
  location: string;
  original: string;
  value: string;
  replaces_existing: boolean;
}

export interface ExportPlan {
  kind: "working" | "completed";
  filename: string;
  can_export: boolean;
  issues: ExportIssue[];
  blocking: number;
  writes: number;
  changes: ExportChange[];
  unchanged: number;
  compatibility: string;
  compatibility_label: string;
  template: { label: string; version: number };
  acknowledgments: { question: string; slot: string; kind: string; reason: string; at: string | null }[];
}

export interface ExportRecord {
  id: string;
  kind: "working" | "completed";
  filename: string;
  sha256: string;
  size_bytes: number;
  writes_count: number;
  byte_identical_to_original: boolean;
  created_at: string | null;
  reimport_outcome?: string | null;
}

export type ExportResult = ExportPlan & { exported: boolean; export?: ExportRecord };

function readCookie(name: string): string | undefined {
  return document.cookie
    .split("; ")
    .find((c) => c.startsWith(`${name}=`))
    ?.slice(name.length + 1);
}

/** Uploads a file as the raw request body; the server reads the name from the query string. */
export async function uploadImport(file: File): Promise<ImportResult> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    "Content-Type": "application/octet-stream",
    "X-SQP-Client": "web",
  };
  const csrf = readCookie("sqp_csrf");
  if (csrf) headers["X-CSRF-Token"] = decodeURIComponent(csrf);
  let res: Response;
  try {
    res = await fetch(`/api/imports?filename=${encodeURIComponent(file.name)}`, {
      method: "POST",
      headers,
      credentials: "same-origin",
      body: file,
    });
  } catch {
    throw new ApiError(0, "network_error", "Couldn't reach the server. Check your connection and retry.");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const err = data?.error;
    throw new ApiError(res.status, err?.code ?? "unknown_error", err?.message ?? `Upload failed (${res.status}).`, err?.details);
  }
  return data as ImportResult;
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export const CHECK_LABELS: Record<string, string> = {
  V1: "Approved answer is not current",
  V2: "Unresolved questions",
  V3: "Value violates a template constraint",
  V4: "Original or mapping changed",
  V5: "Target field missing",
  V6: "Character can't be represented",
  V7: "Formula-like value",
  V8: "Possible internal reference",
  V12: "Control characters",
  structural_extension: "Short record would be extended",
  no_destination: "Approved answer has no place in the file",
  unapproved_existing_value: "Unapproved value already in the file",
  customer_formula: "Customer formulas preserved",
};

export const NEED_LABELS: Record<string, string> = {
  encoding_windows_1252: "The file isn't valid UTF-8; it was read as Windows-1252. Check the characters below.",
  delimiter_ambiguous: "More than one delimiter fits this file. Confirm which one separates the columns.",
};

export const ENCODINGS = [
  { value: "utf-8", label: "UTF-8" },
  { value: "cp1252", label: "Windows-1252" },
  { value: "utf-16-le", label: "UTF-16 LE" },
  { value: "utf-16-be", label: "UTF-16 BE" },
];

export const DELIMITERS = [
  { value: ",", label: "Comma (,)" },
  { value: ";", label: "Semicolon (;)" },
  { value: "\t", label: "Tab" },
  { value: "|", label: "Pipe (|)" },
];
