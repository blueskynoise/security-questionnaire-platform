import { useQuery } from "@tanstack/react-query";
import { ArrowRight, ChevronRight, ClipboardList, FileStack, Upload, Users } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { buttonClass } from "../components/ui/Button";
import { EmptyState, ErrorState, LoadingBlock } from "../components/ui/Feedback";
import { Card, PageHeader } from "../components/ui/Page";
import { api, type SessionInfo } from "../lib/api";
import { cn } from "../lib/cn";
import { dueIn, formatNumber, plural } from "../lib/format";
import { HISTORY_KEY, historyApi } from "../lib/history";
import type { Questionnaire } from "../lib/questionnaires";
import { can } from "../lib/session";
import { QUESTIONNAIRES_KEY } from "./questionnaires/List";
import { byUrgency, DueDate, Progress } from "./questionnaires/summary";

function Stat({ label, value, note, tone, to }: { label: string; value: number; note: ReactNode; tone?: "danger"; to: string }) {
  return (
    <li>
      <Link to={to} className="group flex h-full flex-col rounded-lg border border-border bg-surface p-5 shadow-card hover:border-border-strong">
        <span className="flex items-center justify-between text-sm text-fg-muted">
          {label}
          <ArrowRight size={14} aria-hidden="true" className="opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100" />
        </span>
        <span className="mt-2 text-[1.75rem] leading-9 font-semibold tracking-tight text-fg tabular-nums">{formatNumber(value)}</span>
        <span className={cn("mt-1 truncate text-xs", tone === "danger" ? "font-medium text-danger" : "text-fg-muted")}>{note}</span>
      </Link>
    </li>
  );
}

/** Fresh workspace: the starting paths, no example data or placeholder charts (04 §6). */
function GettingStarted({ session }: { session: SessionInfo }) {
  const paths = [
    ...(can.manageQuestionnaires(session)
      ? [{ icon: ClipboardList, title: "Start a questionnaire", text: "Upload a customer's CSV template, answer and approve, and export it back in the same layout.", to: "/questionnaires" }]
      : []),
    ...(can.importHistory(session)
      ? [{ icon: FileStack, title: "Import historical questionnaires", text: "Bring in past CSV questionnaires to find the answers you give again and again.", to: "/imports" }]
      : []),
    ...(can.managePeople(session) ? [{ icon: Users, title: "Invite your team", text: "Add the people who answer, approve and advise.", to: "/settings/people" }] : []),
  ];
  return (
    <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {paths.map((p) => (
        <li key={p.title}>
          <Link to={p.to} className="group flex h-full flex-col gap-1.5 rounded-lg border border-border bg-surface p-5 shadow-card hover:border-border-strong">
            <span aria-hidden="true" className="mb-2 flex h-10 w-10 items-center justify-center rounded-md bg-accent-subtle text-accent">
              <p.icon size={20} />
            </span>
            <span className="font-semibold text-fg">{p.title}</span>
            <span className="text-sm text-fg-muted">{p.text}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

/** What needs someone today: totals that link to the work, then open questionnaires by due date. */
export function OverviewPage({ session }: { session: SessionInfo }) {
  const list = useQuery({ queryKey: QUESTIONNAIRES_KEY, queryFn: () => api<Questionnaire[]>("/api/questionnaires") });
  const queue = useQuery({
    queryKey: [...HISTORY_KEY, "queue", "proposals", "open", "demand"],
    queryFn: () => historyApi.queue({ lane: "proposals", status: "open", sort: "demand" }),
    enabled: can.readHistory(session),
  });

  if (list.error) return <ErrorState title="Couldn't load the overview" error={list.error} onRetry={() => list.refetch()} />;
  const loading = !list.data || (can.readHistory(session) && queue.isLoading);
  const open = (list.data ?? []).filter((q) => q.status === "open").sort(byUrgency);
  const overdue = open.filter((q) => q.due_at && dueIn(q.due_at).tone === "danger").length;
  const left = open.reduce((n, q) => n + q.progress.total - q.progress.resolved, 0);
  const waiting = open.filter((q) => q.progress.by_status.drafted);
  const drafted = waiting.reduce((n, q) => n + (q.progress.by_status.drafted ?? 0), 0);
  const counts = queue.data?.open_counts;
  const candidates = counts ? counts.proposals + counts.attention : 0;
  const empty = !loading && !list.data?.length && !candidates;

  const summary = loading
    ? "Loading your work…"
    : empty
      ? "Nothing needs you yet. This workspace is empty until you add work."
      : open.length
        ? `${plural(open.length, "open questionnaire")}${overdue ? `, ${formatNumber(overdue)} overdue` : ", none overdue"}.`
        : "No open questionnaires. You're all caught up.";

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-8">
      <PageHeader
        title="Overview"
        description={summary}
        actions={
          !empty &&
          can.manageQuestionnaires(session) && (
            <Link to="/questionnaires?import=1" className={buttonClass("primary")}>
              <Upload size={15} aria-hidden="true" /> Import questionnaire
            </Link>
          )
        }
      />
      {loading ? (
        <LoadingBlock label="Loading the overview" rows={5} />
      ) : empty ? (
        <GettingStarted session={session} />
      ) : (
        <>
          <ul className={cn("grid gap-4 sm:grid-cols-2", counts ? "lg:grid-cols-4" : "lg:grid-cols-3")}>
            <Stat label="Open questionnaires" value={open.length} note={overdue ? `${formatNumber(overdue)} overdue` : "None overdue"} tone={overdue ? "danger" : undefined} to="/questionnaires" />
            <Stat label="Questions left" value={left} note={open[0] ? `Next due: ${open[0].title}` : "Nothing open"} to={open[0] ? `/questionnaires/${open[0].id}?filter=unresolved` : "/questionnaires"} />
            <Stat
              label="Awaiting approval"
              value={drafted}
              note={waiting[0] ? `In ${plural(waiting.length, "questionnaire")}` : "Nothing waiting"}
              to={waiting[0] ? `/questionnaires/${waiting[0].id}?filter=drafted` : "/questionnaires"}
            />
            {counts && <Stat label="Candidates to review" value={candidates} note={counts.attention ? `${formatNumber(counts.attention)} need attention` : "From past questionnaires"} to="/review" />}
          </ul>

          <section aria-labelledby="due-h">
            <div className="mb-3 flex items-baseline justify-between gap-4">
              <h2 id="due-h" className="text-base font-semibold text-fg">
                Due next
              </h2>
              <Link to="/questionnaires" className="text-sm font-medium text-accent hover:underline">
                All questionnaires
              </Link>
            </div>
            <Card className="overflow-hidden">
              {open.length === 0 ? (
                <EmptyState title="No open questionnaires" description="New ones appear here, the most urgent first." />
              ) : (
                <ul className="divide-y divide-border">
                  {open.slice(0, 6).map((q) => (
                    <li key={q.id}>
                      <Link to={`/questionnaires/${q.id}`} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-3.5 -outline-offset-2 hover:bg-surface-sunken">
                        <span className="min-w-52 flex-1">
                          <span className="block truncate font-medium text-fg">{q.title}</span>
                          <span className="block truncate text-xs text-fg-muted">{[q.customer_name, q.display_id].filter(Boolean).join(" · ")}</span>
                        </span>
                        <span className="w-44">
                          <Progress q={q} />
                        </span>
                        <span className="w-28 text-right text-sm">
                          <DueDate q={q} />
                        </span>
                        <ChevronRight size={16} aria-hidden="true" className="text-fg-muted max-sm:hidden" />
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </section>
        </>
      )}
    </div>
  );
}
