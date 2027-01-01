import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Sparkles, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Alert, ErrorState, LoadingBlock } from "../../components/ui/Feedback";
import { Select } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { useToast } from "../../components/ui/Toast";
import { ApiError } from "../../lib/api";
import {
  ACTIVE_RUN,
  FLAG_LABEL,
  GEN_KEY,
  generationApi,
  OUTCOME_LABEL,
  usd,
  type GenResult,
  type Run,
} from "../../lib/generation";
import type { Question } from "../../lib/questionnaires";

const statusKey = (qn: string) => [...GEN_KEY, "status", qn];
const resultsKey = (qn: string) => [...GEN_KEY, "results", qn];

/** The generation state of one questionnaire: readiness, the latest run (polled while active) and the
 *  latest result per question. When a run finishes, the question list is refetched. */
export function useGeneration(questionnaireId: string, enabled: boolean) {
  const qc = useQueryClient();
  const status = useQuery({ queryKey: statusKey(questionnaireId), queryFn: () => generationApi.status(questionnaireId), enabled });
  const latest = status.data?.latest_run ?? null;
  const active = !!latest && ACTIVE_RUN.includes(latest.status);
  const run = useQuery({
    queryKey: [...GEN_KEY, "run", latest?.id],
    queryFn: () => generationApi.run(latest!.id),
    enabled: enabled && active,
    refetchInterval: (q) => (q.state.data && !ACTIVE_RUN.includes(q.state.data.status) ? false : 1500),
  });
  const current: Run | null = run.data && run.data.id === latest?.id ? run.data : latest;
  const results = useQuery({ queryKey: resultsKey(questionnaireId), queryFn: () => generationApi.results(questionnaireId), enabled });
  const lastDone = useRef<number>(-1);
  useEffect(() => {
    if (!current) return;
    // Refresh answers and results as questions finish, and once more when the run ends.
    if (current.done !== lastDone.current || !ACTIVE_RUN.includes(current.status)) {
      lastDone.current = current.done;
      void qc.invalidateQueries({ queryKey: resultsKey(questionnaireId) });
      void qc.invalidateQueries({ queryKey: ["questions", questionnaireId] });
      if (!ACTIVE_RUN.includes(current.status) && status.data?.latest_run && ACTIVE_RUN.includes(status.data.latest_run.status)) {
        void qc.invalidateQueries({ queryKey: statusKey(questionnaireId) });
      }
    }
  }, [current, qc, questionnaireId, status.data]);
  const byQuestion = new Map<string, GenResult>((results.data?.results ?? []).map((r) => [r.question_id, r]));
  return { status, run: current, active: !!current && ACTIVE_RUN.includes(current.status), byQuestion, results };
}

type Gen = ReturnType<typeof useGeneration>;

/** Header control: draft one, selected or all unresolved questions, with progress and cancellation.
 *  Nothing is approved or submitted; drafts wait for a person. */
