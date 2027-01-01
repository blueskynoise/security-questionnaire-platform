import { Badge } from "../../components/ui/Badge";
import { ProgressBar } from "../../components/ui/Page";
import { dueIn, formatDate, formatNumber } from "../../lib/format";
import type { Questionnaire } from "../../lib/questionnaires";

/** What needs attention first: open work by due date (no date last), then completed work, newest first. */
export function byUrgency(a: Questionnaire, b: Questionnaire): number {
  if (a.status !== b.status) return a.status === "open" ? -1 : 1;
  if (a.status === "open" && a.due_at !== b.due_at) {
    if (!a.due_at) return 1;
    if (!b.due_at) return -1;
    return a.due_at < b.due_at ? -1 : 1;
  }
  return a.created_at < b.created_at ? 1 : -1;
}

export function DueDate({ q }: { q: Questionnaire }) {
  if (!q.due_at) return <span className="text-fg-muted">{q.status === "open" ? "No due date" : "—"}</span>;
  const date = formatDate(q.due_at);
  if (q.status !== "open") return <span className="text-fg-muted">{date}</span>;
  const due = dueIn(q.due_at);
  return (
    <span title={date} className="whitespace-nowrap">
      {due.tone === "neutral" ? <span className="text-fg-muted">{due.text}</span> : <Badge tone={due.tone}>{due.text}</Badge>}
    </span>
  );
}

export function Progress({ q }: { q: Questionnaire }) {
  const { total, resolved } = q.progress;
  if (!total) return <span className="text-xs whitespace-nowrap text-fg-muted">No questions yet</span>;
  return (
    <div className="flex items-center gap-3" title={`${resolved} of ${total} resolved`}>
      <ProgressBar value={resolved} total={total} className="w-24 shrink-0" />
      <span className="text-xs whitespace-nowrap text-fg-muted tabular-nums">
        {formatNumber(resolved)} / {formatNumber(total)}
      </span>
    </div>
  );
}
