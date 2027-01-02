import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Copy, CornerUpLeft, Lock, MoreHorizontal, Scissors } from "lucide-react";
import { useLayoutEffect, useRef, useState, type RefObject } from "react";
import { Link } from "react-router-dom";
import { RestrictedNotice } from "../../components/GrantGate";
import { Badge, type Tone } from "../../components/ui/Badge";
import { Button, IconButton } from "../../components/ui/Button";
import { Alert } from "../../components/ui/Feedback";
import { Checkbox } from "../../components/ui/Form";
import { Menu } from "../../components/ui/Menu";
import { api, ApiError, type Scope, type SessionInfo } from "../../lib/api";
import { formatMonth, formatRelative, plural } from "../../lib/format";
import { historyApi, type TopicCategory } from "../../lib/history";
import { STATUS_LABELS as ITEM_STATUS } from "../../lib/knowledge";
import { CATEGORY_LABELS, clash, planOf, questionFor, RESTRICTING, undecided, type Choice, type Draft, type TopicDetail } from "../../lib/review";
import { can } from "../../lib/session";
import { AskDialog, RestrictDialog, SplitDialog } from "./Dialogs";
import { StatementCard, StatementForm } from "./Statement";
import { useDecision } from "./useDecision";

export const CATEGORY_TONE: Record<TopicCategory, Tone> = { conflict: "danger", expert: "info", outdated: "warning", scope: "info", choice: "info", ready: "success", kept_out: "neutral" };

/** What the page's keyboard can do to the decision on screen. */
export interface TopicKeys {
  pick: (n: number) => void;
  toggle: (what: "accurate" | "shareable") => void;
  edit: () => void;
  commit: () => void;
  ask: () => void;
}

const about: Record<string, string> = {
  possible_duplicate: "Says much the same",
  potential_conflict: "May disagree",
  related: "Related",
};

