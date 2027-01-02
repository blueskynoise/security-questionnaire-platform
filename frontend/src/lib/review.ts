// The guided review (X5). Types mirror sqp/library/review.py. The server checks every decision again;
// this module only prepares it: sensible starting values, what differs between statements, and what will
// happen when the person decides.
import { api } from "./api";
import type { TopicCategory } from "./history";
import { emptyRevision, type Disclosure, type ItemStatus, type RelatedItem, type RevisionBody } from "./knowledge";

export type View = "open" | "waiting" | "deferred" | "settled" | "kept_out";
export type TopicRelation = "single" | "conflict" | "strength" | "time" | "scope" | "similar" | "question";
export type StatementStatus = "open" | "accepted" | "edited_accepted" | "rejected" | "history_only" | "deferred";

export interface TopicRow {
  id: string;
  display_id: string;
  question: string | null;
  area: string;
  category: TopicCategory;
  relation: TopicRelation;
  status: "open" | "waiting" | "deferred" | "settled";
  origin: "rules" | "ai";
  revision: number;
  statements: { text: string | null; status: StatementStatus; questionnaires: number; sources: number }[];
  questionnaires: number;
  sources: number;
  newest: string | null;
  note: string | null;
  asked: string | null;
  decided_by: string | null;
  decided_at: string | null;
}

export interface Example {
  hist_id: string;
  questionnaire: string;
  title: string | null;
  customer: string | null;
  date: string | null;
  question: string;
  answer: string | null;
  choice: string | null;
  restricted: boolean;
}

export interface Wording {
  text: string;
  sources: number;
  questionnaires: number;
  newest: string | null;
  examples: Example[];
}

export interface LibraryRef {
  id: string;
  display_id: string;
  status: ItemStatus;
  statement: string | null;
}

export interface Statement {
  id: string;
  display_id: string;
  revision: number;
  status: StatementStatus;
  route: string;
  /** Restricted, and this person may not read it. Then only counts are present. */
  hidden: boolean;
  flags: string[];
  questionnaires: number;
  sources: number;
  item: LibraryRef | null;
  text?: string;
  suggested?: string;
  notes?: string[];
  reason?: string | null;
  reworded?: boolean;
  time?: "current" | "planned" | "past" | "dated" | null;
  check?: string | null;
  scope?: string | null;
  scope_ids?: string[];
  /** Products named in the questions behind it, when nobody said where it holds. */
  asked_about?: string[];
  disclosure?: Disclosure | null;
  wordings?: Wording[];
  newest?: string | null;
  oldest?: string | null;
}

export interface TopicDetail extends Omit<TopicRow, "statements"> {
  asked_id: string | null;
  decide: string | null;
  statements: Statement[];
  earlier: { id: string; text: string; status: StatementStatus; reason: string | null; topic_id: string | null; item: LibraryRef | null }[];
  library: (RelatedItem & { about: string })[];
  outcome: {
    items?: { id: string; display_id: string; candidate: string; accurate: boolean; shareable: boolean; needs_second_person: boolean }[];
    both_hold?: boolean;
    /** Statements it added that this person may not see. */
    hidden?: number;
  };
  policy: { separate_approvers: boolean; separate_for: string[] };
  /** A past answer behind it is restricted and this person may not read it, so someone else decides. */
  closed: boolean;
  can: { decide: boolean; add: boolean; approve: boolean; manage_scopes: boolean };
}

export interface TopicPage {
  total: number;
  offset: number;
  items: TopicRow[];
  counts: { views: Record<View, number>; categories: Partial<Record<TopicCategory, number>> };
}

/** A decision as someone saw it. An action on it is refused if somebody has dealt with it since. */
export interface Seen {
  id: string;
  revision: number;
}

export interface BulkResult {
  done: Seen[];
  skipped: { id: string; display_id?: string; reason: string; message?: string }[];
}

export const REVIEW_KEY = ["history", "topics"] as const;
export const PAGE = 200;

const post = <T,>(path: string, body: unknown) => api<T>(`/api/history/topics/${path}`, { method: "POST", body });

export const reviewApi = {
  list: (p: { view: View; category?: TopicCategory | null; q?: string; offset?: number }) => {
    const s = new URLSearchParams({ view: p.view, limit: String(PAGE), offset: String(p.offset ?? 0) });
    if (p.category) s.set("category", p.category);
    if (p.q?.trim()) s.set("q", p.q.trim());
    return api<TopicPage>(`/api/history/topics?${s}`);
  },
  topic: (id: string) => api<TopicDetail>(`/api/history/topics/${id}`),
  settle: (id: string, body: SettleBody) => post<TopicDetail>(`${id}/settle`, body),
  ask: (id: string, revision: number, person_id: string | null, note: string | null) => post<TopicDetail>(`${id}/ask`, { revision, person_id, note }),
  defer: (id: string, revision: number) => post<TopicDetail>(`${id}/defer`, { revision }),
  reopen: (id: string, revision: number) => post<TopicDetail>(`${id}/reopen`, { revision }),
  bulk: (topics: Seen[], action: "defer" | "history" | "reopen") => post<BulkResult>("bulk", { topics: topics.map(({ id, revision }) => ({ id, revision })), action }),
};

