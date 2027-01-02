import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Check, CheckCheck, ChevronRight, CircleAlert, ClipboardList, FileCheck2, GitCompareArrows, Clock, FileStack, FileWarning, Flag, ListChecks, Plus, Search, Upload, Users, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { useLibrary, whatIsLeft } from "../components/LibraryBuild";
import { buttonClass } from "../components/ui/Button";
import { ErrorState, LoadingBlock } from "../components/ui/Feedback";
import { Card, PageHeader, ProgressBar } from "../components/ui/Page";
import { api, type SessionInfo } from "../lib/api";
import { cn } from "../lib/cn";
import { dueIn, formatNumber, plural } from "../lib/format";
import { HISTORY_KEY, historyApi, type Batch, type LibraryState } from "../lib/history";
import { KNOWLEDGE_KEY, knowledgeApi, knowledgeCan, type Summary } from "../lib/knowledge";
import type { Questionnaire } from "../lib/questionnaires";
import { lastPlaces, type Place } from "../lib/recent";
import { can } from "../lib/session";
import { QUESTIONNAIRES_KEY } from "./questionnaires/List";
import { byUrgency, DueDate, Progress } from "./questionnaires/summary";

export interface Need {
  key: string;
  icon: LucideIcon;
  /** What is waiting, with its number. */
  title: string;
  /** Why it matters, or what it is made of. */
  why: string;
  to: string;
  tone?: "danger" | "warning";
}

/** Where the library is built and updated, with what that would cost. */
const LIBRARY_BUILD = "/past-answers/analysis";

/** Everything that waits for this person, what holds other work up first. Nothing is listed that they
 *  can't act on, and each line leads to exactly that work. */
export function needsOf(session: SessionInfo, { open, batches, library, summary }: { open: Questionnaire[]; batches?: Batch[]; library?: LibraryState; summary?: Summary }): Need[] {
  const needs: (Need | false | undefined)[] = [];
  const done = open.filter((q) => q.progress.total > 0 && q.progress.resolved === q.progress.total);
  needs.push(
    done.length > 0 &&
      can.exportQuestionnaires(session) && {
        key: "export",
        icon: FileCheck2,
        title: done.length === 1 ? `${done[0]!.title} is ready to send` : `${plural(done.length, "questionnaire")} are ready to send`,
        why: "Every question is answered. Export it and mark it completed.",
        to: done.length === 1 ? `/questionnaires/${done[0]!.id}` : "/questionnaires",
      },
  );
  const stuck = (batches ?? []).filter((b) => b.attention > 0);
  const files = stuck.reduce((n, b) => n + b.attention, 0);
  needs.push(
    files > 0 &&
      can.importHistory(session) && {
        key: "import",
        icon: FileWarning,
        title: `${plural(files, "file")} couldn't be imported`,
        why: stuck.length === 1 ? `In ${stuck[0]!.label}. Say how to read ${files === 1 ? "it" : "them"}, or leave ${files === 1 ? "it" : "them"} out.` : `In ${plural(stuck.length, "import")}. Say how to read them, or leave them out.`,
        to: stuck.length === 1 ? `/imports/${stuck[0]!.id}` : "/imports",
        tone: "warning",
      },
  );
  if (library && library.answers > 0 && can.runNormalization(session)) {
    needs.push(
      library.failed
        ? { key: "library", icon: CircleAlert, title: "The answer library couldn't be built", why: "Your past answers are safe. See what went wrong and try again.", to: LIBRARY_BUILD, tone: "warning" }
        : !library.active &&
            (!library.last || library.behind) && {
              key: "library",
              icon: FileStack,
              title: !library.last
                ? `${plural(library.answers, "past answer")} can become your answer library`
                : library.older
                  ? "Your past answers can take fewer decisions"
                  : "New past answers are not in the library yet",
              why: !library.last
                ? "Answers that say the same thing are brought together, so you decide once per subject."
                : library.older
                  ? "Update the library to decide once per question instead of once per sentence."
                  : "Update it to compare them with what you have.",
              to: library.last ? LIBRARY_BUILD : "/review",
            },
    );
  }
  const drafted = open.filter((q) => q.progress.by_status.drafted);
  const answers = drafted.reduce((n, q) => n + (q.progress.by_status.drafted ?? 0), 0);
  needs.push(
    answers > 0 &&
      can.approveAnswers(session) && {
        key: "answers",
        icon: CheckCheck,
        title: `${plural(answers, "drafted answer")} to approve`,
        why: drafted.length === 1 ? `In ${drafted[0]!.title}.` : `In ${plural(drafted.length, "questionnaire")}, starting with ${drafted[0]!.title}.`,
        to: `/questionnaires/${drafted[0]!.id}?filter=drafted`,
      },
  );
  const flagged = summary?.flagged ?? 0;
  const against = summary?.contradicting ?? 0;
  const waiting = (summary?.by_status.draft ?? 0) + (summary?.pending_revisions ?? 0);
  const approve = knowledgeCan.approve(session.person?.roles ?? []);
  needs.push(
    flagged > 0 && approve && { key: "flagged", icon: Flag, title: `${plural(flagged, "statement")} flagged as possibly wrong`, why: "Not used in answers until someone has checked.", to: "/library?show=flagged", tone: "warning" },
    against > 0 && approve && { key: "contradicting", icon: GitCompareArrows, title: `${plural(against, "statement")} contradicted by another`, why: "Not used in answers until one side is changed or suspended.", to: "/library?show=contradicting", tone: "warning" },
    waiting > 0 && approve && { key: "statements", icon: Check, title: `${plural(waiting, "statement")} waiting for approval`, why: "Not used in answers until confirmed as accurate and OK to share.", to: "/library?show=waiting" },
  );
  const decisions = library?.decisions;
  if (decisions && decisions.open > 0 && can.reviewCandidates(session) && !library.active)
    needs.push({ key: "decisions", icon: ListChecks, title: `${plural(decisions.open, "decision")} from past answers`, why: whatIsLeft(decisions.by_category), to: "/review" });
  const overdue = summary?.approved_stale ?? 0;
  needs.push(overdue > 0 && approve && { key: "overdue", icon: Clock, title: `${plural(overdue, "statement")} due for another look`, why: "Not used in answers until someone confirms they are still true.", to: "/library?show=overdue" });
  return needs.filter((x): x is Need => !!x);
}

