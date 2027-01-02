// What the question list shows and which question the editor holds. Kept as plain functions so the list,
// the editor, the keyboard and bulk actions all read the same answer.
import type { Question, QuestionStatus } from "../../lib/questionnaires";

export const RESOLVED: QuestionStatus[] = ["approved", "not_applicable", "restricted"];
export const isResolved = (q: Question) => RESOLVED.includes(q.status);
export const isAiDraft = (q: Question) => q.current?.origin === "ai_draft" || q.current?.origin === "ai_draft_edited";

/** Approvable: has an answer and is waiting for approval (a drafted answer, or a value from the customer's file). */
export function approvable(q: Question): boolean {
  return !!q.current && (q.status === "drafted" || (q.status === "open" && q.current.origin === "prefilled"));
}

export type Filter = "all" | "unresolved" | "open" | "prefilled" | "ai" | "drafted" | "approved" | "closed";
export const FILTERS: { id: Filter; label: string; test: (q: Question) => boolean }[] = [
  { id: "all", label: "All", test: () => true },
  { id: "unresolved", label: "Unresolved", test: (q) => !isResolved(q) },
  { id: "open", label: "Unanswered", test: (q) => q.status === "open" && !q.current },
  { id: "prefilled", label: "From file", test: (q) => q.status === "open" && q.current?.origin === "prefilled" },
  { id: "ai", label: "AI draft", test: (q) => q.status === "drafted" && isAiDraft(q) },
  { id: "drafted", label: "Drafted", test: (q) => q.status === "drafted" },
  { id: "approved", label: "Approved", test: (q) => q.status === "approved" },
  { id: "closed", label: "N/A or restricted", test: (q) => q.status === "not_applicable" || q.status === "restricted" },
];

export interface View {
  filter: Filter;
  /** null: every section. An empty string is the questions without one. */
  section: string | null;
  search: string;
}

export const viewKey = (v: View) => JSON.stringify([v.filter, v.section, v.search.trim().toLowerCase()]);

export function matches(q: Question, v: View): boolean {
  const f = FILTERS.find((x) => x.id === v.filter) ?? FILTERS[0]!;
  const s = v.search.trim().toLowerCase();
  return (
    f.test(q) &&
    (v.section === null || (q.section ?? "") === v.section) &&
    (!s || [q.text, q.display_id, q.vendor_question_id, q.section, q.current?.text].some((t) => t?.toLowerCase().includes(s)))
  );
}

/** The listed questions and the one being edited.
 *
 *  A question picked in this view stays listed after it stops matching (approving under "Unresolved" must
 *  not make the list jump). Once the view changes, only matching questions remain, and the editor moves to
 *  the first of them rather than keep a question the list no longer shows. */
export function resolveView(all: Question[], v: View, picked: { id: string | null; key: string }): { visible: Question[]; current: Question | null } {
  const held = picked.key === viewKey(v) ? picked.id : null;
  const visible = all.filter((q) => q.id === held || matches(q, v));
  return { visible, current: visible.find((q) => q.id === picked.id) ?? visible[0] ?? null };
}

/** The next question still to resolve in this list: below the given one first, then from the top. */
export function nextUnresolved(visible: Question[], fromId: string): Question | null {
  const at = visible.findIndex((q) => q.id === fromId);
  return [...visible.slice(at + 1), ...visible.slice(0, Math.max(0, at))].find((q) => q.id !== fromId && !isResolved(q)) ?? null;
}

export interface SectionProgress {
  name: string;
  total: number;
  resolved: number;
}

export function sectionProgress(all: Question[]): SectionProgress[] {
  const out = new Map<string, SectionProgress>();
  for (const q of all) {
    const name = q.section ?? "";
    const s = out.get(name) ?? { name, total: 0, resolved: 0 };
    s.total += 1;
    if (isResolved(q)) s.resolved += 1;
    out.set(name, s);
  }
  return [...out.values()];
}