export const CATEGORY_LABELS: Record<TopicCategory, string> = {
  conflict: "Conflicting answers",
  expert: "Needs expert input",
  outdated: "Possibly outdated",
  scope: "Different scope",
  choice: "Several answers",
  ready: "Ready to confirm",
  kept_out: "Restricted",
};

export const VIEW_LABELS: Record<View, string> = {
  open: "To decide",
  waiting: "Waiting for someone",
  deferred: "Later",
  settled: "Decided",
  kept_out: "Restricted",
};

// --- One decision in the making ----------------------------------------------------------------------

/** What becomes of a statement that is not used. */
export type Fate = "history" | "replaced" | "reject";

export interface Choice {
  use: boolean;
  fate: Fate;
  body: RevisionBody;
  accurate: boolean;
  shareable: boolean;
}

export interface Draft {
  choices: Record<string, Choice>;
  bothHold: boolean;
}

export interface SettleBody {
  revision: number;
  both_hold: boolean;
  choices: { id: string; revision: number; action: "use" | "history" | "reject"; replaced?: boolean; statement?: RevisionBody; accurate?: boolean; shareable?: boolean }[];
}

export const undecided = (t: TopicDetail) => t.statements.filter((s) => s.status === "open" || s.status === "deferred");

/** Where a decision starts. Nothing is confirmed in advance, and nothing is picked where past answers
 *  disagree: how often something was said does not make it right. */
export function startDraft(t: TopicDetail): Draft {
  const open = undecided(t);
  const pick = open.length === 1 || t.relation === "scope";
  return { bothHold: false, choices: Object.fromEntries(open.map((s) => [s.id, { use: pick, fate: "history", body: startBody(s), accurate: false, shareable: false }])) };
}

export function startBody(s: Statement): RevisionBody {
  const body = emptyRevision(s.text ?? "");
  const scopes = s.scope_ids ?? [];
  const restricted = s.flags.some((f) => RESTRICTING.has(f));
  const disclosure = restricted ? "restricted" : (s.disclosure ?? "unknown");
  return {
    ...body,
    // A limit nobody has named in the workspace yet stays open: "everything" would overstate it.
    // So does a statement that only ever answered questions about one product.
    applicability: s.scope ? (scopes.length ? "scoped" : "unknown") : s.asked_about?.length ? "unknown" : "general",
    scope_ids: s.scope ? scopes : [],
    disclosure,
    nda_authorization: disclosure === "nda" ? "any_customer_with_nda" : "unknown",
  };
}

// Mirrors RESTRICTED_FLAGS in sqp/history/restriction.py (starting values only; the server decides).
export const RESTRICTING = new Set(["sensitive", "customer_commitment", "possible_gap", "manual"]);

function overlap(a: RevisionBody, b: RevisionBody): boolean {
  if (a.applicability === "scoped" && b.applicability === "scoped") return a.scope_ids.some((x) => b.scope_ids.includes(x));
  if (a.applicability === "customer_specific" && b.applicability === "customer_specific") {
    const of = (x: RevisionBody) => x.customer_refs.map((c) => c.toLowerCase());
    return of(a).some((x) => of(b).includes(x));
  }
  return true;
}

/** Statements that past answers set against each other, both used, and both true of the same thing. */
export function clash(t: TopicDetail, d: Draft): string[] {
  if (!["conflict", "strength", "time"].includes(t.relation)) return [];
  const used = Object.entries(d.choices).filter(([, c]) => c.use);
  const found = new Set<string>();
  used.forEach(([i, a], n) => used.slice(n + 1).forEach(([j, b]) => overlap(a.body, b.body) && (found.add(i), found.add(j))));
  return [...found];
}

/** What still has to be filled in for one statement, as a short instruction. */
export function missing(c: Choice): string | null {
  if (!c.use) return null;
  const b = c.body;
  if (!b.statement.trim()) return "Write the statement.";
  if (b.applicability === "scoped" && !b.scope_ids.length) return "Choose the products it applies to.";
  if (b.applicability === "customer_specific" && !b.customer_refs.length) return "Name the customer it applies to.";
  if (b.disclosure === "nda" && b.nda_authorization === "listed_customers" && !b.nda_customer_refs.length) return "List the customers who may see it.";
  if (c.shareable && b.applicability === "unknown") return "Say where it applies.";
  if (c.shareable && b.disclosure === "unknown") return "Say who may see it.";
  return null;
}

export interface Plan {
  used: number;
  /** Usable in answers straight away: accurate and cleared for its audience. */
  ready: number;
  blocked: string | null;
  label: string;
  summary: string;
}

