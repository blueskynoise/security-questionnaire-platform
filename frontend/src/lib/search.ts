// One search over everything a person may open. Mirrors sqp/search.py; a section without the right is absent.
import { api } from "./api";
import type { Decision, PastGroup } from "./history";
import type { ItemSummary } from "./knowledge";
import type { TopicRow } from "./review";
import type { Tone } from "../components/ui/Badge";

interface Section<T> {
  total: number;
  items: T[];
}

export interface QuestionHit {
  id: string;
  questionnaire_id: string;
  questionnaire: string;
  text: string;
  status: string;
  answer: string | null;
  completed: boolean;
}

export interface QuestionnaireHit {
  id: string;
  display_id: string;
  title: string;
  customer: string | null;
  origin: "live" | "historical";
  status: string;
  date: string | null;
}

export interface Found {
  q: string;
  statements?: Section<ItemSummary> & { closest: boolean };
  past?: Section<PastGroup> & { answers: number; closest: boolean };
  decisions?: Section<TopicRow>;
  questions?: Section<QuestionHit>;
  questionnaires?: Section<QuestionnaireHit>;
}

export const searchApi = {
  everything: (q: string, signal?: AbortSignal) => api<Found>(`/api/search?q=${encodeURIComponent(q.slice(0, 300))}`, { signal }),
};

/** In a few words, whether a library statement may be relied on. The first thing in the way wins. */
export function standing(s: Pick<ItemSummary, "status" | "readiness" | "freshness" | "open_flags" | "disclosure">): { label: string; tone: Tone } {
  if (s.status === "suspended") return { label: "Suspended", tone: "warning" };
  if (s.status === "archived" || s.status === "rejected") return { label: "Archived", tone: "neutral" };
  if (s.status === "draft") return { label: "Draft", tone: "neutral" };
  if (s.open_flags) return { label: "Flagged", tone: "warning" };
  if (s.freshness.stale) return { label: "Review overdue", tone: "warning" };
  if (s.disclosure === "internal") return { label: "Internal only", tone: "warning" };
  if (s.disclosure === "restricted") return { label: "Restricted", tone: "danger" };
  if (s.readiness.blockers.includes("contradiction_unresolved")) return { label: "Contradicted", tone: "danger" };
  if (!s.readiness.ready) return { label: "Can't be used yet", tone: "warning" };
  return s.disclosure === "nda" ? { label: "Approved, under NDA", tone: "info" } : { label: "Approved", tone: "success" };
}

/** What a person should know about a past answer before relying on it. */
export function decisionLabel(d: Decision | null): { label: string; tone: Tone } | null {
  if (!d) return null;
  if (d.status === "settled") return { label: "Decided", tone: "neutral" };
  if (d.category === "conflict") return { label: "Past answers disagree", tone: "danger" };
  if (d.category === "outdated") return { label: "Possibly outdated", tone: "warning" };
  if (d.category === "kept_out") return null;
  return { label: "Waiting for a decision", tone: "info" };
}

export const decisionLink = (d: Decision) => `/review?${d.status === "open" ? (d.category === "kept_out" ? "view=kept_out&" : "") : `view=${d.status}&`}topic=${d.topic_id}`;
