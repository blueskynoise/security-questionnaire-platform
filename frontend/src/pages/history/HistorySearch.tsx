import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, ChevronRight, Copy, FilePlus2, Lock, LockOpen, MoreHorizontal, Search, Send, X } from "lucide-react";
import { useDeferredValue, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button, buttonClass, IconButton } from "../../components/ui/Button";
import { Alert, EmptyState, ErrorState, LoadingBlock } from "../../components/ui/Feedback";
import { Field, Input, Select, Textarea } from "../../components/ui/Form";
import { Menu } from "../../components/ui/Menu";
import { Dialog } from "../../components/ui/Overlay";
import { useToast } from "../../components/ui/Toast";
import type { SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { formatMonth, formatNumber, plural } from "../../lib/format";
import { marked } from "../../lib/highlight";
import { HISTORY_KEY, historyApi, type PastGroup, type SearchHit } from "../../lib/history";
import { isTyping } from "../../lib/keys";
import { KNOWLEDGE_KEY, knowledgeApi, knowledgeCan } from "../../lib/knowledge";
import { decisionLabel, decisionLink } from "../../lib/search";
import { can } from "../../lib/session";
import { useTyped } from "../../lib/typed";
import { RestrictDialog } from "../review/Dialogs";

const PAGE = 20;
export const pastText = (h: Pick<SearchHit, "choice" | "answer">) => [h.choice && `${h.choice}.`, h.answer].filter(Boolean).join(" ");

/** "21 questionnaires, Mar 2023 to Sep 2026" */
function span(h: PastGroup): string {
  const from = h.since && formatMonth(h.since);
  const to = h.date && formatMonth(h.date);
  const when = from && to && from !== to ? `${from} to ${to}` : to;
  return [h.questionnaires > 1 ? plural(h.questionnaires, "questionnaire") : (h.customer ?? h.questionnaire_title), when].filter(Boolean).join(", ");
}

/** Who was told this, when, and in answer to what. */
function Said({ id, query }: { id: string; query: string }) {
  const r = useQuery({ queryKey: [...HISTORY_KEY, "said", id], queryFn: () => historyApi.said(id) });
  if (r.error) return <p className="text-xs text-danger">{r.error.message}</p>;
  if (!r.data) return <LoadingBlock label="Loading where it was said" rows={2} />;
  return (
    <ul className="flex flex-col divide-y divide-border rounded-md border border-border">
      {r.data.items.map((x) => (
        <li key={x.answer_version_id} className="flex items-baseline gap-4 px-3 py-2 text-sm">
          <span className="min-w-0 flex-1 text-fg">{marked(x.question, query)}</span>
          <Link to={`/past-answers?from=${x.questionnaire}`} className="max-w-56 shrink-0 truncate text-xs text-fg-muted underline-offset-2 hover:text-fg hover:underline">
            {[x.customer ?? x.questionnaire_title, x.date && formatMonth(x.date)].filter(Boolean).join(", ")}
          </Link>
        </li>
      ))}
      {r.data.total > r.data.items.length && <li className="px-3 py-2 text-xs text-fg-muted">And {formatNumber(r.data.total - r.data.items.length)} more.</li>}
    </ul>
  );
}

function Group({ h, query, session, open, onOpen, onAct }: { h: PastGroup; query: string; session: SessionInfo; open: boolean; onOpen: () => void; onAct: (what: "draft" | "suggest" | "restrict") => void }) {
  const text = pastText(h);
  const review = can.reviewCandidates(session);
  const d = decisionLabel(h.decision);
  const ref = useRef<HTMLLIElement>(null);
  const first = useRef(open);
  useEffect(() => {
    if (first.current) ref.current?.scrollIntoView({ block: "nearest" });
  }, []);
  return (
    <li ref={ref} className="py-4">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm text-fg-muted">{marked(h.question, query)}</p>
          {/* Imported text is untrusted data: shown as plain text, never acted on. */}
          <p className="mt-1 leading-relaxed whitespace-pre-wrap text-fg">{marked(text, query)}</p>
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
            <button type="button" aria-expanded={open} onClick={onOpen} className="inline-flex items-center gap-1 rounded-sm hover:text-fg">
              <ChevronRight size={13} aria-hidden="true" className={cn("transition-transform", open && "rotate-90")} /> {span(h)}
            </button>
            {h.restricted && <Badge tone="warning">Restricted</Badge>}
            {d && h.decision && (
              <Link to={decisionLink(h.decision)} className="group inline-flex items-center gap-1">
                <Badge tone={d.tone}>{d.label}</Badge>
                <ArrowRight size={12} aria-hidden="true" className="opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100" />
              </Link>
            )}
          </div>
        </div>
        <Menu
          trigger={<IconButton label={`Actions for ${h.hist_id}`} icon={<MoreHorizontal size={16} aria-hidden="true" />} />}
          items={[
            { label: "Copy the answer", icon: <Copy size={14} />, onSelect: () => void navigator.clipboard?.writeText(text) },
            knowledgeCan.edit(session.person?.roles ?? []) && !!h.answer && { label: "Create draft statement…", icon: <FilePlus2 size={14} />, onSelect: () => onAct("draft") },
            review && !h.restricted && !!h.answer && !h.decision && { label: "Suggest for review…", icon: <Send size={14} />, onSelect: () => onAct("suggest") },
            (h.restricted ? can.clearRestricted(session) : can.markRestricted(session)) && { label: h.restricted ? "Not restricted after all…" : "Mark as restricted…", icon: h.restricted ? <LockOpen size={14} /> : <Lock size={14} />, separated: true, onSelect: () => onAct("restrict") },
            { label: h.hist_id, disabled: true, separated: true },
          ]}
        />
      </div>
      {open && (
        <div className="mt-3 mr-12 ml-4">
          <Said id={h.answer_version_id} query={query} />
        </div>
      )}
    </li>
  );
}

export interface PastSearchState {
  query: string;
  rare: boolean;
  /** One imported questionnaire, read in its own order. */
  from: string | null;
  /** The wording to show opened, from a link. */
  said: string | null;
}

/** Equal wordings are one result: what was said, how often, and whether anything was decided about it. */
export function HistorySearch({ session, state, onChange }: { session: SessionInfo; state: PastSearchState; onChange: (key: "q" | "show" | "from" | "said", value: string | null) => void }) {
  const { query, rare, from, said } = state;
  const qc = useQueryClient();
  const box = useRef<HTMLInputElement>(null);
  const [text, setText] = useTyped(query, (v) => onChange("q", v.trim() || null));
  const [act, setAct] = useState<{ h: PastGroup; what: "draft" | "suggest" | "restrict" } | null>(null);
  const q = useDeferredValue(query.trim());
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "/" || isTyping(e.target) || e.metaKey || e.ctrlKey) return;
      e.preventDefault();
      box.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const r = useInfiniteQuery({
    queryKey: [...HISTORY_KEY, "search", q, rare, from],
    queryFn: ({ pageParam }) => historyApi.grouped({ q, rare, questionnaire: from, limit: PAGE, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (_, pages) => (pages.length * PAGE < pages[0]!.total ? pages.length * PAGE : undefined),
    placeholderData: keepPreviousData,
  });
  const head = r.data?.pages[0];
  const total = head?.total ?? 0;
  const items = r.data?.pages.flatMap((p) => p.items) ?? [];
  const narrowed = !!q || rare || !!from;
  const found = !head
    ? ""
    : head.closest
      ? "Nothing has all of these words. The closest past answers:"
      : q
        ? `${plural(head.answers, "past answer")} in ${plural(total, "wording")}`
        : `${plural(head.answers, "past answer")}${from ? "" : ", newest first"}`;
  return (
    <div className="flex flex-col gap-4">
      <div role="search" className="flex flex-wrap items-center gap-3">
        <div className="relative min-w-64 flex-1">
          <Search size={16} aria-hidden="true" className="absolute top-1/2 left-3 -translate-y-1/2 text-fg-muted" />
          <Input ref={box} type="search" autoFocus aria-label="Search past questions and answers" placeholder="Search past questions and answers, such as backup retention" value={text} onChange={(e) => setText(e.target.value)} className="h-11 pl-10 text-base" />
        </div>
        <div className="w-44">
          <Select aria-label="Which answers" value={rare ? "rare" : ""} onChange={(e) => onChange("show", e.target.value || null)}>
            <option value="">All past answers</option>
            <option value="rare">Too rare to suggest</option>
          </Select>
        </div>
      </div>
      {from && (
        <p className="flex items-center gap-2 text-sm text-fg">
          <span className="truncate">
            From <span className="font-medium">{items[0]?.questionnaire_title ?? from}</span>
            {items[0]?.customer && `, ${items[0].customer}`}
          </span>
          <button type="button" onClick={() => onChange("from", null)} className="inline-flex shrink-0 items-center gap-1 rounded-sm text-xs text-fg-muted hover:text-fg">
            <X size={13} aria-hidden="true" /> Search all questionnaires
          </button>
        </p>
      )}
      {r.error && <ErrorState title="Search failed" error={r.error} onRetry={() => r.refetch()} />}
      {r.isLoading && <LoadingBlock label="Searching" rows={5} />}
      {head && total === 0 && (
        <EmptyState
          title={narrowed ? "Nothing matches" : "No past answers yet"}
          description={narrowed ? "Try fewer or other words." : "Import questionnaires you have already answered. They can be searched right away."}
          action={
            narrowed ? undefined : (
              <Link to="/imports" className={buttonClass("primary")}>
                Import past answers
              </Link>
            )
          }
        />
      )}
      {total > 0 && (
        <div>
          <p className="text-xs text-fg-muted" aria-live="polite">
            {found}
          </p>
          <ul className="divide-y divide-border">
            {items.map((h) => (
              <Group key={h.answer_version_id} h={h} query={q} session={session} open={said === h.answer_version_id} onOpen={() => onChange("said", said === h.answer_version_id ? null : h.answer_version_id)} onAct={(what) => setAct({ h, what })} />
            ))}
          </ul>
          {r.hasNextPage && (
            <div className="flex justify-center py-4">
              <Button onClick={() => void r.fetchNextPage()} loading={r.isFetchingNextPage}>
                Show more of {formatNumber(total)}
              </Button>
            </div>
          )}
        </div>
      )}
      {act?.what === "draft" && <DraftDialog h={act.h} onClose={() => setAct(null)} />}
      {act?.what === "suggest" && <SuggestDialog h={act.h} onClose={() => setAct(null)} />}
      {act?.what === "restrict" && (
        <RestrictDialog
          on={!act.h.restricted}
          run={(reason) => (act.h.restricted ? historyApi.clearAnswerRestriction(act.h.answer_version_id, reason) : historyApi.markAnswerRestricted(act.h.answer_version_id, reason))}
          onClose={() => setAct(null)}
          onDone={() => (setAct(null), void qc.invalidateQueries({ queryKey: HISTORY_KEY }))}
        />
      )}
    </div>
  );
}

/** A past answer becomes a library draft only when someone writes what is true now. */
export function DraftDialog({ h, onClose }: { h: Pick<SearchHit, "answer" | "answer_version_id">; onClose: () => void }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [statement, setStatement] = useState(h.answer ?? "");
  const create = useMutation({
    mutationFn: () => knowledgeApi.fromHistory([h.answer_version_id], { statement }),
    onSuccess: (d) => {
      void qc.invalidateQueries({ queryKey: [...KNOWLEDGE_KEY] });
      navigate(`/library?item=${d.id}`);
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Create a draft statement"
      description="Write it as it is true today. The past answer stays linked as its source."
      wide
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!statement.trim()} loading={create.isPending} onClick={() => create.mutate()}>
            Create draft
          </Button>
        </>
      }
    >
      <Field label="Statement">
        <Textarea value={statement} onChange={(e) => setStatement(e.target.value)} rows={4} maxLength={4000} autoFocus />
      </Field>
      {create.error && (
        <div className="mt-3">
          <Alert tone="danger">{create.error.message}</Alert>
        </div>
      )}
    </Dialog>
  );
}

const WHY: [string, string][] = [
  ["foundational", "Basic to many answers"],
  ["high_risk", "Costly to get wrong"],
  ["contractual", "Part of a contract"],
  ["commercial", "Helps win deals"],
  ["operator_selected", "Another reason"],
];

/** For something rare but important: it joins the review queue without having to recur. */
function SuggestDialog({ h, onClose }: { h: PastGroup; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [category, setCategory] = useState("operator_selected");
  const [reason, setReason] = useState("");
  const suggest = useMutation({
    mutationFn: () => historyApi.promote({ answer_version_id: h.answer_version_id, category, reason }),
    onSuccess: () => {
      toast("Added to Review.");
      void qc.invalidateQueries({ queryKey: HISTORY_KEY });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Suggest for review"
      description="For an answer that is rare but worth keeping in the library."
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!reason.trim()} loading={suggest.isPending} onClick={() => suggest.mutate()}>
            Add to Review
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <p className="rounded-md bg-surface-sunken p-3 text-sm text-fg">{h.answer}</p>
        <Field label="Why it matters">
          <Select value={category} onChange={(e) => setCategory(e.target.value)}>
            {WHY.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Note for the reviewer">
          <Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={1000} autoFocus />
        </Field>
        {suggest.error && <Alert tone="danger">{suggest.error.message}</Alert>}
      </div>
    </Dialog>
  );
}
