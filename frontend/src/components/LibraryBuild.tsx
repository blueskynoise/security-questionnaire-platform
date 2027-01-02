import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Sparkles } from "lucide-react";
import { useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import type { SessionInfo } from "../lib/api";
import { formatNumber, plural } from "../lib/format";
import { CATEGORY_ORDER, CATEGORY_PHRASES, HISTORY_KEY, historyApi, LIBRARY_KEY, type LibraryState, type Run } from "../lib/history";
import { can } from "../lib/session";
import { Button, buttonClass } from "./ui/Button";
import { Alert } from "./ui/Feedback";
import { Card, ProgressBar } from "./ui/Page";

/** What past answers hold and what is left to decide. Kept current while the library is being built. */
export function useLibrary(enabled = true) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: LIBRARY_KEY,
    queryFn: historyApi.library,
    enabled,
    refetchInterval: (s) => (s.state.data?.active ? 1200 : false),
  });
  const active = q.data?.active?.id;
  const was = useRef(active);
  useEffect(() => {
    // The moment it finishes, everything made from past answers is new.
    if (was.current && !active) void qc.invalidateQueries({ queryKey: HISTORY_KEY });
    was.current = active;
  }, [active, qc]);
  return q;
}

const STAGE = {
  sorting: "Finding answers that say the same thing",
  reading: "Comparing related answers",
  storing: "Putting your decisions together",
};

function stageOf(run: Run): { label: string; detail?: string } {
  if (run.status === "cancelling") return { label: "Stopping" };
  const p = run.progress;
  if (!p) return { label: "Starting" };
  if (p.stage === "reading" && p.total > 0) return { label: STAGE.reading, detail: `${formatNumber(p.done)} of ${formatNumber(p.total)} groups` };
  return { label: STAGE[p.stage] };
}

/** The price of reading, as a rough figure. Nobody has to plan for it, but nobody should be surprised. */
export function costOf(estimate: LibraryState["ai"]["estimate"]): string | null {
  if (!estimate?.requests) return null;
  const requests = `about ${plural(estimate.requests, "AI request")}`;
  if (estimate.usd === null) return requests;
  return `${requests}, roughly ${estimate.usd < 0.1 ? "under $0.10" : `$${estimate.usd.toFixed(2)}`}`;
}

/** "59 conflicting, 52 ready to confirm": what kind of work is left, the most demanding first. */
export function whatIsLeft(by: LibraryState["decisions"]["by_category"]): string {
  const parts = CATEGORY_ORDER.filter((c) => by[c]).map((c) => `${formatNumber(by[c]!)} ${CATEGORY_PHRASES[c]}`);
  return `${parts.join(", ")}.`;
}

function Progress({ run, canRun }: { run: Run; canRun: boolean }) {
  const qc = useQueryClient();
  const stop = useMutation({ mutationFn: () => historyApi.cancelRun(run.id), onSuccess: () => qc.invalidateQueries({ queryKey: LIBRARY_KEY }) });
  const { label, detail } = stageOf(run);
  const p = run.progress;
  return (
    <Card className="flex flex-col gap-3 px-6 py-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-base font-semibold text-fg" role="status">
          {label}…{detail && <span className="ml-2 text-sm font-normal text-fg-muted tabular-nums">{detail}</span>}
        </p>
        {canRun && run.status !== "cancelling" && (
          <Button size="sm" variant="ghost" onClick={() => stop.mutate()} loading={stop.isPending}>
            Stop
          </Button>
        )}
      </div>
      <ProgressBar value={p?.stage === "storing" ? 1 : p?.stage === "reading" ? p.done : 0} total={p?.stage === "reading" ? Math.max(1, p.total) : 1} />
      <p className="text-sm text-fg-muted">You can leave this page. Decisions you already made are kept.</p>
      {stop.error && <Alert tone="danger">{stop.error.message}</Alert>}
    </Card>
  );
}

function needsBuild(s: LibraryState): boolean {
  const ai = s.last?.stats.ai;
  return !s.last || s.behind || Boolean(ai?.stopped && ai.groups_without_result) || Boolean(s.failed);
}

/**
 * The step from past answers to an answer library: one button, its progress, and what came out of it.
 * With `onlyWhenNeeded`, nothing is shown while the library is up to date.
 */
