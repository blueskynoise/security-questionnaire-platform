import { ShieldAlert } from "lucide-react";

/** Non-dismissible; uses a color production never uses (04 §3). */
export function DemoBanner() {
  return (
    <div role="note" aria-label="Synthetic demonstration" className="bg-demo px-4 py-1.5 text-center text-xs font-semibold tracking-wide text-demo-fg">
      SYNTHETIC DEMONSTRATION DATA — not a real organization
    </div>
  );
}

/** Shown to administrators while a production deployment relies on local authentication (10 §5). */
export function ReadinessNotice({ text }: { text: string }) {
  return (
    <div role="note" aria-label="Production readiness" className="flex items-start gap-2 border-b border-warning bg-warning-bg px-4 py-2 text-xs text-fg">
      <ShieldAlert size={14} aria-hidden="true" className="mt-0.5 shrink-0 text-warning" />
      <span>{text}</span>
    </div>
  );
}
