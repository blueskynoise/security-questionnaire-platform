import {
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type Row as TRow,
  type RowSelectionState,
  type SortingState,
  type VisibilityState,
} from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp, ArrowUpDown, Columns3, Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { cn } from "../../lib/cn";
import { EmptyState, ErrorState, LoadingBlock } from "../ui/Feedback";

interface SavedView {
  name: string;
  sorting: SortingState;
  filter: string;
  visibility: VisibilityState;
}

const VIRTUALIZE_ABOVE = 200;
// Stable identity matters: a fresh [] per render made TanStack Table recompute rows and queue a state
// reset in a microtask on every render, which re-rendered the table forever.
const NO_ROWS: never[] = [];
const ROW_HEIGHT = 40;

export interface DataTableProps<T> {
  label: string;
  data: T[] | undefined;
  columns: ColumnDef<T, unknown>[];
  getRowId: (row: T) => string;
  loading?: boolean;
  error?: Error | null;
  onRetry?: () => void;
  empty?: ReactNode;
  /** Enables row selection; the bar renders these actions for the selected rows. */
  bulkActions?: (selected: T[], clear: () => void) => ReactNode;
  /** localStorage key for saved views; omit to disable. Views store only sort, filter and column visibility. */
  viewsKey?: string;
  toolbar?: ReactNode;
}

