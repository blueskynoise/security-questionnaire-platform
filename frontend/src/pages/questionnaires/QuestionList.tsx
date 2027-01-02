import { useVirtualizer } from "@tanstack/react-virtual";
import { Check, CheckCheck, MoreHorizontal, Search } from "lucide-react";
import { useEffect, useMemo, useRef, type KeyboardEvent as RKE, type RefObject } from "react";
import { Badge, type Tone } from "../../components/ui/Badge";
import { Button, IconButton } from "../../components/ui/Button";
import { EmptyState } from "../../components/ui/Feedback";
import { Input, Select } from "../../components/ui/Form";
import { Menu, type MenuItem } from "../../components/ui/Menu";
import { cn } from "../../lib/cn";
import { formatNumber } from "../../lib/format";
import { CATEGORY } from "../../lib/generation";
import type { Question, QuestionStatus } from "../../lib/questionnaires";
import type { Gen } from "./GenerationPanel";
import type { Draft } from "./useDrafts";
import { approvable, FILTERS, isAiDraft, isResolved, type Filter, type SectionProgress, type View } from "./view";

export const STATUS: Record<QuestionStatus, { label: string; tone: Tone }> = {
  open: { label: "Open", tone: "neutral" },
  drafted: { label: "Drafted", tone: "info" },
  approved: { label: "Approved", tone: "success" },
  not_applicable: { label: "Not applicable", tone: "neutral" },
  restricted: { label: "Restricted", tone: "warning" },
};

const ROW_H = 78;
const SECTION_H = 30;
type Row = { kind: "section"; section: SectionProgress } | { kind: "question"; q: Question };

/** After a mouse click on a control above the list, the single-key shortcuts go on working. */
export const backToList = (e: { detail: number }, list: RefObject<HTMLDivElement | null>) => {
  if (e.detail > 0) list.current?.focus({ preventScroll: true });
};