export function LibraryBuild({ session, onlyWhenNeeded }: { session: SessionInfo; onlyWhenNeeded?: boolean }) {
  const qc = useQueryClient();
  const canRun = can.runNormalization(session);
  const { data: s } = useLibrary(can.readHistory(session));
  const build = useMutation({ mutationFn: (ai?: boolean) => historyApi.build(ai), onSuccess: () => qc.invalidateQueries({ queryKey: LIBRARY_KEY }) });
  if (!s || s.answers === 0) return null;
  if (s.active) return <Progress run={s.active} canRun={canRun} />;

  const ai = s.last?.stats.ai;
  const unread = ai?.stopped ? ai.groups_without_result : 0;
  const first = !s.last;
  const open = s.decisions.open;
  if (onlyWhenNeeded && !s.behind && !unread && !s.failed) return null;

  const cost = s.ai.ready ? costOf(s.ai.estimate) : null;
  const title = s.failed
    ? "The library couldn't be built"
    : first
      ? `Turn ${plural(s.answers, "past answer")} into an answer library`
      : unread
        ? `${plural(unread, "group")} of answers still to be compared`
        : s.older
          ? "Fewer decisions from the same past answers"
          : s.behind
            ? "There are new past answers"
          : `${plural(s.answers, "past answer")}, ${open ? plural(open, "decision") : "nothing"} left for you`;
  const detail = s.failed
    ? (s.failed.error?.message ?? "Nothing was changed.")
    : unread
      ? `${ai?.stopped_message} They were sorted by wording only. What was already compared is kept.`
      : first
        ? s.ai.ready
          ? "Answers that say the same thing are merged and contradictions are put side by side, so you decide once per subject. Nothing is approved for you."
          : "Recurring answers are grouped by subject for you to review. Nothing is approved for you."
        : s.older
          ? "So far every sentence is a decision of its own. Updating brings together what was said about the same question. Decisions you already made are kept."
          : s.behind
            ? "Update the library to compare them with what you have. Decisions you already made are kept."
          : open
            ? whatIsLeft(s.decisions.by_category)
            : "The library is up to date with everything you have imported.";
  // Nothing new was imported, but AI can read more than last time: it was turned on, or something was allowed.
  const withoutAI = !needsBuild(s) && s.ai.ready && s.last?.mode !== "ai_assisted";
  const unheard = s.ai.ready && !withoutAI ? (ai?.wordings_not_readable ?? 0) : 0;
  const needed = needsBuild(s);
  return (
    <Card className="flex flex-col gap-3 px-6 py-5">
      <div className="flex flex-wrap items-center justify-between gap-x-8 gap-y-4">
        <div className="min-w-60 flex-1">
          <p className="text-lg font-semibold text-fg">{title}</p>
          <p className="mt-0.5 max-w-2xl text-sm text-fg-muted">{detail}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {needed && !first && open > 0 && (
            <Link to="/review" className={buttonClass("ghost")}>
              Review {plural(open, "decision")}
            </Link>
          )}
          {needed && canRun && (
            <Button variant="primary" icon={s.ai.ready ? <Sparkles size={14} aria-hidden="true" /> : undefined} onClick={() => build.mutate(undefined)} loading={build.isPending}>
              {first ? "Build answer library" : unread && !s.behind ? "Continue" : s.failed ? "Try again" : "Update answer library"}
            </Button>
          )}
          {!needed && canRun && (
            <Button variant="ghost" onClick={() => build.mutate(undefined)} loading={build.isPending}>
              {withoutAI ? "Update with AI" : "Update again"}
            </Button>
          )}
          {!needed && open > 0 && (
            <Link to="/review" className={buttonClass("primary")}>
              Review {plural(open, "decision")} <ArrowRight size={14} aria-hidden="true" />
            </Link>
          )}
        </div>
      </div>
      {!needed && canRun && (withoutAI || unheard > 0) && (
        <p className="text-xs text-fg-muted">
          {withoutAI
            ? `So far answers were sorted by wording only. With AI, different wordings are merged and contradictions found.${cost ? ` Uses ${cost}.` : ""}`
            : `AI didn't read ${plural(unheard, "sentence")}, because ${unheard === 1 ? "it is" : "they are"} restricted, flagged as sensitive or stopped. Update again after allowing any of them.`}
        </p>
      )}
      {needed && canRun && (
        <p className="text-xs text-fg-muted">
          {s.ai.ready ? (
            <>
              {cost ? `Uses ${cost}. ` : ""}Restricted answers stay here, and customer names are replaced.{" "}
              <button type="button" className="underline underline-offset-2 hover:text-fg" onClick={() => build.mutate(false)}>
                Build without AI
              </button>
            </>
          ) : (
            <>
              With AI, different wordings are merged and contradictions found, which leaves far fewer decisions.{" "}
              <Link to="/settings/ai" className="underline underline-offset-2 hover:text-fg">
                Set up AI
              </Link>
            </>
          )}
        </p>
      )}
      {build.error && <Alert tone="danger">{build.error.message}</Alert>}
    </Card>
  );
}