/** Where to go on: the questionnaire this person worked in last, or else the most urgent one. */
export function resumeAt(open: Questionnaire[], places: Place[]): { q: Questionnaire; to: string; again: boolean } | null {
  const left = (q: Questionnaire) => q.progress.total === 0 || q.progress.resolved < q.progress.total;
  for (const p of places) {
    const q = open.find((x) => x.id === p.id);
    if (q && left(q)) return { q, to: `/questionnaires/${q.id}${p.question ? `?q=${p.question}` : ""}`, again: true };
  }
  const next = open.find(left);
  return next ? { q: next, to: `/questionnaires/${next.id}?filter=unresolved`, again: false } : null;
}

const GROUPS = [
  ["Overdue", (q: Questionnaire) => !!q.due_at && dueIn(q.due_at).tone === "danger"],
  ["Coming up", (q: Questionnaire) => !!q.due_at && dueIn(q.due_at).tone !== "danger"],
  ["No due date", (q: Questionnaire) => !q.due_at],
] as const;
const SHOWN = 8;

function Resume({ at }: { at: NonNullable<ReturnType<typeof resumeAt>> }) {
  const { q, to, again } = at;
  const { total, resolved } = q.progress;
  return (
    <section aria-label={again ? "Continue where you left off" : "Start here"}>
      <Card className="flex flex-wrap items-center gap-x-8 gap-y-4 px-6 py-5">
        <div className="min-w-56 flex-1">
          <p className="text-xs text-fg-muted">{again ? "Where you left off" : "Next questionnaire"}</p>
          <p className="mt-0.5 truncate text-lg font-semibold text-fg">{q.title}</p>
          <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-fg-muted">
            {q.customer_name && <span>{q.customer_name}</span>}
            <DueDate q={q} />
          </p>
        </div>
        {total > 0 && (
          <div className="w-52">
            <ProgressBar value={resolved} total={total} />
            <p className="mt-1.5 text-xs text-fg-muted tabular-nums">
              {resolved ? `${formatNumber(total - resolved)} of ${plural(total, "question")} left` : plural(total, "question")}
            </p>
          </div>
        )}
        <Link to={to} className={buttonClass("primary")}>
          {again ? "Continue" : "Start"} <ArrowRight size={15} aria-hidden="true" />
        </Link>
      </Card>
    </section>
  );
}

