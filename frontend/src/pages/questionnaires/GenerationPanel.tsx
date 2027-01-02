import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Plus, Sparkles, Square } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Alert, ErrorState, Spinner } from "../../components/ui/Feedback";
import { Select } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { useToast } from "../../components/ui/Toast";
import { ApiError } from "../../lib/api";
import { ACTIVE_RUN, CATEGORY, FLAG_LABEL, GEN_KEY, generationApi, type CitedStatement, type GenResult, type GenResults, type GenStatus, type Run } from "../../lib/generation";
import type { Question } from "../../lib/questionnaires";

const statusKey = (qn: string) => [...GEN_KEY, "status", qn];
const resultsKey = (qn: string) => [...GEN_KEY, "results", qn];

/** The AI drafting state of one questionnaire: readiness, the latest run (polled while active) and the
 *  latest result per question. A question being drafted again has no result until the new one arrives. */
export function useGeneration(questionnaireId: string, enabled: boolean) {
  const qc = useQueryClient();
  const toast = useToast();
  const status = useQuery({ queryKey: statusKey(questionnaireId), queryFn: () => generationApi.status(questionnaireId), enabled });
  const latest = status.data?.latest_run ?? null;
  const polled = !!latest && ACTIVE_RUN.includes(latest.status);
  const poll = useQuery({
    queryKey: [...GEN_KEY, "run", latest?.id],
    queryFn: () => generationApi.run(latest!.id),
    enabled: enabled && polled,
    refetchInterval: (q) => (q.state.data && !ACTIVE_RUN.includes(q.state.data.status) ? false : 1500),
  });
  const run: Run | null = poll.data && poll.data.id === latest?.id ? poll.data : latest;
  const active = !!run && ACTIVE_RUN.includes(run.status);
  const results = useQuery({ queryKey: resultsKey(questionnaireId), queryFn: () => generationApi.results(questionnaireId), enabled });
  const seen = useRef("");
  useEffect(() => {
    if (!run) return;
    const now = `${run.id} ${run.done} ${run.status}`;
    const before = seen.current;
    seen.current = now;
    if (!before || before === now) return;
    // A question finished, or the run did: show its answer and its result together.
    void qc.invalidateQueries({ queryKey: resultsKey(questionnaireId) });
    void qc.invalidateQueries({ queryKey: ["questions", questionnaireId] });
    if (!ACTIVE_RUN.includes(run.status)) {
      void qc.invalidateQueries({ queryKey: statusKey(questionnaireId) });
      void qc.invalidateQueries({ queryKey: ["questionnaire", questionnaireId] });
    }
  }, [run, qc, questionnaireId]);

  const start = useMutation({
    mutationFn: (v: { scope: Run["scope"]; ids?: string[]; destination?: string }) =>
      generationApi.start({
        questionnaire_id: questionnaireId,
        scope: v.scope,
        question_ids: v.ids,
        destination_id: v.destination || status.data?.default_destination_id || "",
      }),
    onSuccess: (r, v) => {
      // Before anything is refetched, the questions being drafted stop showing their old result.
      void qc.cancelQueries({ queryKey: resultsKey(questionnaireId) });
      qc.setQueryData<GenResults>(resultsKey(questionnaireId), (d) => ({ results: d?.results ?? [], pending: [...(d?.pending ?? []), ...(v.ids ?? [])] }));
      qc.setQueryData<GenStatus>(statusKey(questionnaireId), (d) => d && { ...d, latest_run: r });
      seen.current = `${r.id} ${r.done} ${r.status}`;
      void qc.invalidateQueries({ queryKey: resultsKey(questionnaireId) });
    },
    onError: (e) => toast(`Drafting didn't start: ${e.message}`, "danger"),
  });

  const pending = useMemo(() => new Set(active ? (results.data?.pending ?? []) : []), [results.data, active]);
  const byQuestion = useMemo(
    () => new Map<string, GenResult>((results.data?.results ?? []).filter((r) => !pending.has(r.question_id)).map((r) => [r.question_id, r])),
    [results.data, pending],
  );
  const s = status.data;
  return { status, run, active, byQuestion, pending, results, start, ready: !!s?.can_generate && !active && s.destinations.some((d) => d.ready) };
}

