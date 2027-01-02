import { useQuery } from "@tanstack/react-query";
import { LibraryBuild } from "../../components/LibraryBuild";
import { Badge } from "../../components/ui/Badge";
import { Alert, ErrorState, LoadingBlock } from "../../components/ui/Feedback";
import type { SessionInfo } from "../../lib/api";
import { formatDateTime, formatNumber, plural } from "../../lib/format";
import { COVERAGE_LABELS, EXCLUSION_LABELS, HISTORY_KEY, historyApi, type Run } from "../../lib/history";

const STATE: Record<string, { label: string; tone: "success" | "danger" | "info" | "neutral" }> = {
  completed: { label: "Done", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
  cancelled: { label: "Stopped", tone: "neutral" },
  running: { label: "Running", tone: "info" },
  queued: { label: "Waiting to start", tone: "info" },
};

const num = (r: Run, k: string) => Number((r.stats as Record<string, unknown> | null)?.[k] ?? 0);

/** What each analysis read and produced, and proof that no answer was lost on the way. */
export function Analysis({ session }: { session: SessionInfo }) {
  const runs = useQuery({
    queryKey: [...HISTORY_KEY, "runs"],
    queryFn: historyApi.runs,
    refetchInterval: (q) => ((q.state.data ?? []).some((r) => r.status === "queued" || r.status === "running") ? 1500 : false),
  });
  const cov = useQuery({ queryKey: [...HISTORY_KEY, "coverage", runs.data?.[0]?.status], queryFn: historyApi.coverage });
  const c = cov.data;
  if (runs.error) return <ErrorState title="Couldn't load the analysis history" error={runs.error} onRetry={() => runs.refetch()} />;
  if (!runs.data) return <LoadingBlock label="Loading the analysis history" />;
  const ended = [...Object.entries(c?.claims_by_state ?? {}).map(([k, n]) => [COVERAGE_LABELS[k] ?? k, n] as const), ...Object.entries(c?.excluded_by_reason ?? {}).map(([k, n]) => [`Answers left out: ${(EXCLUSION_LABELS[k] ?? k).toLowerCase()}`, n] as const)];
  return (
    <div className="flex flex-col gap-8">
      <LibraryBuild session={session} />
      {c?.run && (
        <section aria-labelledby="cov-h">
          <h2 id="cov-h" className="text-base font-semibold text-fg">
            Where every sentence went
          </h2>
          <p className="mt-0.5 text-sm text-fg-muted">Each sentence of each past answer is counted once.</p>
          <dl className="mt-3 grid grid-cols-1 gap-x-8 text-sm sm:grid-cols-2">
            {ended.map(([label, n]) => (
              <div key={label} className="flex justify-between gap-4 border-b border-border py-2">
                <dt className="text-fg-muted">{label}</dt>
                <dd className="font-medium text-fg tabular-nums">{formatNumber(n)}</dd>
              </div>
            ))}
          </dl>
          {!c.reconciles && (
            <div className="mt-3">
              <Alert tone="danger" title="The numbers don't add up">
                Some sentences were not counted. Please report this as a defect.
              </Alert>
            </div>
          )}
        </section>
      )}
      {runs.data.length > 0 && (
        <section aria-labelledby="runs-h">
          <h2 id="runs-h" className="mb-3 text-base font-semibold text-fg">
            Every analysis
          </h2>
          <ul className="divide-y divide-border rounded-lg border border-border bg-surface text-sm shadow-card">
            {runs.data.map((r) => {
              const s = STATE[r.status] ?? { label: r.status, tone: "neutral" as const };
              const ms = num(r, "total_ms");
              return (
                <li key={r.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3">
                  <Badge tone={s.tone}>{s.label}</Badge>
                  <span className="min-w-0 flex-1 text-fg">
                    {formatDateTime(r.created_at)}
                    {r.error && <span className="ml-3 text-danger">{r.error.message}</span>}
                  </span>
                  <span className="text-xs text-fg-muted tabular-nums">
                    {[plural(r.input_count, "answer"), num(r, "claims") > 0 && plural(num(r, "claims"), "sentence"), ms > 0 && `${(ms / 1000).toFixed(1)} s`].filter(Boolean).join(" · ")}
                  </span>
                  <span className="font-mono text-xs text-fg-muted">{r.display_id}</span>
                </li>
              );
            })}
          </ul>
        </section>
      )}
    </div>
  );
}