export function GenerationBar({
  questionnaireId,
  gen,
  current,
  selectedIds,
  unresolvedCount,
  open,
}: {
  questionnaireId: string;
  gen: Gen;
  current: Question | null;
  selectedIds: string[];
  unresolvedCount: number;
  open: boolean;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const [dialog, setDialog] = useState(false);
  const [scope, setScope] = useState<"one" | "selected" | "unresolved">("one");
  const [dest, setDest] = useState<string>("");
  const s = gen.status.data;
  const start = useMutation({
    mutationFn: () =>
      generationApi.start({
        questionnaire_id: questionnaireId,
        scope,
        question_ids: scope === "one" ? (current ? [current.id] : []) : scope === "selected" ? selectedIds : undefined,
        destination_id: dest || s?.default_destination_id || "",
      }),
    onSuccess: () => {
      setDialog(false);
      void qc.invalidateQueries({ queryKey: statusKey(questionnaireId) });
      toast("Drafting started. Drafts are never approved automatically.");
    },
  });
  const cancel = useMutation({
    mutationFn: () => generationApi.cancel(gen.run!.id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: [...GEN_KEY] }),
  });
  if (!s || !s.can_generate || !open) return null;
  const run = gen.run;
  if (gen.active && run) {
    return (
      <div className="flex items-center gap-2 text-xs" role="status" aria-live="polite">
        <Sparkles size={14} aria-hidden="true" className="text-accent" />
        <span className="tabular-nums text-fg">
          {run.status === "queued" ? "Waiting for the worker" : run.status === "cancelling" ? "Cancelling" : "Drafting"} · {run.done} of {run.total}
        </span>
        <progress max={run.total || 1} value={run.done} className="h-1.5 w-24" aria-label="Drafting progress" />
        {run.status !== "cancelling" && (
          <Button size="sm" variant="ghost" icon={<Square size={12} aria-hidden="true" />} onClick={() => cancel.mutate()} loading={cancel.isPending}>
            Cancel
          </Button>
        )}
      </div>
    );
  }
  const ready = s.destinations.filter((d) => d.ready);
  const finished = run && !ACTIVE_RUN.includes(run.status) ? run : null;
  const err = start.error instanceof ApiError ? start.error : null;
  return (
    <>
      {finished?.error_message && (
        <span className="text-xs text-warning" role="status">
          {finished.error_message}
        </span>
      )}
      <Button size="sm" icon={<Sparkles size={14} aria-hidden="true" />} onClick={() => setDialog(true)}>
        Draft with AI
      </Button>
      <Dialog open={dialog} onOpenChange={setDialog} title="Draft answers with AI">
        <div className="flex flex-col gap-3 text-sm">
          {ready.length === 0 ? (
            <Alert tone="warning" title="AI drafting is not available">
              <ul className="list-disc pl-4">
                {s.destinations.length === 0 && <li>No AI provider is configured.</li>}
                {s.destinations.flatMap((d) => d.blocking.map((b) => <li key={d.id + b.code}>{d.name}: {b.message}</li>))}
              </ul>
              <p className="mt-1">An administrator can change this in Settings → AI processing. You can keep answering manually.</p>
            </Alert>
          ) : (
            <>
              <fieldset className="flex flex-col gap-1.5">
                <legend className="mb-1 text-xs font-medium text-fg-muted">Questions</legend>
                <label className="flex items-center gap-2">
                  <input type="radio" name="scope" checked={scope === "one"} onChange={() => setScope("one")} disabled={!current} /> This question
                  {current && <span className="text-fg-muted">({current.display_id})</span>}
                </label>
                <label className="flex items-center gap-2">
                  <input type="radio" name="scope" checked={scope === "selected"} onChange={() => setScope("selected")} disabled={!selectedIds.length} /> Selected ({selectedIds.length})
                </label>
                <label className="flex items-center gap-2">
                  <input type="radio" name="scope" checked={scope === "unresolved"} onChange={() => setScope("unresolved")} disabled={!unresolvedCount} /> All unresolved ({unresolvedCount})
                </label>
              </fieldset>
              {ready.length > 1 && (
                <label className="flex flex-col gap-1">
                  <span className="text-xs font-medium text-fg-muted">Provider and model</span>
                  <Select value={dest || s.default_destination_id || ""} onChange={(e) => setDest(e.target.value)}>
                    {ready.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name} · {d.model}
                      </option>
                    ))}
                  </Select>
                </label>
              )}
              {ready.length === 1 && (
                <p className="text-fg-muted">
                  Uses {ready[0]!.name} ({ready[0]!.model}).
                </p>
              )}
              <ul className="list-disc pl-4 text-xs text-fg-muted">
                <li>Only approved knowledge this questionnaire may use is sent, and only what the processing policy authorizes.</li>
                <li>A question that already has an answer gets a suggestion; the answer is not changed.</li>
                <li>Drafts are never approved or exported automatically.</li>
                <li>
                  Spending this month (estimate): {usd(s.usage.month_estimated_usd)} of {usd(s.usage.monthly_limit_usd)}.
                </li>
              </ul>
              {err && <Alert tone="danger">{err.message}</Alert>}
              <div className="flex justify-end gap-2">
                <Button onClick={() => setDialog(false)}>Cancel</Button>
                <Button
                  variant="primary"
                  icon={<Sparkles size={14} aria-hidden="true" />}
                  onClick={() => start.mutate()}
                  loading={start.isPending}
                  disabled={(scope === "one" && !current) || (scope === "selected" && !selectedIds.length)}
                >
                  Start drafting
                </Button>
              </div>
            </>
          )}
        </div>
      </Dialog>
    </>
  );
}

