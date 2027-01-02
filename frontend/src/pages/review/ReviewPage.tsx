import { useInfiniteQuery, useMutation, useQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, ChevronDown, ChevronUp, History, Keyboard, MoreHorizontal } from "lucide-react";
import { useCallback, useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { GrantGate } from "../../components/GrantGate";
import { LibraryBuild } from "../../components/LibraryBuild";
import { Button, buttonClass, IconButton } from "../../components/ui/Button";
import { EmptyState, ErrorState, KeyboardHint, LoadingBlock } from "../../components/ui/Feedback";
import { Menu } from "../../components/ui/Menu";
import { Dialog } from "../../components/ui/Overlay";
import { ProgressBar } from "../../components/ui/Page";
import { useToast } from "../../components/ui/Toast";
import { useAddress } from "../../lib/address";
import { ApiError, peopleQuery, type SessionInfo } from "../../lib/api";
import { formatNumber, plural } from "../../lib/format";
import { HISTORY_KEY, LIBRARY_KEY, historyApi, type TopicCategory } from "../../lib/history";
import { covered, isTyping, useKeys } from "../../lib/keys";
import { KNOWLEDGE_KEY } from "../../lib/knowledge";
import { REVIEW_KEY, reviewApi, settleBody, VIEW_LABELS, type BulkResult, type Draft, type Seen, type TopicDetail, type TopicPage, type View } from "../../lib/review";
import { can } from "../../lib/session";
import { usePageTitle } from "../../lib/title";
import { Queue } from "./Queue";
import { Topic, type TopicKeys } from "./Topic";

const VIEWS: View[] = ["open", "waiting", "deferred", "settled", "kept_out"];
// Places that moved out of the review queue keep working.
const MOVED: Record<string, string> = { search: "/past-answers", history: "/past-answers", runs: "/past-answers/analysis" };

const DECIDING = ["review", "deciding"];

const SHORTCUTS: [string[], string][] = [
  [["j"], "Next decision"],
  [["k"], "Previous decision"],
  [["1", "–", "9"], "Pick a statement"],
  [["e"], "Edit the wording"],
  [["a"], "Accurate today"],
  [["s"], "OK to share"],
  [["Ctrl", "↵"], "Decide, and go to the next"],
  [["l"], "Decide later"],
  [["q"], "Ask someone"],
  [["u"], "Undo the last decision"],
  [["x"], "Select for a group action"],
  [["/"], "Search"],
];

export function ReviewPage({ session }: { session: SessionInfo }) {
  const [params] = useSearchParams();
  const moved = MOVED[params.get("tab") ?? ""];
  if (moved) return <Navigate to={moved} replace />;
  if (!can.readHistory(session)) return <GrantGate grant="curation_access" session={session} />;
  return <Review session={session} />;
}

function Review({ session }: { session: SessionInfo }) {
  const qc = useQueryClient();
  const toast = useToast();
  const navigate = useNavigate();
  const [params, go] = useAddress();
  const asked = params.get("view") as View | null;
  const view: View = asked && VIEWS.includes(asked) ? asked : "open";
  const category = params.get("kind") as TopicCategory | null;
  const search = params.get("q") ?? "";
  const q = useDeferredValue(search.trim());
  const picked = params.get("topic");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [help, setHelp] = useState(false);
  // What `u` takes back: the last decision, or the last group of them.
  const [last, setLast] = useState<Seen[] | null>(null);
  const anchor = useRef<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const keys = useRef<TopicKeys | null>(null);
  const reviewer = can.reviewCandidates(session);
  const canBuild = can.runNormalization(session);
  usePageTitle("Review");

  const listKey = [...REVIEW_KEY, "list", view, category, q] as const;
  const list = useInfiniteQuery({
    queryKey: listKey,
    queryFn: ({ pageParam }) => reviewApi.list({ view, category, q, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (_, pages) => {
      const held = pages.reduce((n, p) => n + p.items.length, 0);
      return held < pages[0]!.total && pages.at(-1)!.items.length ? held : undefined;
    },
    placeholderData: (old) => old,
  });
  const rows = useMemo(() => {
    const seen = new Set<string>();
    return (list.data?.pages ?? []).flatMap((p) => p.items).filter((r) => !seen.has(r.id) && seen.add(r.id));
  }, [list.data]);
  const counts = list.data?.pages[0]?.counts;
  const total = list.data?.pages[0]?.total ?? 0;
  const currentId = picked ?? rows[0]?.id ?? null;
  const at = rows.findIndex((r) => r.id === currentId);
  const detail = useQuery({
    queryKey: [...REVIEW_KEY, "one", currentId],
    queryFn: () => reviewApi.topic(currentId!),
    enabled: !!currentId,
    staleTime: 10_000,
    retry: (n, e) => !(e instanceof ApiError && e.status === 404) && n < 2,
  });
  // The next one is ready before it is asked for.
  const nextId = rows[at + 1]?.id;
  useEffect(() => {
    if (nextId) void qc.prefetchQuery({ queryKey: [...REVIEW_KEY, "one", nextId], queryFn: () => reviewApi.topic(nextId), staleTime: 10_000 });
  }, [nextId, qc]);
  const library = useQuery({ queryKey: LIBRARY_KEY, queryFn: historyApi.library });
  const mayAsk = reviewer && can.readPeople(session);
  useEffect(() => {
    if (mayAsk) void qc.prefetchQuery(peopleQuery);
  }, [mayAsk, qc]);

  // Where the keyboard is. The address follows a moment later, so quick presses count from here.
  const pos = useRef(currentId);
  useLayoutEffect(() => {
    pos.current = currentId;
  }, [currentId]);
  const pick = useCallback(
    (id: string | undefined | null) => {
      if (!id) return;
      pos.current = id;
      go({ topic: id });
    },
    [go],
  );
  const step = (d: number) => {
    const from = Math.max(0, rows.findIndex((r) => r.id === pos.current));
    pick(rows[Math.min(rows.length - 1, Math.max(0, from + d))]?.id);
  };

  /** The row leaves this view at once; what follows it moves up and becomes current. */
  const leave = (ids: string[], keepHere = false) => {
    const gone = new Set(ids);
    if (currentId && gone.has(currentId) && !keepHere) {
      const next = rows.slice(at + 1).find((r) => !gone.has(r.id)) ?? [...rows.slice(0, Math.max(0, at))].reverse().find((r) => !gone.has(r.id));
      go({ topic: next?.id ?? null });
    }
    // Every list of this view, whatever its filter: coming back to one must not show what was just decided.
    qc.setQueriesData<InfiniteData<TopicPage>>({ queryKey: [...REVIEW_KEY, "list", view] }, (old) => {
      if (!old) return old;
      const held = old.pages.reduce((n, p) => n + p.items.filter((r) => gone.has(r.id)).length, 0);
      return { ...old, pages: old.pages.map((p) => ({ ...p, total: p.total - held, items: p.items.filter((r) => !gone.has(r.id)) })) };
    });
    setSelected((s) => new Set([...s].filter((i) => !gone.has(i))));
    void qc.invalidateQueries({ queryKey: REVIEW_KEY });
    void qc.invalidateQueries({ queryKey: LIBRARY_KEY });
    void qc.invalidateQueries({ queryKey: KNOWLEDGE_KEY });
  };

  const undo = useMutation({
    mutationKey: DECIDING,
    mutationFn: (d: { id: string; revision: number }) => reviewApi.reopen(d.id, d.revision),
    onMutate: () => window.location.href,
    onSuccess: (t, _, from) => {
      setLast(null);
      qc.setQueryData([...REVIEW_KEY, "one", t.id], t);
      void qc.invalidateQueries({ queryKey: HISTORY_KEY });
      void qc.invalidateQueries({ queryKey: KNOWLEDGE_KEY });
      const view = t.category === "kept_out" ? "kept_out" : null;
      const show = () => navigate(`/review?${new URLSearchParams({ ...(view && { view }), topic: t.id })}`);
      // Undo in the message works from any page, and leads back to the decision. Someone who has gone on
      // while it was being undone stays where they are.
      const stayed = window.location.href === from;
      if (stayed && !go({ view, kind: null, topic: t.id })) show();
      toast("Undone. It is open again.", "info", stayed ? undefined : { label: "Show", onClick: show });
    },
    onError: (e) => toast(e.message, "danger"),
  });
  const act = useMutation({
    mutationKey: DECIDING,
    mutationFn: ({ t, run }: { t: TopicDetail; name: string; run: () => Promise<TopicDetail>; what: (t: TopicDetail) => string }) => run().then((r) => ({ was: t, now: r })),
    onSuccess: ({ now }, v) => {
      qc.setQueryData([...REVIEW_KEY, "one", now.id], now);
      const d = { id: now.id, revision: now.revision };
      setLast([d]);
      toast(v.what(now), "success", { label: "Undo", onClick: () => undo.mutate(d) });
      leave([now.id]);
      document.querySelector("[data-review-body]")?.scrollTo?.(0, 0);
      listRef.current?.focus({ preventScroll: true });
    },
    onError: (e, v) => {
      if (e instanceof ApiError && e.status === 409 && ["stale_topic", "already_settled"].includes(e.code)) void qc.invalidateQueries({ queryKey: [...REVIEW_KEY, "one", v.t.id] });
    },
  });
  const t = detail.data;
  const replaced = detail.error instanceof ApiError && detail.error.status === 404;
  /** For keys: known at once, also to a second press before the page is drawn again. */
  const deciding = () => qc.isMutating({ mutationKey: DECIDING }) > 0;
  const busy = act.isPending ? act.variables.name : undo.isPending ? "reopen" : null;
  const error = act.error && act.variables?.t.id === currentId ? act.error : null;
  const settle = (d: Draft) =>
    t && !deciding() && act.mutate({ t, name: "settle", run: () => reviewApi.settle(t.id, settleBody(t, d)), what: (n) => said(n) });
  const defer = () => t && reviewer && t.status !== "deferred" && act.mutate({ t, name: "defer", run: () => reviewApi.defer(t.id, t.revision), what: () => "Moved to Later." });
  const ask = (person: string | null, note: string | null) =>
    t && act.mutate({ t, name: "ask", run: () => reviewApi.ask(t.id, t.revision, person, note), what: (n) => (n.asked ? `Waiting for ${n.asked}.` : "Moved to Waiting.") });

  const bulk = useMutation({
    mutationKey: DECIDING,
    mutationFn: ({ topics, action }: { topics: Seen[]; action: "defer" | "history" | "reopen" }) => reviewApi.bulk(topics, action),
    onSuccess: (r, v) => {
      const n = plural(r.done.length, "decision");
      const because = (s: BulkResult["skipped"][number]) =>
        s.reason === "needs_decision" ? "the statements disagree, so decide one by one." : s.reason === "stale_topic" ? "changed by someone since you opened the list." : (s.message ?? "no longer there.");
      const why = r.skipped.length ? ` ${r.skipped.length} left as ${r.skipped.length === 1 ? "it was" : "they were"}: ${because(r.skipped[0]!)}` : "";
      setLast(v.action !== "reopen" && r.done.length ? r.done : null);
      const text = { defer: `${n} moved to Later.`, history: `${n}: nothing added, kept in past answers.`, reopen: `${n} open again.` }[v.action];
      toast(text + why, r.done.length ? "success" : "info", v.action !== "reopen" && r.done.length ? { label: "Undo", onClick: () => bulk.mutate({ topics: r.done, action: "reopen" }) } : undefined);
      leave(r.done.map((d) => d.id));
    },
    onError: (e) => toast(e.message, "danger"),
  });
  const chosen = rows.filter((r) => selected.has(r.id));

  const toggle = (id: string, range?: boolean) => {
    const from = rows.findIndex((r) => r.id === anchor.current);
    const to = rows.findIndex((r) => r.id === id);
    setSelected((s) => {
      const n = new Set(s);
      if (range && from >= 0 && to >= 0) for (const r of rows.slice(Math.min(from, to), Math.max(from, to) + 1)) n.add(r.id);
      else if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
    anchor.current = id;
  };

  useKeys((e) => {
    if (covered()) return;
    // Keys decide only what is on screen: after a quick move, not until the next one has loaded.
    const shown = t?.id === pos.current;
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      if (shown) keys.current?.commit();
      return;
    }
    if (e.key === "Escape" && isTyping(e.target)) {
      (e.target as HTMLElement).blur();
      listRef.current?.focus({ preventScroll: true });
      return;
    }
    if (isTyping(e.target) || e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key;
    const inList = e.target === listRef.current;
    const run = (f: () => void) => (e.preventDefault(), f());
    if (k === "j" || (k === "ArrowDown" && inList)) run(() => step(1));
    else if (k === "k" || (k === "ArrowUp" && inList)) run(() => step(-1));
    else if (k === "/") run(() => searchRef.current?.focus());
    else if (k === "?") run(() => setHelp(true));
    else if (!reviewer) return;
    else if (k === "x" && pos.current) run(() => toggle(pos.current!));
    else if (k === "u" && last && !deciding()) run(() => (last.length === 1 ? undo.mutate(last[0]!) : bulk.mutate({ topics: last, action: "reopen" })));
    else if (!shown) return;
    else if (/^[1-9]$/.test(k)) run(() => keys.current?.pick(Number(k)));
    else if (k === "a") run(() => keys.current?.toggle("accurate"));
    else if (k === "s") run(() => keys.current?.toggle("shareable"));
    else if (k === "e") run(() => keys.current?.edit());
    else if (k === "q") run(() => keys.current?.ask());
    else if (k === "l" && !deciding() && t && t.status !== "settled") run(defer);
  });

  if (list.error && !list.data) return <ErrorState title="Couldn't load the decisions" error={list.error} onRetry={() => list.refetch()} />;
  if (!list.data) return <LoadingBlock label="Loading decisions" rows={6} />;

  const v = counts!.views;
  const everything = v.open + v.waiting + v.deferred + v.settled;
  const nothingYet = everything + v.kept_out === 0;
  const finished = view === "open" && !category && !q && rows.length === 0;
  /** No list to show: nothing to decide yet, or nothing left. */
  const empty = nothingYet || (finished && !v.waiting && !v.deferred && !picked);
  const filtered = view !== "open" || !!category || !!q;

  return (
    <div className="flex flex-col md:-m-8 md:h-[calc(100%+4rem)]">
      <header className="flex items-center gap-4 border-border pb-4 md:border-b md:px-5 md:py-3">
        <div className="min-w-0 flex-1">
          <h1 className="text-base font-semibold text-fg">Review</h1>
          <div className="mt-1 flex items-center gap-3 text-xs text-fg-muted" aria-live="polite">
            {everything > 0 && <ProgressBar value={v.settled} total={everything} className="w-28 shrink-0" />}
            <span className="truncate">
              {nothingYet ? "Turn past answers into an answer library." : v.open ? `${plural(v.open, "decision")} left` : "Nothing left to decide"}
              {v.settled > 0 && `, ${formatNumber(v.settled)} made`}
            </span>
          </div>
        </div>
        <Menu
          trigger={<IconButton label="More actions" icon={<MoreHorizontal size={16} aria-hidden="true" />} />}
          items={[
            { label: "Keyboard shortcuts", icon: <Keyboard size={14} />, hint: "?", onSelect: () => setHelp(true) },
            { label: "Analysis history", icon: <History size={14} />, onSelect: () => navigate("/past-answers/analysis") },
          ]}
        />
      </header>

      {!empty && canBuild && library.data && !library.data.active && (library.data.behind || library.data.failed) && (
        <div role="note" className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border bg-surface-sunken py-2 text-sm text-fg-muted md:px-5">
          <p className="min-w-0 flex-1">
            {library.data.failed
              ? "The last update of the library didn't finish. What is here is as it was."
              : library.data.older
                ? "Every sentence is its own decision here. Updating groups them by question and keeps what you decided."
                : "New past answers are not in here yet."}
          </p>
          <Link to="/past-answers/analysis" className={buttonClass("secondary", "sm")}>
            Update answer library
          </Link>
        </div>
      )}

      {empty ? (
        <div className="mx-auto flex w-full max-w-2xl flex-col gap-6 md:px-8 md:py-10">
          {!nothingYet && (
            <div className="flex flex-col items-center gap-2 text-center">
              <CheckCircle2 size={24} aria-hidden="true" className="text-success" />
              <h2 className="text-base font-semibold text-fg">Every decision is made</h2>
              <p className="text-sm text-fg-muted">
                <Link to="/library" className="rounded-sm underline underline-offset-2 hover:text-fg">
                  Open the answer library
                </Link>{" "}
                or{" "}
                <button type="button" className="rounded-sm underline underline-offset-2 hover:text-fg" onClick={() => go({ view: "settled", topic: null })}>
                  look back at what was decided
                </button>
                .
              </p>
            </div>
          )}
          {library.data && (nothingYet || library.data.behind || library.data.active) && <LibraryBuild session={session} />}
        </div>
      ) : (
        <div className="min-h-0 flex-1 max-md:rounded-lg max-md:border max-md:border-border">
          <div className="grid h-full min-h-0 bg-surface md:grid-cols-[19rem_minmax(0,1fr)] md:grid-rows-[minmax(0,1fr)] xl:grid-cols-[22rem_minmax(0,1fr)]">
            <div className={`flex min-h-0 flex-col max-md:h-[70dvh] ${picked ? "max-md:hidden" : ""}`}>
              <Queue
                rows={rows}
                total={total}
                counts={counts}
                view={view}
                category={category}
                search={search}
                onView={(x) => (setSelected(new Set()), go({ view: x === "open" ? null : x, kind: null, topic: null }))}
                onCategory={(c) => (setSelected(new Set()), go({ kind: c, topic: null }))}
                onSearch={(x) => go({ q: x || null, topic: null })}
                currentId={currentId}
                onPick={pick}
                selected={reviewer && view !== "settled" ? selected : null}
                onToggle={toggle}
                onClear={() => setSelected(new Set())}
                bulkPrimary={
                  view === "deferred" || view === "waiting"
                    ? { label: "Back to To decide", run: () => bulk.mutate({ topics: chosen, action: "reopen" }), busy: bulk.isPending }
                    : { label: "Decide later", run: () => bulk.mutate({ topics: chosen, action: "defer" }), busy: bulk.isPending }
                }
                bulk={[{ label: "Use none of these", hint: "stay in past answers", onSelect: () => bulk.mutate({ topics: chosen, action: "history" }) }]}
                more={!!list.hasNextPage && !list.isFetchingNextPage}
                onMore={() => void list.fetchNextPage()}
                loading={list.isFetchingNextPage || list.isPlaceholderData}
                listRef={listRef}
                searchRef={searchRef}
              />
            </div>
            <section aria-label="Decision" className={`@container flex min-h-0 min-w-0 flex-col ${picked ? "" : "max-md:hidden"}`}>
              {!currentId ? (
                <div className="p-8">
                  <EmptyState
                    title={q || category ? "Nothing matches" : `Nothing under ${VIEW_LABELS[view]}`}
                    action={
                      filtered || v.open ? (
                        <button type="button" className="rounded-sm text-sm text-fg-muted underline underline-offset-2 hover:text-fg" onClick={() => go({ view: null, kind: null, q: null, topic: null })}>
                          Show everything left to decide
                        </button>
                      ) : undefined
                    }
                  />
                </div>
              ) : detail.error && (!t || replaced) ? (
                <div className="p-8">
                  {replaced ? (
                    <EmptyState title="This decision was replaced" description="The library was updated, or its statements moved to another decision." action={<Button onClick={() => go({ topic: null })}>Go to the next one</Button>} />
                  ) : (
                    <ErrorState title="Couldn't load this decision" error={detail.error} onRetry={() => detail.refetch()} />
                  )}
                </div>
              ) : !t || t.id !== currentId ? (
                <div className="p-8">
                  <LoadingBlock label="Loading the decision" rows={5} />
                </div>
              ) : (
                <Topic
                  key={`${t.id}:${t.revision}`}
                  t={t}
                  session={session}
                  busy={busy}
                  error={error}
                  keys={keys}
                  onSettle={settle}
                  onDefer={defer}
                  onAsk={ask}
                  onReopen={() => undo.mutate({ id: t.id, revision: t.revision })}
                  onChanged={(now) => {
                    if (now) go({ view: now.status === "open" ? null : now.status, kind: null, topic: now.id });
                    // What is left of it may rank lower now, and is still what the person is working on.
                    else if (t.statements.length > 1) go({ topic: t.id });
                    void qc.invalidateQueries({ queryKey: HISTORY_KEY });
                  }}
                  position={
                    <span className="flex items-center gap-1 text-xs text-fg-muted">
                      <button type="button" className="inline-flex items-center gap-1 rounded-sm px-1 hover:text-fg md:hidden" onClick={() => go({ topic: null })}>
                        <ArrowLeft size={14} aria-hidden="true" /> All
                      </button>
                      {at >= 0 && (
                        <span className="tabular-nums">
                          {formatNumber(at + 1)} of {formatNumber(total)}
                        </span>
                      )}
                      <IconButton label="Previous decision" icon={<ChevronUp size={16} aria-hidden="true" />} disabled={at <= 0} onClick={() => step(-1)} />
                      <IconButton label="Next decision" icon={<ChevronDown size={16} aria-hidden="true" />} disabled={at < 0 || at >= rows.length - 1} onClick={() => step(1)} />
                    </span>
                  }
                />
              )}
            </section>
          </div>
        </div>
      )}
      <Dialog open={help} onOpenChange={setHelp} title="Keyboard shortcuts">
        <dl className="flex flex-col gap-2 text-sm">
          {SHORTCUTS.map(([k, what]) => (
            <div key={what} className="flex items-center justify-between gap-4">
              <dt className="text-fg">{what}</dt>
              <dd>
                <KeyboardHint keys={k} />
              </dd>
            </div>
          ))}
        </dl>
      </Dialog>
    </div>
  );
}

function said(t: TopicDetail): string {
  const items = t.outcome.items ?? [];
  if (!items.length) return "Nothing added. It stays in past answers.";
  const ready = items.filter((i) => i.accurate && i.shareable).length;
  const names = items.map((i) => i.display_id).join(" and ");
  if (items.some((i) => i.needs_second_person)) return `${names} added. Someone else confirms that it may be shared.`;
  return ready === items.length ? `${names} added, ready for answers.` : `${names} saved as ${items.length === 1 ? "a draft" : "drafts"}.`;
}