export function Topic({
  t,
  session,
  busy,
  error,
  position,
  keys,
  onSettle,
  onDefer,
  onAsk,
  onReopen,
  onChanged,
}: {
  t: TopicDetail;
  session: SessionInfo;
  busy: string | null;
  error: Error | null;
  position: React.ReactNode;
  keys: RefObject<TopicKeys | null>;
  onSettle: (d: Draft) => void;
  onDefer: () => void;
  onAsk: (person: string | null, note: string | null) => void;
  onReopen: () => void;
  /** Statements were split or restricted: read everything again, and go along if the statement moved. */
  onChanged: (now?: { id: string; status: string } | null) => void;
}) {
  const [draft, setDraft] = useDecision(t);
  const [editing, setEditing] = useState<Set<string>>(new Set());
  const [asking, setAsking] = useState(false);
  const [sent, setSent] = useState<Draft["choices"] | null>(null);
  const [splitting, setSplitting] = useState<string | null>(null);
  const [restricting, setRestricting] = useState<{ id: string; on: boolean } | null>(null);
  const scopes = useQuery({ queryKey: ["scopes"], queryFn: () => api<Scope[]>("/api/scopes"), enabled: can.readScopes(session), staleTime: 60_000 });
  const fields = useRef<Record<string, HTMLTextAreaElement | null>>({});
  const open = undecided(t);
  const settled = t.status === "settled";
  const mayDecide = t.can.decide && !settled;
  const plan = planOf(t, draft);
  // The server compares the texts as well, and refuses what disagrees whatever the decision is called.
  const refused = error instanceof ApiError && error.code === "statements_disagree";
  const clashing = refused && sent === draft.choices ? ((error.details as { statements?: string[] }).statements ?? []) : clash(t, draft);
  const against = clashing.length > 0;
  const rivalTexts = clashing.map((id) => draft.choices[id]?.body.statement.trim()).filter(Boolean);
  const texts = t.statements.filter((s) => !s.hidden && s.text).map((s) => ({ id: s.id, text: s.text! }));
  const most = Math.max(1, ...t.statements.map((s) => s.questionnaires));
  const set = (id: string, c: Choice) => setDraft((d) => ({ bothHold: false, choices: { ...d.choices, [id]: c } }));
  const used = open.filter((s) => draft.choices[s.id]?.use);
  const edit = (id: string) => {
    setEditing((e) => new Set(e).add(id));
    requestAnimationFrame(() => fields.current[id]?.focus());
  };
  const commit = () => {
    if (!mayDecide || plan.blocked || (!t.can.add && plan.used)) return;
    setSent(draft.choices);
    onSettle(draft);
  };

  useLayoutEffect(() => {
    keys.current = {
      pick: (n) => {
        const s = t.statements[n - 1];
        const c = s && draft.choices[s.id];
        if (s && c && mayDecide && t.can.add) set(s.id, { ...c, use: !c.use });
      },
      toggle: (what) => {
        if (!mayDecide || !t.can.approve || !used.length) return;
        const on = !used.every((s) => draft.choices[s.id]![what]);
        setDraft((d) => ({ ...d, choices: { ...d.choices, ...Object.fromEntries(used.map((s) => [s.id, { ...d.choices[s.id]!, [what]: on }])) } }));
      },
      edit: () => {
        if (used[0]) edit(used[0].id);
      },
      // Without a pick there is nothing to confirm: using none of several is a deliberate click.
      commit: () => plan.used > 0 && commit(),
      ask: () => mayDecide && setAsking(true),
    };
    return () => {
      keys.current = null;
    };
  });

  const decidedBy = t.decided_by && t.decided_at ? `${t.decided_by}, ${formatRelative(t.decided_at)}` : null;
  const added = (t.outcome.items?.length ?? 0) + (t.outcome.hidden ?? 0);
  const second = (t.outcome.items ?? []).filter((i) => i.needs_second_person);

  return (
    <>
      <div className="min-h-0 flex-1 overflow-auto p-5 @2xl:px-8 @2xl:py-6" tabIndex={-1} data-review-body>
        <article aria-label={t.question ?? t.display_id} className="mx-auto flex max-w-2xl flex-col gap-5">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={settled ? "success" : CATEGORY_TONE[t.category]}>{settled ? "Decided" : CATEGORY_LABELS[t.category]}</Badge>
            <span className="text-xs text-fg-muted">
              From {plural(t.questionnaires, "questionnaire")}
              {t.newest && `, last in ${formatMonth(t.newest)}`}
            </span>
            <span className="ml-auto">{position}</span>
          </div>
          <div>
            <h2 className="text-xl leading-snug font-semibold text-pretty text-fg">{t.question ?? "Restricted"}</h2>
            {t.decide && !settled && t.decide !== t.question && <p className="mt-1.5 text-sm text-pretty text-fg-muted">{t.decide}</p>}
          </div>

          {t.status === "waiting" && (
            <Alert tone="info" title={t.asked ? `Waiting for ${t.asked}` : "Waiting for an answer"}>
              {t.note && <p className="whitespace-pre-wrap text-fg-muted">{t.note}</p>}
              {decidedBy && <p className="mt-1 text-xs text-fg-muted">Asked by {decidedBy}. Decide below once you have the answer.</p>}
            </Alert>
          )}
          {settled && (
            <Alert tone="success" title={added ? `${plural(added, "statement")} added to the library` : "Nothing was added to the library"}>
              {decidedBy && <p className="text-fg-muted">{decidedBy}</p>}
              {second.length > 0 && <p className="mt-1">Someone else has to confirm that {second.length === 1 ? second[0]!.display_id : "these"} may be shared.</p>}
            </Alert>
          )}
          {t.closed && !settled && <RestrictedNotice session={session}>Some of the past answers behind it are restricted.</RestrictedNotice>}

          <section aria-label="What past answers say">
            {t.statements.length > 1 && !settled && open.length > 0 && (
              <p className="mb-2 text-sm text-fg-muted">
                {t.relation === "scope" ? "All of these can be true, each for something different." : t.relation === "similar" ? "These overlap. Keep the ones worth maintaining." : t.relation === "question" ? "All of these answered this question, and they may not all be true. Pick the ones that are." : "Past answers disagree. Pick what is true today."}
              </p>
            )}
            <ol className="flex flex-col gap-3">
              {t.statements.map((s, i) => {
                const c = draft.choices[s.id];
                return (
                  <StatementCard
                    key={s.id}
                    s={s}
                    index={i}
                    rivals={texts.filter((x) => x.id !== s.id).map((x) => x.text)}
                    most={most}
                    passedOver={plan.used > 0}
                    choice={mayDecide && t.can.add ? c : undefined}
                    onChange={(n) => set(s.id, n)}
                    menu={[
                      !!s.text && { label: "Copy the wording", icon: <Copy size={14} />, onSelect: () => void navigator.clipboard?.writeText(s.text!) },
                      mayDecide && s.sources > 1 && s.status === "open" && { label: "Split off some of its past answers…", icon: <Scissors size={14} />, onSelect: () => setSplitting(s.id) },
                      can.markRestricted(session) && !s.flags.some((f) => RESTRICTING.has(f)) && { label: "Mark as restricted…", icon: <Lock size={14} />, separated: true, onSelect: () => setRestricting({ id: s.id, on: true }) },
                      can.clearRestricted(session) && s.flags.some((f) => RESTRICTING.has(f)) && { label: "Not restricted after all…", icon: <Lock size={14} />, separated: true, onSelect: () => setRestricting({ id: s.id, on: false }) },
                      { label: s.display_id, disabled: true, separated: true },
                    ]}
                    form={
                      mayDecide && c ? (
                        <StatementForm
                          s={s}
                          c={c}
                          onChange={(n) => set(s.id, n)}
                          scopes={scopes.data ?? []}
                          canApprove={t.can.approve}
                          canCreateScopes={t.can.manage_scopes}
                          editing={editing.has(s.id) || c.body.statement.trim() !== s.suggested?.trim()}
                          onEdit={() => edit(s.id)}
                          textRef={(el) => {
                            fields.current[s.id] = el;
                          }}
                        />
                      ) : null
                    }
                  />
                );
              })}
            </ol>
          </section>

          {t.library.length > 0 && (
            <section aria-labelledby="lib-h">
              <h3 id="lib-h" className="text-sm font-semibold text-fg">
                Already in the library
              </h3>
              <ul className="mt-1.5 divide-y divide-border border-y border-border">
                {t.library.map((x) => (
                  <li key={x.id} className="flex items-start gap-3 py-2 text-sm">
                    <span className="min-w-0 flex-1 text-fg">{x.statement}</span>
                    <span className="flex shrink-0 items-center gap-2">
                      <Badge tone={x.label === "potential_conflict" ? "warning" : "neutral"}>{about[x.label] ?? "Related"}</Badge>
                      <Link to={`/library?item=${x.id}`} className="rounded-sm text-xs text-fg-muted underline underline-offset-2 hover:text-fg">
                        {x.display_id}
                      </Link>
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {t.earlier.length > 0 && (
            <section aria-labelledby="earlier-h">
              <h3 id="earlier-h" className="text-sm font-semibold text-fg">
                Decided before on this subject
              </h3>
              <ul className="mt-1.5 divide-y divide-border border-y border-border">
                {t.earlier.map((e) => (
                  <li key={e.id} className="flex items-start gap-3 py-2 text-sm">
                    <span className="min-w-0 flex-1 text-fg">{e.text}</span>
                    <span className="flex shrink-0 items-center gap-2">
                      <Badge tone={e.item ? "success" : "neutral"}>{e.item ? `In the library, ${ITEM_STATUS[e.item.status].toLowerCase()}` : e.status === "rejected" ? "Wrong" : (e.reason ?? "Not used")}</Badge>
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </article>
      </div>

      {(mayDecide || settled) && (
        <footer className="flex flex-col gap-2 border-t border-border bg-surface px-5 py-3 @2xl:px-8">
          {error && !refused && <Alert tone="danger">{error.message}</Alert>}
          {against && !settled && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md bg-warning-bg px-3 py-2 text-sm text-fg">
              <span>
                {rivalTexts.length === 2 ? <>“{rivalTexts[0]}” and “{rivalTexts[1]}” would both</> : `${rivalTexts.length || "These"} statements would`} apply to the same thing. Limit them to different products, keep one, or
              </span>
              <Checkbox label={rivalTexts.length > 2 ? "confirm that all are true" : "confirm that both are true"} checked={draft.bothHold} onChange={(e) => setDraft((d) => ({ ...d, bothHold: e.target.checked }))} />
            </div>
          )}
          {settled ? (
            <div className="flex items-center gap-3">
              <p className="min-w-0 flex-1 text-xs text-fg-muted">{added ? "Undoing takes what was added out of the library again." : "Undoing makes this an open decision again."}</p>
              {t.can.decide && (
                <Button icon={<CornerUpLeft size={14} aria-hidden="true" />} loading={busy === "reopen"} disabled={!!busy} onClick={onReopen}>
                  Undo this decision
                </Button>
              )}
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <p className="min-w-40 flex-1 text-xs text-pretty text-fg-muted" aria-live="polite">
                {!t.can.add ? "Your role can set this aside, but not add statements to the library." : plan.summary}
              </p>
              <div className="flex shrink-0 items-center gap-2">
                <Menu
                  trigger={<IconButton label="More for this decision" icon={<MoreHorizontal size={16} aria-hidden="true" />} />}
                  items={[
                    { label: "Copy as a question", icon: <Copy size={14} />, onSelect: () => void navigator.clipboard?.writeText(questionFor(t)) },
                    t.status !== "open" && { label: "Back to To decide", icon: <CornerUpLeft size={14} />, onSelect: onReopen },
                  ]}
                />
                <Button variant="ghost" onClick={() => setAsking(true)} disabled={!!busy}>
                  Ask someone
                </Button>
                {t.status !== "deferred" && (
                  <Button loading={busy === "defer"} disabled={!!busy} onClick={onDefer}>
                    Decide later
                  </Button>
                )}
                <Button variant={plan.used ? "primary" : "secondary"} loading={busy === "settle"} disabled={!!busy || !!plan.blocked || (!t.can.add && plan.used > 0)} title={plan.blocked ?? (plan.used ? "Ctrl+Enter" : undefined)} onClick={commit} icon={plan.used ? <ArrowRight size={14} aria-hidden="true" /> : undefined}>
                  {plan.label}
                </Button>
              </div>
            </div>
          )}
        </footer>
      )}

      {asking && <AskDialog t={t} session={session} busy={busy === "ask"} onClose={() => setAsking(false)} onAsk={(p, n) => (setAsking(false), onAsk(p, n))} />}
      {splitting && <SplitDialog id={splitting} onClose={() => setSplitting(null)} onDone={() => (setSplitting(null), onChanged())} />}
      {restricting && (
        <RestrictDialog
          on={restricting.on}
          run={(reason) => (restricting.on ? historyApi.markCandidateRestricted(restricting.id, reason).then(() => null) : historyApi.clearCandidateRestriction(restricting.id, reason).then((r) => r.decision))}
          onClose={() => setRestricting(null)}
          onDone={(now) => (setRestricting(null), onChanged(now))}
        />
      )}
    </>
  );
}
