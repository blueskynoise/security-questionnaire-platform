import { AlertTriangle, Flag, History, Info } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../../lib/cn";
import { formatNumber } from "../../lib/format";
import { Badge } from "../ui/Badge";
import { Tooltip } from "../ui/Overlay";

export interface ProvenanceItem {
  displayId: string;
  label: string;
  date?: string;
  origin: "live" | "historical_import" | "sme" | "manual";
}

const ORIGIN_LABEL: Record<ProvenanceItem["origin"], string> = {
  live: "Live questionnaire",
  historical_import: "Historical import",
  sme: "Expert input",
  manual: "Entered manually",
};

export function ProvenanceList({ items }: { items: ProvenanceItem[] }) {
  if (items.length === 0) return <p className="text-sm text-fg-muted">No recorded sources.</p>;
  return (
    <ul aria-label="Sources" className="flex flex-col gap-1.5">
      {items.map((s) => (
        <li key={s.displayId} className="flex flex-wrap items-baseline gap-x-2 text-sm">
          <span className="font-mono text-xs text-fg-muted">{s.displayId}</span>
          <span className="text-fg">{s.label}</span>
          <span className="text-xs text-fg-muted">
            {ORIGIN_LABEL[s.origin]}
            {s.date ? ` · ${s.date}` : ""}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** Historical answers are always labeled as unverified (04 §2). */
export function HistoricalAnswerCard({
  displayId,
  date,
  text,
  conflicts,
}: {
  displayId: string;
  date: string;
  text: string;
  conflicts?: number;
}) {
  return (
    <article className="rounded-md border border-border bg-surface p-3">
      <header className="mb-1 flex flex-wrap items-center gap-2 text-xs text-fg-muted">
        <History size={12} aria-hidden="true" />
        <span className="font-mono">{displayId}</span>
        <span>{date}</span>
        <Badge tone="warning">Previously communicated · not verified</Badge>
        {conflicts ? <Badge tone="danger" icon={<Flag size={12} />}>Conflicts ({conflicts})</Badge> : null}
      </header>
      <p className="text-sm whitespace-pre-wrap text-fg">{text}</p>
    </article>
  );
}

export interface ValidationFlag {
  id: string;
  severity: "hard" | "advisory";
  message: string;
}

/** Hard failures block; advisory flags inform and are never mandatory tasks (D20). */
export function ValidationFlags({ flags }: { flags: ValidationFlag[] }) {
  if (flags.length === 0) return null;
  return (
    <ul aria-label="Validation flags" className="flex flex-col gap-1">
      {flags.map((f) => (
        <li
          key={f.id}
          className={cn(
            "flex items-start gap-2 rounded-md px-3 py-2 text-sm text-fg",
            f.severity === "hard" ? "bg-danger-bg" : "bg-info-bg",
          )}
        >
          {f.severity === "hard" ? (
            <AlertTriangle size={14} className="mt-0.5 shrink-0 text-danger" aria-hidden="true" />
          ) : (
            <Info size={14} className="mt-0.5 shrink-0 text-info" aria-hidden="true" />
          )}
          <span>
            <span className="font-semibold">{f.severity === "hard" ? "Must fix: " : "Advisory: "}</span>
            {f.message}
          </span>
        </li>
      ))}
    </ul>
  );
}

/**
 * A metric value with its sample size and definition. Unavailable metrics say why and are never shown as 0
 * (07, D10). Evidence level labels observed vs inferred vs validated values.
 */
export function MetricTile({
  label,
  value,
  n,
  definition,
  unavailableReason,
  evidence = "observed",
  drillDown,
}: {
  label: string;
  value?: string | number | null;
  n?: number;
  definition: string;
  unavailableReason?: string;
  evidence?: "observed" | "inferred" | "validated";
  drillDown?: ReactNode;
}) {
  const unavailable = value === null || value === undefined || !!unavailableReason;
  return (
    <section aria-label={label} className="flex flex-col gap-1 rounded-lg border border-border bg-surface p-5 shadow-card">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-medium text-fg-muted">{label}</h3>
        <Tooltip content={definition}>
          <button type="button" aria-label={`Definition of ${label}`} className="rounded-sm text-fg-muted hover:text-fg">
            <Info size={14} aria-hidden="true" />
          </button>
        </Tooltip>
      </div>
      {unavailable ? (
        <p className="text-sm text-fg-muted">
          <span className="font-semibold text-fg">Unavailable</span> — {unavailableReason ?? "not enough data yet."}
        </p>
      ) : (
        <p className="text-xl font-semibold text-fg tabular-nums">{typeof value === "number" ? formatNumber(value) : value}</p>
      )}
      <div className="flex items-center gap-2 text-xs text-fg-muted">
        {!unavailable && n !== undefined && <span>n = {formatNumber(n)}</span>}
        {/* Counted values are the norm; only the other kinds of evidence are called out. */}
        {!unavailable && evidence !== "observed" && <Badge tone={evidence === "validated" ? "success" : "warning"}>{evidence === "validated" ? "Validated" : "Inferred"}</Badge>}
        {drillDown}
      </div>
    </section>
  );
}

/** Word-level diff for answer or interpretation versions. */
export function DiffView({ before, after }: { before: string; after: string }) {
  const parts = diffWords(before, after);
  return (
    <p className="rounded-md border border-border bg-surface p-3 text-sm leading-relaxed text-fg" aria-label="Changes">
      {parts.map((p, i) =>
        p.op === "same" ? (
          <span key={i}>{p.text}</span>
        ) : p.op === "add" ? (
          <ins key={i} className="rounded-sm bg-success-bg text-success no-underline">
            <span className="sr-only">added: </span>
            {p.text}
          </ins>
        ) : (
          <del key={i} className="rounded-sm bg-danger-bg text-danger">
            <span className="sr-only">removed: </span>
            {p.text}
          </del>
        ),
      )}
    </p>
  );
}

export function diffWords(a: string, b: string): { op: "same" | "add" | "del"; text: string }[] {
  const x = a.split(/(\s+)/);
  const y = b.split(/(\s+)/);
  const dp: number[][] = Array.from({ length: x.length + 1 }, () => new Array<number>(y.length + 1).fill(0));
  for (let i = x.length - 1; i >= 0; i--)
    for (let j = y.length - 1; j >= 0; j--)
      dp[i]![j] = x[i] === y[j] ? dp[i + 1]![j + 1]! + 1 : Math.max(dp[i + 1]![j]!, dp[i]![j + 1]!);
  const out: { op: "same" | "add" | "del"; text: string }[] = [];
  const push = (op: "same" | "add" | "del", text: string) => {
    const last = out[out.length - 1];
    if (last && last.op === op) last.text += text;
    else out.push({ op, text });
  };
  let i = 0;
  let j = 0;
  while (i < x.length && j < y.length) {
    if (x[i] === y[j]) {
      push("same", x[i]!);
      i++;
      j++;
    } else if (dp[i + 1]![j]! >= dp[i]![j + 1]!) push("del", x[i++]!);
    else push("add", y[j++]!);
  }
  while (i < x.length) push("del", x[i++]!);
  while (j < y.length) push("add", y[j++]!);
  return out;
}
