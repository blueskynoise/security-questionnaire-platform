import { ChevronLeft } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { cn } from "../../lib/cn";
import { usePageTitle } from "../../lib/title";

/** Title, one line of context and the page's actions. Every page starts with one. */
export function PageHeader({
  title,
  description,
  actions,
  back,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  back?: { to: string; label: string };
}) {
  usePageTitle(title);
  return (
    <header className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div className="min-w-0">
        {back && <BackLink {...back} />}
        <h1 className="text-xl font-semibold text-balance text-fg">{title}</h1>
        {description && <div className="mt-1 max-w-2xl text-sm text-fg-muted">{description}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2 sm:pt-0.5">{actions}</div>}
    </header>
  );
}

export function BackLink({ to, label }: { to: string; label: string }) {
  return (
    <Link to={to} className="-ml-1 mb-1 inline-flex items-center gap-0.5 rounded-sm text-xs text-fg-muted hover:text-fg">
      <ChevronLeft size={14} aria-hidden="true" /> {label}
    </Link>
  );
}

export function Card({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={cn("rounded-lg border border-border bg-surface shadow-card", className)}>{children}</div>;
}

/** A titled group on a settings page: what it is on the left, its controls in a card on the right. */
export function SettingsSection({ id, title, description, children }: { id: string; title: string; description?: ReactNode; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="grid gap-x-10 gap-y-4 border-t border-border py-8 first:border-t-0 first:pt-0 lg:grid-cols-[15rem_minmax(0,1fr)]">
      <div>
        <h2 id={id} className="text-sm font-semibold text-fg">
          {title}
        </h2>
        {description && <div className="mt-1 text-xs text-fg-muted">{description}</div>}
      </div>
      <div className="min-w-0">{children}</div>
    </section>
  );
}

/** Decorative: always put the numbers in text next to it. */
export function ProgressBar({ value, total, className }: { value: number; total: number; className?: string }) {
  const done = total > 0 && value >= total;
  return (
    <div className={cn("h-1.5 overflow-hidden rounded-full bg-surface-sunken", className)} aria-hidden="true">
      <div className={cn("h-full rounded-full transition-[width] duration-300", done ? "bg-success" : "bg-accent")} style={{ width: total ? `${(value / total) * 100}%` : 0 }} />
    </div>
  );
}

export interface Segment<T extends string> {
  value: T;
  label: ReactNode;
}

/** A small set of exclusive choices, shown side by side (radio buttons underneath). */
export function Segmented<T extends string>({
  label,
  name,
  value,
  options,
  onChange,
  disabled,
}: {
  label: string;
  name: string;
  value: T;
  options: Segment<T>[];
  onChange: (v: T) => void;
  disabled?: boolean;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex max-w-full flex-wrap gap-0.5 rounded-md border border-border bg-surface-sunken p-0.5">
      {options.map((o) => (
        <label
          key={o.value}
          className={cn(
            "relative flex h-7 items-center gap-1.5 rounded-sm px-3 text-xs font-medium has-focus-visible:outline-2 has-focus-visible:outline-focus",
            value === o.value ? "bg-surface-raised text-fg shadow-card ring-1 ring-border" : "text-fg-muted",
            disabled ? "opacity-60" : "hover:text-fg",
          )}
        >
          <input type="radio" name={name} value={o.value} checked={value === o.value} disabled={disabled} onChange={() => onChange(o.value)} className="sr-only" />
          {o.label}
        </label>
      ))}
    </div>
  );
}