export type Gen = ReturnType<typeof useGeneration>;
type Scope = Run["scope"];

/** Header control: draft one, selected or all unresolved questions, with progress and cancellation.
 *  Nothing is approved or submitted; drafts wait for a person. */
export function GenerationBar({
  gen,
  current,
  selectedIds,
  unansweredCount,
  open,
  dialog,
  onDialog,
}: {
  gen: Gen;
  current: Question | null;
  selectedIds: string[];
  unansweredCount: number;
  open: boolean;
  /** Which questions the dialog starts from; null while it is closed. */
  dialog: Scope | null;
  onDialog: (s: Scope | null) => void;
}) {
  const qc = useQueryClient();
  const [dest, setDest] = useState<string>("");
  const s = gen.status.data;
  const cancel = useMutation({
    mutationFn: () => generationApi.cancel(gen.run!.id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: [...GEN_KEY] }),
  });
  if (!s || !s.can_generate || !open) return null;
  const run = gen.run;
  if (gen.active && run) {
    return (
      <div className="flex items-center gap-2 text-xs whitespace-nowrap" role="status" aria-live="polite">
        <Sparkles size={14} aria-hidden="true" className="text-accent" />
        <span className="text-fg tabular-nums">
          {run.status === "queued" ? "Starting" : run.status === "cancelling" ? "Stopping" : "Drafting"} · {run.done} of {run.total}
        </span>
        <progress max={run.total || 1} value={run.done} className="h-1.5 w-20" aria-label="Drafting progress" />
        {run.status !== "cancelling" && (
          <Button size="sm" variant="ghost" icon={<Square size={12} aria-hidden="true" />} onClick={() => cancel.mutate()} loading={cancel.isPending}>
            Stop
          </Button>
        )}
      </div>
    );
  }
  const ready = s.destinations.filter((d) => d.ready);
  const scope = dialog ?? "one";
  const scopes: [Scope, string, number][] = [
    ["one", current ? `This question (${current.display_id})` : "This question", current ? 1 : 0],
    ["selected", `Selected (${selectedIds.length})`, selectedIds.length],
    ["unresolved", `All unanswered (${unansweredCount})`, unansweredCount],
  ];
  const size = scopes.find((x) => x[0] === scope)![2];
  return (
    <>
      <Button size="sm" icon={<Sparkles size={14} aria-hidden="true" />} onClick={() => onDialog(selectedIds.length ? "selected" : unansweredCount > 1 ? "unresolved" : "one")}>
        Draft with AI
      </Button>
      <Dialog open={dialog !== null} onOpenChange={(o) => !o && onDialog(null)} title="Draft answers with AI">
        <div className="flex flex-col gap-4 text-sm">
          {ready.length === 0 ? (
            <Alert tone="warning" title="AI drafting is not available">
              <ul className="list-disc pl-4">
                {s.destinations.length === 0 && <li>No AI provider is configured.</li>}
                {s.destinations.flatMap((d) => d.blocking.map((b) => <li key={d.id + b.code}>{b.message}</li>))}
              </ul>
              <p className="mt-1">
                An administrator can set this up in{" "}
                <Link to="/settings/ai" className="font-medium underline">
                  Settings → AI
                </Link>
                . You can keep answering manually.
              </p>
            </Alert>
          ) : (
            <>
              <fieldset className="flex flex-col gap-2">
                <legend className="sr-only">Questions to draft</legend>
                {scopes.map(([id, label, n]) => (
                  <label key={id} className={n ? "flex items-center gap-2 text-fg" : "flex items-center gap-2 text-fg-muted"}>
                    <input type="radio" name="scope" checked={scope === id} onChange={() => onDialog(id)} disabled={!n} /> {label}
                  </label>
                ))}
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
              <p className="text-xs text-fg-muted">
                {ready.length === 1 && `${ready[0]!.name} (${ready[0]!.model}) reads the question and matching approved statements. `}
                Drafts are never approved or exported automatically. An answer you already wrote is not changed: you get a suggestion beside it.
              </p>
              <div className="flex justify-end gap-2">
                <Button onClick={() => onDialog(null)}>Cancel</Button>
                <Button
                  variant="primary"
                  icon={<Sparkles size={14} aria-hidden="true" />}
                  onClick={() =>
                    gen.start.mutate(
                      { scope, ids: scope === "one" ? (current ? [current.id] : []) : scope === "selected" ? selectedIds : undefined, destination: dest },
                      { onSuccess: () => onDialog(null) },
                    )
                  }
                  loading={gen.start.isPending}
                  disabled={!size}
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

export function StatementCard({ c, action }: { c: CitedStatement; action?: React.ReactNode }) {
  if (!c.eligible)
    return (
      <li className="rounded-md border border-dashed border-border p-2.5 text-xs text-warning">
        A statement it used can no longer be used here{c.labels.length ? `: ${c.labels.join(", ")}` : ""}.
      </li>
    );
  return (
    <li className="rounded-md border border-border p-2.5 text-sm">
      <p className="whitespace-pre-wrap text-fg">{c.statement}</p>
      {c.limitations && <p className="mt-1 text-xs text-fg-muted">Limits: {c.limitations}</p>}
      <div className="mt-1.5 flex items-center justify-between gap-2">
        <Link className="text-xs text-accent hover:underline" to={`/corpus?item=${c.item_id}`}>
          {c.display_id}
        </Link>
        {action}
      </div>
    </li>
  );
}

/** What the AI did with this question and why, beside the answer it concerns. */
export function AiResult({
  questionnaireId,
  q,
  gen,
  canAct,
  hasLocalDraft,
  closestInView,
  onInsert,
  inserting,
}: {
  questionnaireId: string;
  q: Question;
  gen: Gen;
  canAct: boolean;
  hasLocalDraft: boolean;
  closestInView: boolean;
  onInsert: (revisionId: string) => void;
  inserting: boolean;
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
    mutationFn: (replaceNewer: boolean) => generationApi.apply(r!.id, replaceNewer ? (q.current?.id ?? null) : (r!.suggestion?.base_version_id ?? null)),
    onSuccess: () => {
      done();
      toast("Suggestion saved as the current answer. It still needs approval.");
    },
  });
  const dismiss = useMutation({ mutationFn: () => generationApi.dismiss(r!.id), onSuccess: done });

  if (gen.pending.has(q.id))
    return (
      <section aria-label="AI drafting result" className="flex items-center gap-2 rounded-lg border border-border p-4 text-sm text-fg-muted">
        <Spinner size={14} label="" /> <span role="status">Drafting this question…</span>
      </section>
    );
  if (gen.results.error) return <ErrorState title="Couldn't load the AI result" error={gen.results.error} onRetry={() => gen.results.refetch()} />;
  if (!r) return null;
  const c = CATEGORY[r.category];
  const ret = r.retrieval;
  const drafted = r.category === "drafted";
  // The draft was replaced by a person's own answer: its explanation no longer describes what is on screen.
  if (drafted && q.current?.id !== r.answer_version_id && q.current?.origin !== "ai_draft_edited") return null;
  const stale = !!r.suggestion && (r.suggestion.base_version_id ?? null) !== (q.current?.id ?? null);
  const error = apply.error ?? dismiss.error;
  const why = r.explanation && r.explanation !== c.next ? r.explanation : null;
  // Beside an open Knowledge panel the closest statements are already in view, with the same button.
  const statements = r.cited.length ? r.cited : closestInView ? [] : r.closest;
  return (
    <section aria-label="AI drafting result" className="flex flex-col gap-3 rounded-lg border border-border p-4 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Sparkles size={14} aria-hidden="true" className="text-fg-muted" />
        <h3 className="font-medium text-fg">{drafted ? "AI draft saved" : c.label}</h3>
        {r.applied && !drafted && <Badge tone="neutral">Used</Badge>}
        {canAct && !r.applied && gen.ready && r.category !== "suggested" && !drafted && (
          <Button size="sm" variant="ghost" className="ml-auto h-7" disabled={hasLocalDraft} loading={gen.start.isPending} onClick={() => gen.start.mutate({ scope: "one", ids: [q.id] })}>
            Try again
          </Button>
        )}
      </div>
      {why && <p className="text-fg">{why}</p>}
      {r.category === "locked" && !!(ret.closer_ineligible_reasons ?? ret.ineligible_reasons)?.length && (
        <p className="text-fg">What is missing: {(ret.closer_ineligible_reasons?.length ? ret.closer_ineligible_reasons : ret.ineligible_reasons)!.join(", ")}.</p>
      )}
      <p className="text-xs text-fg-muted">{c.next}</p>
      {r.flags.length > 0 && (
        <ul aria-label="Check before approving" className="flex flex-col gap-1">
          {r.flags.map((f) => (
            <li key={f} className="flex items-start gap-1.5 text-xs text-warning">
              <AlertTriangle size={12} aria-hidden="true" className="mt-0.5 shrink-0" />
              {FLAG_LABEL[f] ?? f}
            </li>
          ))}
        </ul>
      )}
      {r.suggestion && !r.applied && (
        <div className="rounded-md bg-surface-sunken p-3">
          {r.suggestion.choice && <p className="font-medium text-fg">{r.suggestion.choice}</p>}
          <p className="whitespace-pre-wrap text-fg">{r.suggestion.text}</p>
          {stale && <p className="mt-1 text-xs text-warning">The answer changed after this suggestion was made. Using it would replace the newer answer with a new version.</p>}
          {canAct && (
            <div className="mt-2 flex flex-wrap gap-2">
              {stale && !confirmStale ? (
                <Button size="sm" variant="secondary" onClick={() => setConfirmStale(true)} disabled={hasLocalDraft}>
                  Use suggestion…
                </Button>
              ) : (
                <Button size="sm" onClick={() => apply.mutate(stale)} loading={apply.isPending} disabled={hasLocalDraft} title={hasLocalDraft ? "Save or discard your edits first" : undefined}>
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
      {error instanceof ApiError && <Alert tone="danger">{error.message}</Alert>}
      {statements.length > 0 && (
        <div>
          <h4 className="mb-1.5 text-xs font-medium text-fg-muted">{r.cited.length ? "Based on" : "Closest approved statements"}</h4>
          <ul className="flex flex-col gap-2">
            {statements.map((x) => (
              <StatementCard
                key={x.revision_id}
                c={x}
                action={
                  canAct && !r.cited.length && x.eligible ? (
                    <Button size="sm" variant="ghost" className="h-7" icon={<Plus size={12} aria-hidden="true" />} disabled={inserting} onClick={() => onInsert(x.revision_id)}>
                      Insert
                    </Button>
                  ) : undefined
                }
              />
            ))}
          </ul>
        </div>
      )}
      <details className="text-xs text-fg-muted">
        <summary className="w-fit cursor-pointer rounded-sm hover:text-fg">How this was produced</summary>
        <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5">
          <dt>Searched by</dt>
          <dd className="text-fg">{ret.method === "semantic" ? "Meaning (local model)" : "Shared words"}</dd>
          <dt>Usable statements read</dt>
          <dd className="text-fg tabular-nums">{r.considered_count}</dd>
          <dt>Matches not usable here</dt>
          <dd className="text-fg">
            {ret.ineligible ?? 0}
            {!!ret.ineligible_reasons?.length && ` (${ret.ineligible_reasons.join(", ")})`}
          </dd>
          {ret.discovery_complete === false && (
            <>
              <dt>Search</dt>
              <dd className="text-warning">Stopped at its safety limit; some knowledge may not have been considered.</dd>
            </>
          )}
          <dt>Tokens</dt>
          <dd className="text-fg tabular-nums">{r.input_tokens == null ? "not reported" : `${r.input_tokens} in, ${r.output_tokens ?? "?"} out`}</dd>
        </dl>
      </details>
    </section>
  );
}