/** Why this question was drafted or left unresolved, what knowledge supported it, and any suggestion. */
export function GenerationResultPanel({
  questionnaireId,
  q,
  gen,
  canAct,
  hasLocalDraft,
}: {
  questionnaireId: string;
  q: Question;
  gen: Gen;
  canAct: boolean;
  hasLocalDraft: boolean;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const r = gen.byQuestion.get(q.id);
  const done = () => {
    void qc.invalidateQueries({ queryKey: resultsKey(questionnaireId) });
    void qc.invalidateQueries({ queryKey: ["questions", questionnaireId] });
  };
  // The suggestion applies on top of the answer it was made beside. If the answer changed since, the
  // person must confirm replacing the newer version explicitly (the server rejects a stale base).
  const [confirmStale, setConfirmStale] = useState(false);
  const apply = useMutation({
    mutationFn: (replaceNewer: boolean) =>
      generationApi.apply(r!.id, replaceNewer ? (q.current?.id ?? null) : (r!.suggestion?.base_version_id ?? null)),
    onSuccess: () => {
      done();
      toast("Suggestion saved as the current answer. It still needs approval.");
    },
  });
  const dismiss = useMutation({ mutationFn: () => generationApi.dismiss(r!.id), onSuccess: done });
  const stale = !!r?.suggestion && (r.suggestion.base_version_id ?? null) !== (q.current?.id ?? null);
  if (gen.results.isLoading) return <LoadingBlock label="Loading AI results" rows={2} />;
  if (gen.results.error) return <ErrorState title="Couldn't load AI results" error={gen.results.error} onRetry={() => gen.results.refetch()} />;
  if (!r) return <p className="text-sm text-fg-muted">Not drafted with AI. Use “Draft with AI” or answer manually.</p>;
  const o = OUTCOME_LABEL[r.outcome];
  const ret = r.retrieval;
  const err = (apply.error ?? dismiss.error) instanceof ApiError ? ((apply.error ?? dismiss.error) as ApiError) : null;
  return (
    <section aria-label="AI drafting result" className="flex flex-col gap-2 text-sm">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone={o.tone}>{o.label}</Badge>
        {r.applied && <Badge tone="neutral">Applied</Badge>}
      </div>
      {r.explanation && <p className="text-fg">{r.explanation}</p>}
      {r.flags.length > 0 && (
        <div>
          <h3 className="text-xs font-medium text-fg-muted">Check before approving</h3>
          <ul className="mt-1 flex flex-col gap-1">
            {r.flags.map((f) => (
              <li key={f} className="flex items-start gap-1.5 text-xs text-warning">
                <AlertTriangle size={12} aria-hidden="true" className="mt-0.5 shrink-0" />
                {FLAG_LABEL[f] ?? f}
              </li>
            ))}
          </ul>
        </div>
      )}
      {r.suggestion && !r.applied && (
        <div className="rounded-md border border-info/40 bg-surface-sunken p-2">
          <h3 className="text-xs font-medium text-fg-muted">Suggested answer (not applied)</h3>
          {r.suggestion.choice && <p className="font-medium text-fg">{r.suggestion.choice}</p>}
          <p className="whitespace-pre-wrap text-fg">{r.suggestion.text}</p>
          {stale && (
            <p className="mt-1 text-xs text-warning">The answer changed after this suggestion was made. Using it would replace the newer answer with a new version.</p>
          )}
          {canAct && (
            <div className="mt-2 flex flex-wrap gap-2">
              {stale && !confirmStale ? (
                <Button size="sm" variant="secondary" onClick={() => setConfirmStale(true)} disabled={hasLocalDraft || q.status === "approved"}>
                  Use suggestion…
                </Button>
              ) : (
                <Button size="sm" onClick={() => apply.mutate(stale)} loading={apply.isPending} disabled={hasLocalDraft || q.status === "approved"} title={hasLocalDraft ? "Save or discard your edits first" : undefined}>
                  {stale ? "Replace the newer answer" : "Use suggestion"}
                </Button>
              )}
              <Button size="sm" variant="ghost" onClick={() => dismiss.mutate()} loading={dismiss.isPending}>
                Dismiss
              </Button>
            </div>
          )}
          {q.status === "approved" && <p className="mt-1 text-xs text-fg-muted">Reopen the question to use this suggestion; the approved answer is kept.</p>}
        </div>
      )}
      {err && <Alert tone="danger">{err.message}</Alert>}
      <div>
        <h3 className="text-xs font-medium text-fg-muted">Knowledge it relied on</h3>
        {r.cited.length === 0 ? (
          <p className="text-xs text-fg-muted">None cited.</p>
        ) : (
          <ul className="mt-1 flex flex-col gap-1.5">
            {r.cited.map((c) =>
              c.eligible ? (
                <li key={c.revision_id} className="rounded-md border border-border p-1.5 text-xs">
                  <Link className="font-mono text-accent underline" to={`/corpus?item=${c.item_id}`}>
                    {c.display_id}
                  </Link>{" "}
                  <span className="text-fg-muted">r{c.rev}</span>
                  <p className="text-fg">{c.statement}</p>
                  {c.limitations && <p className="text-fg-muted">Limits: {c.limitations}</p>}
                </li>
              ) : (
                <li key={c.revision_id} className="rounded-md border border-warning/40 p-1.5 text-xs text-warning">
                  A cited statement is no longer eligible here{c.labels.length ? `: ${c.labels.join(", ")}` : ""}.
                </li>
              ),
            )}
          </ul>
        )}
      </div>
      <dl className="grid grid-cols-2 gap-x-2 gap-y-0.5 text-xs text-fg-muted">
        <dt>Knowledge searched by</dt>
        <dd className="text-fg">{ret.method === "semantic" ? "Meaning (local model)" : "Shared words"}</dd>
        <dt>Eligible statements found</dt>
        <dd className="text-fg tabular-nums">{ret.eligible ?? "—"}</dd>
        <dt>Found but not usable here</dt>
        <dd className="text-fg tabular-nums">{ret.ineligible ?? "—"}</dd>
        {ret.ineligible_reasons && ret.ineligible_reasons.length > 0 && (
          <>
            <dt>Why not usable</dt>
            <dd className="text-fg">{ret.ineligible_reasons.join(", ")}</dd>
          </>
        )}
        {ret.discovery_complete === false && (
          <>
            <dt>Search</dt>
            <dd className="text-warning">Stopped at its safety limit; some knowledge may not have been considered.</dd>
          </>
        )}
        <dt>Tokens (provider-reported)</dt>
        <dd className="text-fg tabular-nums">{r.input_tokens == null ? "not reported" : `${r.input_tokens} in · ${r.output_tokens ?? "?"} out`}</dd>
      </dl>
    </section>
  );
}