export function QuestionList({
  all,
  visible,
  current,
  view,
  onView,
  sections,
  selected,
  chosen,
  onToggle,
  onSelectAll,
  onPick,
  drafts,
  gen,
  open,
  approveAllowed,
  editAllowed,
  bulkApprove,
  bulkBusy,
  bulkMenu,
  listRef,
  searchRef,
}: {
  all: Question[];
  visible: Question[];
  current: Question | null;
  view: View;
  onView: (v: Partial<View>) => void;
  sections: SectionProgress[];
  selected: Set<string>;
  /** The selected questions this view shows: the only ones a bulk action touches. */
  chosen: Question[];
  onToggle: (id: string, range?: boolean) => void;
  onSelectAll: (ids: string[]) => void;
  onPick: (id: string) => void;
  drafts: Record<string, Draft>;
  gen: Gen;
  open: boolean;
  approveAllowed: boolean;
  editAllowed: boolean;
  bulkApprove: () => void;
  bulkBusy: boolean;
  bulkMenu: (MenuItem | false)[];
  listRef: RefObject<HTMLDivElement | null>;
  searchRef: RefObject<HTMLInputElement | null>;
}) {
  const counts = useMemo(() => Object.fromEntries(FILTERS.map((f) => [f.id, all.filter(f.test).length])) as Record<Filter, number>, [all]);
  const grouped = sections.length > 1;
  const rows = useMemo<Row[]>(() => {
    const bySection = new Map(sections.map((s) => [s.name, s]));
    return visible.flatMap((q, i): Row[] => {
      const name = q.section ?? "";
      const starts = grouped && (i === 0 || (visible[i - 1]!.section ?? "") !== name);
      return [...(starts ? [{ kind: "section" as const, section: bySection.get(name)! }] : []), { kind: "question" as const, q }];
    });
  }, [visible, sections, grouped]);
  const virt = useVirtualizer({
    count: rows.length,
    getScrollElement: () => listRef.current,
    estimateSize: (i) => (rows[i]?.kind === "section" ? SECTION_H : ROW_H),
    getItemKey: (i) => (rows[i]?.kind === "question" ? (rows[i] as { q: Question }).q.id : `section-${i}`),
    overscan: 12,
  });
  const at = rows.findIndex((r) => r.kind === "question" && r.q.id === current?.id);
  const keep = useRef(at);
  useEffect(() => {
    if (at < 0) return;
    // Bring the section heading along when its first question is selected.
    virt.scrollToIndex(at > 0 && at < keep.current && rows[at - 1]?.kind === "section" ? at - 1 : at, { align: "auto" });
    keep.current = at;
  }, [at, rows.length]);

  const waiting = visible.filter(approvable);
  const approvableChosen = chosen.filter((q) => approvable(q) || drafts[q.id]).length;
  const selectable = open && (approveAllowed || editAllowed);

  const listKey = (e: RKE) => {
    if (e.key === " " && current && selectable) {
      e.preventDefault();
      if (!isResolved(current)) onToggle(current.id);
    }
  };

  return (
    <section aria-label="Question list" className="flex min-h-0 flex-col border-border max-md:h-80 max-md:border-b md:border-r">
      <div className="flex flex-col gap-2.5 border-b border-border p-3">
        <div className="relative">
          <Search size={14} aria-hidden="true" className="absolute top-1/2 left-2.5 -translate-y-1/2 text-fg-muted" />
          <Input ref={searchRef} type="search" aria-label="Search questions" placeholder="Search, or press /" value={view.search} onChange={(e) => onView({ search: e.target.value })} className="h-8 pl-8" />
        </div>
        {grouped && (
          <Select aria-label="Section" value={view.section ?? "\u0000"} onChange={(e) => onView({ section: e.target.value === "\u0000" ? null : e.target.value })} className="h-8 text-xs">
            <option value={"\u0000"}>All sections</option>
            {sections.map((s) => (
              <option key={s.name} value={s.name}>
                {s.name || "No section"} · {s.resolved} of {s.total}
              </option>
            ))}
          </Select>
        )}
        <div role="group" aria-label="Filter" className="-mx-1 flex flex-wrap gap-x-0.5 gap-y-1">
          {FILTERS.filter((f) => f.id === "all" || f.id === view.filter || counts[f.id]).map((f) => (
            <button
              key={f.id}
              type="button"
              aria-pressed={view.filter === f.id}
              onClick={(e) => {
                onView({ filter: f.id });
                backToList(e, listRef);
              }}
              className={cn("rounded-sm px-2 py-0.5 text-xs", view.filter === f.id ? "bg-accent-subtle font-medium text-accent" : "text-fg-muted hover:bg-surface-sunken hover:text-fg")}
            >
              {f.label} <span className="tabular-nums">{formatNumber(counts[f.id])}</span>
            </button>
          ))}
        </div>
        {selectable && (chosen.length > 0 || waiting.length > 0) && (
          <div className="flex h-7 items-center justify-between gap-2 text-xs">
            <button
              type="button"
              className="truncate font-medium text-accent hover:underline"
              onClick={(e) => {
                onSelectAll(chosen.length ? [] : waiting.map((x) => x.id));
                backToList(e, listRef);
              }}
            >
              {chosen.length ? `Clear selection${chosen.length > approvableChosen ? ` (${chosen.length})` : ""}` : `Select ${waiting.length} awaiting approval`}
            </button>
            {chosen.length > 0 && (
              <span className="flex shrink-0 items-center gap-1">
                {approveAllowed && approvableChosen > 0 && (
                  <Button size="sm" variant="primary" className="h-7" icon={<CheckCheck size={12} aria-hidden="true" />} loading={bulkBusy} onClick={bulkApprove}>
                    Approve {approvableChosen}
                  </Button>
                )}
                <Menu trigger={<IconButton label={`More for the ${chosen.length} selected`} icon={<MoreHorizontal size={14} aria-hidden="true" />} className="h-7 w-7" />} items={bulkMenu} />
              </span>
            )}
          </div>
        )}
      </div>
      {visible.length === 0 ? (
        <div className="p-3">
          <EmptyState
            title={all.length ? "No questions match" : "No questions yet"}
            action={
              all.length ? (
                <Button size="sm" onClick={() => onView({ filter: "all", section: null, search: "" })}>
                  Show all {formatNumber(all.length)}
                </Button>
              ) : undefined
            }
          />
        </div>
      ) : (
        <div
          ref={listRef}
          tabIndex={0}
          role="listbox"
          aria-label="Questions"
          aria-activedescendant={current ? `qrow-${current.id}` : undefined}
          onKeyDown={listKey}
          className="min-h-0 flex-1 overflow-auto focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent"
        >
          <div style={{ height: virt.getTotalSize(), position: "relative" }}>
            {virt.getVirtualItems().map((vi) => {
              const row = rows[vi.index]!;
              const place = { position: "absolute", top: 0, left: 0, right: 0, height: vi.size, transform: `translateY(${vi.start}px)` } as const;
              if (row.kind === "section")
                return (
                  <div key={vi.key} role="presentation" style={place} className="flex items-center justify-between gap-2 border-b border-border bg-surface-sunken px-3 text-xs text-fg-muted">
                    <span className="truncate font-medium">{row.section.name || "No section"}</span>
                    <span className="shrink-0 tabular-nums">
                      {row.section.resolved}/{row.section.total}
                    </span>
                  </div>
                );
              const item = row.q;
              const isCur = item.id === current?.id;
              const d = drafts[item.id];
              const r = gen.byQuestion.get(item.id);
              const resolved = isResolved(item);
              const noted = r && !resolved && !item.current && r.category !== "drafted" && r.category !== "suggested" ? CATEGORY[r.category] : null;
              return (
                <div
                  key={item.id}
                  id={`qrow-${item.id}`}
                  role="option"
                  aria-selected={isCur}
                  aria-checked={selectable && !resolved ? selected.has(item.id) : undefined}
                  onClick={(e) => (e.shiftKey && selectable ? onToggle(item.id, true) : onPick(item.id))}
                  style={place}
                  className={cn("flex cursor-pointer gap-2.5 border-b border-border px-3 py-2", isCur ? "bg-accent-subtle shadow-[inset_3px_0_0_var(--sqp-accent)]" : "hover:bg-surface-sunken")}
                >
                  {selectable && (
                    // A visual tick only: selection is exposed as aria-checked on the option, toggled with x or Space.
                    <span
                      aria-hidden="true"
                      onClick={(e) => {
                        e.stopPropagation();
                        if (!resolved) onToggle(item.id, e.shiftKey);
                      }}
                      className={cn("mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-sm border", selected.has(item.id) && !resolved ? "border-accent bg-accent text-accent-fg" : "border-border-strong", resolved && "invisible")}
                    >
                      {selected.has(item.id) && <Check size={10} />}
                    </span>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5 overflow-hidden text-xs whitespace-nowrap">
                      <span className="shrink-0 font-medium text-fg-muted tabular-nums">{item.vendor_question_id || item.display_id}</span>
                      <Badge tone={STATUS[item.status].tone}>{STATUS[item.status].label}</Badge>
                      {item.status === "open" && item.current?.origin === "prefilled" && <Badge tone="neutral">From file</Badge>}
                      {!resolved && isAiDraft(item) && <Badge tone="accent">{item.current!.origin === "ai_draft" ? "AI draft" : "AI, edited"}</Badge>}
                      {gen.pending.has(item.id) && !resolved ? (
                        <Badge tone="info">Drafting…</Badge>
                      ) : (
                        <>
                          {r?.category === "suggested" && !r.applied && !resolved && <Badge tone="info">Suggestion</Badge>}
                          {noted && <Badge tone={noted.tone}>{noted.short}</Badge>}
                        </>
                      )}
                      {d && <span className={cn("ml-auto", d.state === "error" || d.state === "conflict" ? "font-medium text-danger" : "text-fg-muted")}>{d.state === "saving" ? "Saving" : d.state === "dirty" ? "Edited" : "Not saved"}</span>}
                    </div>
                    <p className="mt-1 line-clamp-2 text-xs text-fg">{item.text}</p>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}