function Needs({ needs }: { needs: Need[] }) {
  return (
    <section aria-labelledby="needs-h">
      <h2 id="needs-h" className="mb-3 text-base font-semibold text-fg">
        Needs you
      </h2>
      <Card className="overflow-hidden">
        <ul className="divide-y divide-border">
          {needs.map((n) => (
            <li key={n.key}>
              <Link to={n.to} className="group flex items-center gap-4 px-5 py-3.5 -outline-offset-2 hover:bg-surface-sunken">
                <n.icon size={17} aria-hidden="true" className={cn("shrink-0", n.tone === "warning" ? "text-warning" : n.tone === "danger" ? "text-danger" : "text-fg-muted")} />
                <span className="min-w-0 flex-1">
                  <span className="block font-medium text-fg">{n.title}</span>
                  <span className="block text-sm text-fg-muted">{n.why}</span>
                </span>
                <ChevronRight size={16} aria-hidden="true" className="shrink-0 text-fg-muted" />
              </Link>
            </li>
          ))}
        </ul>
      </Card>
    </section>
  );
}

function OpenQuestionnaires({ open, except }: { open: Questionnaire[]; except?: string }) {
  const rest = open.filter((q) => q.id !== except);
  if (!rest.length) return null;
  const shown = rest.slice(0, SHOWN);
  return (
    <section aria-labelledby="open-h">
      <div className="mb-3 flex items-baseline justify-between gap-4">
        <h2 id="open-h" className="text-base font-semibold text-fg">
          {except ? "Other open questionnaires" : "Open questionnaires"}
        </h2>
        <Link to="/questionnaires" className="text-sm font-medium text-accent hover:underline">
          {rest.length > shown.length ? `All ${formatNumber(open.length)}` : "All questionnaires"}
        </Link>
      </div>
      <Card className="overflow-hidden">
        {GROUPS.map(([label, is]) => {
          const rows = shown.filter(is);
          if (!rows.length) return null;
          return (
            <div key={label} className="border-t border-border first:border-t-0">
              <h3 className="bg-surface-sunken px-5 py-1.5 text-xs font-medium text-fg-muted">{label}</h3>
              <ul className="divide-y divide-border">
                {rows.map((q) => (
                  <li key={q.id}>
                    <Link to={`/questionnaires/${q.id}`} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-3 -outline-offset-2 hover:bg-surface-sunken">
                      <span className="min-w-52 flex-1">
                        <span className="block truncate font-medium text-fg">{q.title}</span>
                        {q.customer_name && <span className="block truncate text-xs text-fg-muted">{q.customer_name}</span>}
                      </span>
                      <span className="w-44">
                        <Progress q={q} />
                      </span>
                      <span className="w-28 text-right text-sm max-sm:w-auto">{q.due_at && <DueDate q={q} />}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          );
        })}
      </Card>
    </section>
  );
}

function Path({ icon: Icon, title, text, to, primary }: { icon: LucideIcon; title: string; text: ReactNode; to: string; primary?: boolean }) {
  return (
    <li>
      <Link to={to} className={cn("group flex h-full flex-col gap-1.5 rounded-lg border bg-surface p-5 shadow-card", primary ? "border-accent" : "border-border hover:border-border-strong")}>
        <span aria-hidden="true" className="mb-2 flex h-10 w-10 items-center justify-center rounded-md bg-accent-subtle text-accent">
          <Icon size={20} />
        </span>
        <span className="font-semibold text-fg">{title}</span>
        <span className="text-sm text-fg-muted">{text}</span>
      </Link>
    </li>
  );
}

/** The first day: where to begin, the step that makes the others easier first. */
function GettingStarted({ session }: { session: SessionInfo }) {
  return (
    <section aria-label="Ways to start">
      <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {can.reachImports(session) && <Path icon={FileStack} primary title="Import past answers" text="Upload the questionnaires you have already answered. They become a library you answer the next one from." to="/imports" />}
        {can.manageQuestionnaires(session) && <Path icon={ClipboardList} title="New questionnaire" text="Upload a customer's file or paste its questions. Answer, approve, and export it in the same layout." to="/questionnaires?import=1" />}
        {can.managePeople(session) && <Path icon={Users} title="Invite your team" text="Add the people who answer, approve or know the details. You can also do everything yourself." to="/settings/people" />}
      </ul>
    </section>
  );
}

function summaryLine(open: Questionnaire[], needs: Need[]): string {
  const late = open.filter(GROUPS[0][1]).length;
  const work = open.length ? `${plural(open.length, "open questionnaire")}${late ? `, ${formatNumber(late)} overdue` : ""}.` : "No open questionnaires.";
  if (needs.length) return work;
  return open.length ? `${work} Nothing else needs you.` : "Nothing needs you right now.";
}

/** What needs this person, where they left off, and what they can do next. */
export function OverviewPage({ session }: { session: SessionInfo }) {
  const history = can.readHistory(session);
  const list = useQuery({ queryKey: QUESTIONNAIRES_KEY, queryFn: () => api<Questionnaire[]>("/api/questionnaires") });
  const library = useLibrary(history);
  const batches = useQuery({ queryKey: [...HISTORY_KEY, "batches"], queryFn: historyApi.batches, enabled: history });
  const summary = useQuery({ queryKey: [...KNOWLEDGE_KEY, "summary"], queryFn: knowledgeApi.summary, enabled: knowledgeCan.read(session.person?.roles ?? []) });

  if (list.error) return <ErrorState title="Couldn't load the overview" error={list.error} onRetry={() => list.refetch()} />;
  const loading = !list.data || summary.isLoading || (history && (library.isLoading || batches.isLoading));
  const open = (list.data ?? []).filter((q) => q.status === "open").sort(byUrgency);
  const needs = needsOf(session, { open, batches: batches.data, library: library.data, summary: summary.data });
  const statements = Object.values(summary.data?.by_status ?? {}).reduce((a, b) => a + b, 0);
  const first = !loading && !list.data!.length && !batches.data?.length && !statements;
  const resume = resumeAt(open, lastPlaces(session.person?.id ?? ""));
  // Never let a part that failed to load read as "nothing to do".
  const broken = [library, batches, summary].find((x) => x.error);

  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-8">
      <PageHeader
        title="Overview"
        description={loading ? "Loading your work…" : first ? "Nothing needs you yet. Start with what you have." : broken ? undefined : summaryLine(open, needs)}
        actions={
          !first &&
          !loading && (
            <>
              {can.reachImports(session) && (
                <Link to="/imports" className={buttonClass("secondary")}>
                  <Upload size={15} aria-hidden="true" /> Import past answers
                </Link>
              )}
              {can.manageQuestionnaires(session) && (
                <Link to="/questionnaires?import=1" className={buttonClass("primary")}>
                  <Plus size={15} aria-hidden="true" /> New questionnaire
                </Link>
              )}
            </>
          )
        }
      />
      {loading ? (
        <LoadingBlock label="Loading the overview" rows={5} />
      ) : (
        <>
          {broken && (
            <p role="alert" className="flex items-center gap-2 text-sm text-warning">
              <AlertTriangle size={15} aria-hidden="true" /> Some of your work couldn't be loaded, so this may be incomplete.
              <button type="button" className="rounded-sm underline underline-offset-2" onClick={() => void broken.refetch()}>
                Try again
              </button>
            </p>
          )}
          {resume && <Resume at={resume} />}
          {needs.length > 0 && <Needs needs={needs} />}
          <OpenQuestionnaires open={open} except={resume?.q.id} />
          {first && <GettingStarted session={session} />}
          {!first && can.importHistory(session) && batches.data?.length === 0 && (
            <p className="text-sm text-fg-muted">
              Answered questionnaires before?{" "}
              <Link to="/imports" className="text-accent underline-offset-2 hover:underline">
                Import past answers
              </Link>{" "}
              and answer the next one from them.
            </p>
          )}
          {!first && !history && can.reachImports(session) && (
            <p className="text-sm text-fg-muted">
              Imports, past answers and the decisions about them aren't shown here, because you don't have access to them.{" "}
              <Link to="/past-answers" className="text-accent underline-offset-2 hover:underline">
                Get access
              </Link>
            </p>
          )}
          {!first && !needs.length && !open.length && history && (
            <p className="flex items-center gap-2 text-sm text-fg-muted">
              <Search size={15} aria-hidden="true" /> Everything you have ever answered is searchable: press Ctrl K.
            </p>
          )}
        </>
      )}
    </div>
  );
}
