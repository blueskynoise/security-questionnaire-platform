import { Check, Plus } from "lucide-react";
import { useId, useMemo, useState, type KeyboardEvent } from "react";
import { cn } from "../../lib/cn";

export interface ComboOption {
  value: string;
  label: string;
}

/** Searchable single-select with optional inline creation ("create new") — 04 §2. */
export function Combobox({
  label,
  options,
  value,
  onChange,
  onCreate,
  placeholder = "Search…",
}: {
  label: string;
  options: ComboOption[];
  value: string | null;
  onChange: (value: string | null) => void;
  onCreate?: (label: string) => void;
  placeholder?: string;
}) {
  const id = useId();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const filtered = useMemo(
    () => options.filter((o) => o.label.toLowerCase().includes(query.trim().toLowerCase())),
    [options, query],
  );
  const canCreate = !!onCreate && query.trim() !== "" && !options.some((o) => o.label.toLowerCase() === query.trim().toLowerCase());
  const count = filtered.length + (canCreate ? 1 : 0);
  const selected = options.find((o) => o.value === value);

  const choose = (i: number) => {
    if (i < filtered.length) onChange(filtered[i]!.value);
    else if (canCreate) onCreate!(query.trim());
    setQuery("");
    setOpen(false);
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
      setActive((a) => Math.min(a + 1, count - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === "Enter" && open && count > 0) {
      e.preventDefault();
      choose(active);
    } else if (e.key === "Escape") {
      setOpen(false);
    }
  };

  return (
    <div className="relative flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-medium text-fg">
        {label}
      </label>
      <input
        id={id}
        role="combobox"
        aria-expanded={open}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        aria-activedescendant={open && count ? `${id}-opt-${active}` : undefined}
        value={open ? query : (selected?.label ?? "")}
        placeholder={placeholder}
        onFocus={() => {
          setOpen(true);
          setActive(0);
        }}
        onBlur={() => setTimeout(() => setOpen(false), 120)}
        onChange={(e) => {
          setQuery(e.target.value);
          setOpen(true);
          setActive(0);
        }}
        onKeyDown={onKey}
        className="h-9 w-full rounded-md border border-border-strong bg-surface px-2.5 text-sm text-fg placeholder:text-fg-muted"
      />
      {open && (
        <ul
          id={`${id}-list`}
          role="listbox"
          aria-label={label}
          className="absolute top-full z-30 mt-1 max-h-60 w-full overflow-auto rounded-md border border-border bg-surface-raised py-1 shadow-raised"
        >
          {filtered.map((o, i) => (
            <li
              key={o.value}
              id={`${id}-opt-${i}`}
              role="option"
              aria-selected={o.value === value}
              onMouseDown={(e) => {
                e.preventDefault();
                choose(i);
              }}
              className={cn("flex cursor-pointer items-center justify-between px-2.5 py-1.5 text-sm text-fg", i === active && "bg-accent-subtle")}
            >
              {o.label}
              {o.value === value && <Check size={14} aria-hidden="true" />}
            </li>
          ))}
          {canCreate && (
            <li
              id={`${id}-opt-${filtered.length}`}
              role="option"
              aria-selected={false}
              onMouseDown={(e) => {
                e.preventDefault();
                choose(filtered.length);
              }}
              className={cn("flex cursor-pointer items-center gap-1.5 px-2.5 py-1.5 text-sm text-accent", active === filtered.length && "bg-accent-subtle")}
            >
              <Plus size={14} aria-hidden="true" /> Create “{query.trim()}”
            </li>
          )}
          {count === 0 && <li className="px-2.5 py-1.5 text-sm text-fg-muted">No matches</li>}
        </ul>
      )}
    </div>
  );
}
