export function formatDateTime(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });
}

const relative = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
/** "3 hours ago", "yesterday"; a plain date once that is clearer. */
export function formatRelative(iso: string, now = new Date()): string {
  const seconds = (now.getTime() - new Date(iso).getTime()) / 1000;
  if (seconds < 45) return "just now";
  if (seconds < 3600) return relative.format(-Math.round(seconds / 60), "minute");
  if (seconds < 86_400) return relative.format(-Math.round(seconds / 3600), "hour");
  if (seconds < 7 * 86_400) return relative.format(-Math.round(seconds / 86_400), "day");
  return formatDate(iso);
}

const number = new Intl.NumberFormat();
/** 2405 → 2,405 (in the reader's own format). */
export const formatNumber = (n: number): string => number.format(n);

export const plural = (n: number, one: string, many = `${one}s`): string => `${formatNumber(n)} ${n === 1 ? one : many}`;

export interface Due {
  text: string;
  tone: "danger" | "warning" | "neutral";
}

/** How far away a due date is, in calendar days where the reader is. */
export function dueIn(iso: string, now = new Date()): Due {
  const day = (d: Date) => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86_400_000;
  const days = day(new Date(iso)) - day(now);
  if (days < 0) return { text: days === -1 ? "1 day overdue" : `${-days} days overdue`, tone: "danger" };
  if (days === 0) return { text: "Due today", tone: "warning" };
  if (days === 1) return { text: "Due tomorrow", tone: "warning" };
  return { text: `Due in ${days} days`, tone: days <= 3 ? "warning" : "neutral" };
}

export const ROLE_LABELS: Record<string, string> = {
  admin: "Administrator",
  compliance: "Compliance",
  approver: "Approver",
  sme: "Subject-matter expert",
  viewer: "Viewer",
};

export const SCOPE_KIND_LABELS: Record<string, string> = {
  product: "Product",
  team: "Team",
  business_unit: "Business unit",
  service: "Service",
  other: "Other",
};

const month = new Intl.DateTimeFormat(undefined, { month: "short", year: "numeric", timeZone: "UTC" });
/** "Oct 2026", for dates whose day adds nothing. */
export const formatMonth = (iso: string): string => month.format(new Date(iso));
