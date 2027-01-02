import { Check, MoreHorizontal, Search } from "lucide-react";
import { useEffect, useRef, type RefObject } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button, IconButton } from "../../components/ui/Button";
import { Spinner } from "../../components/ui/Feedback";
import { Input, Select } from "../../components/ui/Form";
import { Menu, type MenuItem } from "../../components/ui/Menu";
import { cn } from "../../lib/cn";
import { formatNumber, plural } from "../../lib/format";
import { CATEGORY_ORDER, type TopicCategory } from "../../lib/history";
import { CATEGORY_LABELS, VIEW_LABELS, type TopicPage, type TopicRow, type View } from "../../lib/review";
import { CATEGORY_TONE } from "./Topic";

const VIEWS: View[] = ["open", "waiting", "deferred", "settled", "kept_out"];
const SHORT: Record<View, string> = { ...VIEW_LABELS, waiting: "Waiting" };

/** Every decision in one view. Rows say what it is about and how much hangs on it. */
export function Queue({
  rows,
  total,
  counts,
  view,
  category,
  search,
  onView,
  onCategory,
  onSearch,
  currentId,
  onPick,
  selected,
  onToggle,
  onClear,
  bulk,
  bulkPrimary,
  more,
  onMore,
  loading,
  listRef,
  searchRef,
}: {
  rows: TopicRow[];
  total: number;
  counts: TopicPage["counts"] | undefined;
  view: View;
  category: TopicCategory | null;
  search: string;
  onView: (v: View) => void;
  onCategory: (c: TopicCategory | null) => void;
  onSearch: (q: string) => void;
  currentId: string | null;
  onPick: (id: string) => void;
  /** null when this person can't decide. */
  selected: Set<string> | null;
  onToggle: (id: string, range?: boolean) => void;
  onClear: () => void;
  bulk: (MenuItem | false)[];
  bulkPrimary: { label: string; run: () => void; busy: boolean } | null;
  more: boolean;
  onMore: () => void;
  loading: boolean;
  listRef: RefObject<HTMLDivElement | null>;
  searchRef: RefObject<HTMLInputElement | null>;
}) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    document.getElementById(`topic-${currentId}`)?.scrollIntoView({ block: "nearest" });
  }, [currentId]);
  useEffect(() => {
    if (!more || !end.current) return;
    const o = new IntersectionObserver((e) => e[0]?.isIntersecting && onMore(), { root: listRef.current, rootMargin: "400px" });
    o.observe(end.current);
    return () => o.disconnect();
  }, [more, rows.length, onMore, listRef]);

  const chosen = selected ? rows.filter((r) => selected.has(r.id)).length : 0;
  const views = VIEWS.filter((v) => v === "open" || v === view || counts?.views[v]);
  return (
    <section aria-label="Decisions" className="flex min-h-0 flex-1 flex-col border-border md:border-r">
      <div className="flex flex-col gap-2.5 border-b border-border p-3">
        <div role="group" aria-label="Show" className="-mx-1 flex flex-wrap gap-x-0.5 gap-y-1">
          {views.map((v) => (
            <button
              key={v}
              type="button"
              aria-pressed={v === view}
              onClick={() => onView(v)}
              className={cn("rounded-sm px-2 py-0.5 text-xs", v === view ? "bg-accent-subtle font-medium text-accent" : "text-fg-muted hover:bg-surface-sunken hover:text-fg")}
            >
              {SHORT[v]} {counts && <span className="tabular-nums">{formatNumber(counts.views[v])}</span>}
            </button>
          ))}
        </div>
        <div className="flex gap-2">
          <div className="relative min-w-0 flex-1">
            <Search size={14} aria-hidden="true" className="absolute top-1/2 left-2.5 -translate-y-1/2 text-fg-muted" />
            <Input ref={searchRef} type="search" aria-label="Search decisions" placeholder="Search" value={search} onChange={(e) => onSearch(e.target.value)} className="h-8 pl-8" />
          </div>
          {view === "open" && counts && Object.keys(counts.categories).length > 1 && (
            <div className="w-48 shrink-0">
              <Select aria-label="Kind of decision" className="h-8 text-xs" value={category ?? ""} onChange={(e) => onCategory((e.target.value || null) as TopicCategory | null)}>
                <option value="">All kinds</option>
                {CATEGORY_ORDER.filter((c) => counts.categories[c] || c === category).map((c) => (
                  <option key={c} value={c}>
                    {CATEGORY_LABELS[c]} ({formatNumber(counts.categories[c] ?? 0)})
                  </option>
                ))}
              </Select>
            </div>
          )}
        </div>
        {chosen > 0 && (
          <div className="flex h-7 items-center justify-between gap-2 text-xs">
            <button type="button" className="font-medium text-accent hover:underline" onClick={onClear}>
              Clear selection ({chosen})
            </button>
            <span className="flex items-center gap-1">
              {bulkPrimary && (
                <Button size="sm" className="h-7" loading={bulkPrimary.busy} onClick={bulkPrimary.run}>
                  {bulkPrimary.label}
                </Button>
              )}
              {bulk.some(Boolean) && <Menu trigger={<IconButton label={`More for the ${chosen} selected`} icon={<MoreHorizontal size={14} aria-hidden="true" />} className="h-7 w-7" />} items={bulk} />}
            </span>
          </div>
        )}
      </div>
      <div
        ref={listRef}
        tabIndex={0}
        role="listbox"
        aria-label={VIEW_LABELS[view]}
        aria-busy={loading || undefined}
        aria-activedescendant={currentId && rows.some((r) => r.id === currentId) ? `topic-${currentId}` : undefined}
        onKeyDown={(e) => {
          if (e.key === " " && currentId && selected) {
            e.preventDefault();
            onToggle(currentId);
          }
        }}
        className="min-h-0 flex-1 overflow-auto focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent"
      >
        {rows.map((r) => {
          const on = r.id === currentId;
          const ticked = !!selected?.has(r.id);
          const text = r.question ?? r.statements.find((s) => s.text)?.text ?? "Restricted";
          return (
            <div
              key={r.id}
              id={`topic-${r.id}`}
              role="option"
              aria-selected={on}
              aria-checked={selected ? ticked : undefined}
              onClick={(e) => (e.shiftKey && selected ? onToggle(r.id, true) : onPick(r.id))}
              className={cn("group flex cursor-pointer gap-2.5 border-b border-border px-3 py-2.5 [contain-intrinsic-size:auto_4.5rem] [content-visibility:auto]", on ? "bg-accent-subtle shadow-[inset_3px_0_0_var(--sqp-accent)]" : "hover:bg-surface-sunken")}
            >
              {selected && (
                // A visual tick only: selection is exposed as aria-checked on the option, toggled with x or Space.
                <span
                  aria-hidden="true"
                  onClick={(e) => {
                    e.stopPropagation();
                    onToggle(r.id, e.shiftKey);
                  }}
                  className={cn("mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-sm border", ticked ? "border-accent bg-accent text-accent-fg" : "border-border-strong", !ticked && !chosen && !on && "opacity-0 group-hover:opacity-100")}
                >
                  {ticked && <Check size={10} />}
                </span>
              )}
              <div className="min-w-0 flex-1">
                <p className="line-clamp-2 text-sm leading-snug text-fg">{text}</p>
                <div className="mt-1 flex items-center gap-2 overflow-hidden text-xs whitespace-nowrap text-fg-muted">
                  {view !== "settled" && <Badge tone={CATEGORY_TONE[r.category]}>{CATEGORY_LABELS[r.category]}</Badge>}
                  {view === "waiting" ? <span className="truncate">{r.asked ?? r.note?.split("\n")[0]}</span> : view === "settled" ? <span className="truncate">{outcome(r)}</span> : <span className="tabular-nums">{plural(r.questionnaires, "questionnaire")}</span>}
                </div>
              </div>
            </div>
          );
        })}
        <div ref={end} role="presentation">
          {loading && (
            <p className="flex items-center justify-center gap-2 p-4 text-xs text-fg-muted">
              <Spinner size={14} label="" /> Loading…
            </p>
          )}
          {!loading && rows.length === 0 && <p className="px-4 py-8 text-center text-sm text-fg-muted">{search || category ? "Nothing matches." : "Nothing here."}</p>}
          {!loading && !more && rows.length > 50 && <p className="p-4 text-center text-xs text-fg-muted">All {formatNumber(total)} shown</p>}
        </div>
      </div>
    </section>
  );
}

function outcome(r: TopicRow): string {
  const used = r.statements.filter((s) => s.status === "accepted" || s.status === "edited_accepted").length;
  const what = used ? `${plural(used, "statement")} added` : "Nothing added";
  return r.decided_by ? `${what} · ${r.decided_by}` : what;
}
