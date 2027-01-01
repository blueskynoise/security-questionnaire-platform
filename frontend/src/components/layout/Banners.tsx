import { ChevronDown, ShieldAlert } from "lucide-react";

/** Non-dismissible; uses a color production never uses (04 §3). */
export function DemoBanner() {
  return (
    <div role="note" aria-label="Synthetic demonstration" className="shrink-0 bg-demo px-4 py-1 text-center text-2xs font-semibold tracking-wide text-demo-fg">
      SYNTHETIC DEMONSTRATION DATA — not a real organization
    </div>
  );
}

/**
 * Shown to administrators while a production deployment relies on local authentication (10 §5). It can't be
 * dismissed. The first sentence is always visible; the explanation opens below it.
 */
export function ReadinessNotice({ text }: { text: string }) {
  const end = text.indexOf(". ") + 1;
  const [headline, rest] = end ? [text.slice(0, end), text.slice(end + 1)] : [text, ""];
  return (
    <div role="note" aria-label="Production readiness" className="shrink-0 border-b border-border bg-warning-bg text-xs text-fg">
      <details className="group px-4 py-1.5">
        <summary className="flex list-none items-center gap-2 rounded-sm [&::-webkit-details-marker]:hidden">
          <ShieldAlert size={14} aria-hidden="true" className="shrink-0 text-warning" />
          <span className="font-medium">{headline}</span>
          {rest && (
            <span className="inline-flex shrink-0 items-center gap-0.5 text-warning underline-offset-2 group-hover:underline">
              Why <ChevronDown size={12} aria-hidden="true" className="group-open:rotate-180" />
            </span>
          )}
        </summary>
        {rest && <p className="max-w-3xl pt-1 pb-1 pl-5.5">{rest}</p>}
      </details>
    </div>
  );
}