const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** What deciding now would do, in the words shown beside the button. */
export function planOf(t: TopicDetail, d: Draft): Plan {
  const all = Object.values(d.choices);
  const used = all.filter((c) => c.use);
  const ready = used.filter((c) => c.accurate && c.shareable).length;
  const rest = all.length - used.length;
  const gap = used.map(missing).find(Boolean) ?? null;
  const against = clash(t, d).length > 0 && !d.bothHold;
  const kept = rest && (used.length || all.length === 1) ? `${used.length ? count(rest, "other stays", "others stay") : rest === 1 ? "It stays" : "All stay"} in past answers.` : "";
  const twoPeople = ready > 0 && (t.policy.separate_approvers || used.some((c) => t.policy.separate_for.includes(c.body.disclosure)));
  const into = !used.length
    ? all.length > 1
      ? "Pick what is true today."
      : "Nothing goes into the library."
    : twoPeople
      ? "Goes into the library. Someone else confirms that it may be shared."
      : ready === used.length
        ? `${used.length === 1 ? "Goes" : `${used.length} go`} into the library, ready for answers.`
        : ready
          ? `${ready} of ${used.length} ready for answers; the rest are saved as drafts.`
          : `Saved as ${used.length === 1 ? "a draft" : "drafts"} until confirmed as accurate and OK to share.`;
  return {
    used: used.length,
    ready,
    blocked: gap ?? (against ? "These would both apply to the same thing." : null),
    label: !used.length ? (all.length === 1 ? "Don't use it" : "None of these") : ready === used.length ? "Add to library" : "Save",
    summary: [into, kept].filter(Boolean).join(" "),
  };
}

export function settleBody(t: TopicDetail, d: Draft): SettleBody {
  return {
    revision: t.revision,
    both_hold: d.bothHold,
    choices: undecided(t).map((s) => {
      const c = d.choices[s.id]!;
      const head = { id: s.id, revision: s.revision };
      if (!c.use) return { ...head, action: c.fate === "reject" ? ("reject" as const) : ("history" as const), replaced: c.fate === "replaced" };
      return { ...head, action: "use" as const, statement: c.body, accurate: c.accurate, shareable: c.shareable };
    }),
  };
}

// --- Seeing what differs -------------------------------------------------------------------------------

const PLAIN = new Set(
  "a an and any are as at be been by do does for from has have in into is it its of on or our ours that the their them there these they this to us was we were which who will with you your".split(" "),
);
const SAME: Record<string, string> = { kept: "keep", retain: "keep", hold: "keep", held: "keep", store: "keep", maintain: "keep" };
const NUMBER = /\p{N}|^(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|sixty|ninety|half|once|twice|quarterly|monthly|weekly|daily|annual(?:ly)?|yearly)$/iu;
const UNIT = /^(?:days?|weeks?|months?|years?|hours?|minutes?)$/i;
const stem = (w: string) => w.toLowerCase().replace(/(?<=\w)[’']s$/, "").replace(/(ies)$/, "y").replace(/(?<=\w{3})(es|s|ed|d)$/, "");

export interface Piece {
  text: string;
  mark: boolean;
}

const norm = (w: string) => SAME[stem(w)] ?? stem(w);

/** The words of one statement that most of the others lack: numbers, products, limits. Common words are
 *  never marked, and a statement that has little in common with the rest is left unmarked. */
export function differences(text: string, others: string[]): Piece[] {
  const parts = text.split(/([\p{L}\p{N}][\p{L}\p{N}\-.,'’%]*[\p{L}\p{N}%]|[\p{L}\p{N}])/u);
  if (!others.length) return [{ text, mark: false }];
  const words = others.map((o) => new Set((o.match(/[\p{L}\p{N}][\p{L}\p{N}\-.,'’%]*[\p{L}\p{N}%]|[\p{L}\p{N}]/gu) ?? []).map(norm)));
  const isWord = (i: number) => i % 2 === 1;
  const rare = parts.map((p, i) => isWord(i) && !PLAIN.has(p.toLowerCase()) && words.filter((w) => !w.has(norm(p))).length * 2 > words.length);
  const content = parts.filter((p, i) => isWord(i) && !PLAIN.has(p.toLowerCase())).length;
  const tooMuch = rare.filter(Boolean).length > 0.65 * content;
  const out: Piece[] = [];
  const marks = parts.map((p, i) => rare[i]! && (!tooMuch || NUMBER.test(p) || (UNIT.test(p) && NUMBER.test(parts[i - 2] ?? ""))));
  parts.forEach((p, i) => {
    if (!p) return;
    const mark = marks[i]!;
    const prev = out[out.length - 1];
    // "35 days", not "35" and "days": a space between two marked words is marked too.
    if (prev?.mark && !isWord(i) && p === " " && marks[i + 1]) prev.text += p;
    else if (prev && prev.mark === mark) prev.text += p;
    else out.push({ text: p, mark });
  });
  return out;
}

/** A question to send to whoever knows, with what was said so far. */
export function questionFor(t: TopicDetail): string {
  const said = t.statements.filter((s) => s.text).map((s) => `- ${s.text} (said in ${count(s.questionnaires, "questionnaire")})`);
  return [t.decide || t.question, "", said.length > 1 ? "Past answers disagree:" : "A past answer says:", ...said, "", "What is true today, and does it differ by product?"].filter((x) => x !== null).join("\n");
}