export function DataTable<T>({
  label,
  data,
  columns,
  getRowId,
  loading,
  error,
  onRetry,
  empty,
  bulkActions,
  viewsKey,
  toolbar,
}: DataTableProps<T>) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const [filter, setFilter] = useState("");
  const [visibility, setVisibility] = useState<VisibilityState>({});
  const [selection, setSelection] = useState<RowSelectionState>({});
  const [views, setViews] = useState<SavedView[]>(() => loadViews(viewsKey));
  const [showColumns, setShowColumns] = useState(false);

  const allColumns = useMemo<ColumnDef<T, unknown>[]>(() => {
    if (!bulkActions) return columns;
    return [
      {
        id: "_select",
        enableSorting: false,
        enableHiding: false,
        header: ({ table }) => (
          <input
            type="checkbox"
            aria-label="Select all rows"
            className="h-4 w-4 accent-[var(--sqp-accent)]"
            checked={table.getIsAllRowsSelected()}
            ref={(el) => {
              if (el) el.indeterminate = table.getIsSomeRowsSelected();
            }}
            onChange={table.getToggleAllRowsSelectedHandler()}
          />
        ),
        cell: ({ row }) => (
          <input
            type="checkbox"
            aria-label={`Select row ${row.id}`}
            className="h-4 w-4 accent-[var(--sqp-accent)]"
            checked={row.getIsSelected()}
            onChange={row.getToggleSelectedHandler()}
          />
        ),
      },
      ...columns,
    ];
  }, [columns, bulkActions]);

  const table = useReactTable({
    data: data ?? NO_ROWS,
    autoResetAll: false, // no pagination or expansion to reset
    columns: allColumns,
    getRowId,
    state: { sorting, globalFilter: filter, columnVisibility: visibility, rowSelection: selection },
    onSortingChange: setSorting,
    onGlobalFilterChange: setFilter,
    onColumnVisibilityChange: setVisibility,
    onRowSelectionChange: setSelection,
    enableRowSelection: !!bulkActions,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
  });

  const rows = table.getRowModel().rows;
  const scrollRef = useRef<HTMLDivElement>(null);
  const virtual = rows.length > VIRTUALIZE_ABOVE;

  useEffect(() => {
    if (viewsKey) localStorage.setItem(viewsKey, JSON.stringify(views));
  }, [views, viewsKey]);

  const selected = table.getSelectedRowModel().rows.map((r) => r.original);
  const clear = () => setSelection({});
  const visibleCount = table.getVisibleLeafColumns().length;

  if (error) return <ErrorState title={`Couldn't load ${label.toLowerCase()}`} error={error} onRetry={onRetry} />;


  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative">
          <Search size={14} aria-hidden="true" className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-fg-muted" />
          <input
            type="search"
            aria-label={`Filter ${label.toLowerCase()}`}
            placeholder="Filter…"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            className="h-8 w-56 rounded-md border border-border-strong bg-surface pr-2.5 pl-8 text-sm text-fg placeholder:text-fg-muted"
          />
        </div>
        <div className="relative">
          <button
            type="button"
            aria-expanded={showColumns}
            onClick={() => setShowColumns((s) => !s)}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong bg-surface px-2.5 text-xs text-fg hover:bg-surface-sunken"
          >
            <Columns3 size={14} aria-hidden="true" /> Columns
          </button>
          {showColumns && (
            <fieldset className="absolute z-20 mt-1 flex w-48 flex-col gap-1 rounded-md border border-border bg-surface-raised p-2 shadow-raised">
              <legend className="sr-only">Visible columns</legend>
              {table
                .getAllLeafColumns()
                .filter((c) => c.getCanHide())
                .map((c) => (
                  <label key={c.id} className="flex items-center gap-2 text-sm text-fg">
                    <input type="checkbox" className="accent-[var(--sqp-accent)]" checked={c.getIsVisible()} onChange={c.getToggleVisibilityHandler()} />
                    {typeof c.columnDef.header === "string" ? c.columnDef.header : c.id}
                  </label>
                ))}
            </fieldset>
          )}
        </div>
        {viewsKey && (
          <>
            <select
              aria-label="Saved views"
              className="h-8 rounded-md border border-border-strong bg-surface px-2 text-xs text-fg"
              value=""
              onChange={(e) => {
                const v = views.find((x) => x.name === e.target.value);
                if (v) {
                  setSorting(v.sorting);
                  setFilter(v.filter);
                  setVisibility(v.visibility);
                }
              }}
            >
              <option value="">Saved views…</option>
              {views.map((v) => (
                <option key={v.name} value={v.name}>
                  {v.name}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="h-8 rounded-md px-2 text-xs text-accent hover:underline"
              onClick={() => {
                const name = window.prompt("Name this view");
                if (name?.trim()) setViews((vs) => [...vs.filter((v) => v.name !== name.trim()), { name: name.trim(), sorting, filter, visibility }]);
              }}
            >
              Save view
            </button>
          </>
        )}
        <div className="ml-auto flex items-center gap-2">{toolbar}</div>
      </div>

      {bulkActions && selected.length > 0 && (
        <div role="region" aria-label="Bulk actions" className="flex items-center gap-3 rounded-md border border-accent bg-accent-subtle px-3 py-1.5 text-sm text-fg">
          <span>{selected.length} selected</span>
          {bulkActions(selected, clear)}
          <button type="button" className="ml-auto text-xs text-accent hover:underline" onClick={clear}>
            Clear selection
          </button>
        </div>
      )}

      <div ref={scrollRef} className={cn("overflow-auto rounded-lg border border-border bg-surface", virtual && "max-h-[70vh]")}>
        <table className="w-full border-collapse text-sm" aria-label={label} aria-rowcount={virtual ? rows.length + 1 : undefined}>
          <thead className="sticky top-0 z-10 bg-surface-sunken">
            {table.getHeaderGroups().map((hg) => (
              <tr key={hg.id}>
                {hg.headers.map((h) => {
                  const sort = h.column.getIsSorted();
                  return (
                    <th
                      key={h.id}
                      scope="col"
                      aria-sort={sort === "asc" ? "ascending" : sort === "desc" ? "descending" : undefined}
                      className="border-b border-border px-3 py-2 text-left text-xs font-semibold text-fg-muted"
                    >
                      {h.isPlaceholder ? null : h.column.getCanSort() ? (
                        <button type="button" onClick={h.column.getToggleSortingHandler()} className="inline-flex items-center gap-1 hover:text-fg">
                          {flexRender(h.column.columnDef.header, h.getContext())}
                          {sort === "asc" ? <ArrowUp size={12} aria-hidden="true" /> : sort === "desc" ? <ArrowDown size={12} aria-hidden="true" /> : <ArrowUpDown size={12} aria-hidden="true" className="opacity-50" />}
                        </button>
                      ) : (
                        flexRender(h.column.columnDef.header, h.getContext())
                      )}
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td colSpan={visibleCount} className="p-3">
                  <LoadingBlock label={`Loading ${label.toLowerCase()}`} />
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={visibleCount} className="p-3">
                  {filter ? <EmptyState title="No matches" description="No rows match this filter." /> : (empty ?? <EmptyState title="Nothing here yet" />)}
                </td>
              </tr>
            ) : (
              <Rows rows={rows} virtual={virtual} scrollRef={scrollRef} selectable={!!bulkActions} />
            )}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-fg-muted" aria-live="polite">
        {loading ? "" : `${rows.length} of ${data?.length ?? 0} rows`}
      </p>
    </div>
  );
}

function RowView<T>({ row, index, virtual, selectable }: { row: TRow<T>; index: number; virtual: boolean; selectable: boolean }) {
  return (
    <tr
      aria-rowindex={virtual ? index + 2 : undefined}
      aria-selected={selectable ? row.getIsSelected() : undefined}
      className="border-b border-border last:border-0 hover:bg-surface-sunken"
      style={virtual ? { height: ROW_HEIGHT } : undefined}
    >
      {row.getVisibleCells().map((cell) => (
        <td key={cell.id} className="px-3 py-2 align-middle text-fg">
          {flexRender(cell.column.columnDef.cell, cell.getContext())}
        </td>
      ))}
    </tr>
  );
}

function Rows<T>(props: { rows: TRow<T>[]; virtual: boolean; scrollRef: RefObject<HTMLDivElement | null>; selectable: boolean }) {
  // The virtualizer only exists for large tables: a mounted-but-disabled instance re-notified on every
  // layout change and could loop when an overlay changed the page layout.
  if (props.virtual) return <VirtualRows {...props} />;
  return (
    <>
      {props.rows.map((row, index) => (
        <RowView key={row.id} row={row} index={index} virtual={false} selectable={props.selectable} />
      ))}
    </>
  );
}

function VirtualRows<T>({ rows, scrollRef, selectable }: { rows: TRow<T>[]; scrollRef: RefObject<HTMLDivElement | null>; selectable: boolean }) {
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 12,
  });
  const items = virtualizer.getVirtualItems();
  const padTop = items.length ? items[0]!.start : 0;
  const padBottom = items.length ? virtualizer.getTotalSize() - items[items.length - 1]!.end : 0;
  return (
    <>
      {padTop > 0 && <tr aria-hidden="true" style={{ height: padTop }} />}
      {items.map((it) => (
        <RowView key={rows[it.index]!.id} row={rows[it.index]!} index={it.index} virtual selectable={selectable} />
      ))}
      {padBottom > 0 && <tr aria-hidden="true" style={{ height: padBottom }} />}
    </>
  );
}

function loadViews(key?: string): SavedView[] {
  if (!key) return [];
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as SavedView[]) : [];
  } catch {
    return [];
  }
}
