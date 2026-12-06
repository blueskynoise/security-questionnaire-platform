import { AlertTriangle, Inbox, Lock, RotateCcw } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../../lib/cn";
import type { ApiError } from "../../lib/api";

export function Spinner({ size = 16, label = "Loading" }: { size?: number; label?: string }) {
  return (
    <span role={label ? "status" : undefined} className="inline-flex items-center">
      <svg width={size} height={size} viewBox="0 0 24 24" className="animate-spin" aria-hidden="true">
        <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" />
        <path d="M21 12a9 9 0 0 0-9-9" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
      </svg>
      {label && <span className="sr-only">{label}</span>}
    </span>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("animate-pulse rounded-md bg-surface-sunken", className)} />;
}

export function LoadingBlock({ label = "Loading", rows = 3 }: { label?: string; rows?: number }) {
  return (
    <div role="status" aria-live="polite" className="flex flex-col gap-2">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-8 w-full" />
      ))}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
  icon,
}: {
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  icon?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-border px-6 py-10 text-center">
      <span className="text-fg-muted" aria-hidden="true">
        {icon ?? <Inbox size={28} />}
      </span>
      <h3 className="text-base font-semibold text-fg">{title}</h3>
      {description && <p className="max-w-md text-sm text-fg-muted">{description}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

/** Says what failed, whether anything was saved, and the next step (04 §6). */
export function ErrorState({
  title = "Something went wrong",
  error,
  saved,
  onRetry,
}: {
  title?: string;
  error?: ApiError | Error | null;
  saved?: "nothing" | "saved" | "unknown";
  onRetry?: () => void;
}) {
  const savedText =
    saved === "saved"
      ? "Your changes were saved."
      : saved === "nothing"
        ? "Nothing was saved."
        : saved === "unknown"
          ? "We couldn't confirm whether your change was saved. Reload to check before retrying."
          : null;
  return (
    <div role="alert" className="flex items-start gap-3 rounded-lg border border-danger bg-danger-bg p-4">
      <AlertTriangle size={18} className="mt-0.5 shrink-0 text-danger" aria-hidden="true" />
      <div className="flex-1">
        <p className="font-semibold text-fg">{title}</p>
        {error?.message && <p className="text-sm text-fg">{error.message}</p>}
        {savedText && <p className="text-sm text-fg">{savedText}</p>}
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="mt-2 inline-flex items-center gap-1 text-sm font-medium text-danger underline"
          >
            <RotateCcw size={14} aria-hidden="true" /> Retry
          </button>
        )}
      </div>
    </div>
  );
}

export function PermissionDenied({ what = "this page" }: { what?: string }) {
  return (
    <EmptyState
      icon={<Lock size={28} />}
      title="You don't have access"
      description={`Your role or access grants don't include ${what}. Ask an administrator if you need it.`}
    />
  );
}

export function Alert({
  tone = "info",
  title,
  children,
}: {
  tone?: "info" | "warning" | "danger" | "success";
  title?: string;
  children?: ReactNode;
}) {
  const tones = {
    info: "border-info bg-info-bg",
    warning: "border-warning bg-warning-bg",
    danger: "border-danger bg-danger-bg",
    success: "border-success bg-success-bg",
  };
  return (
    <div role={tone === "danger" ? "alert" : "note"} className={cn("rounded-md border-l-4 p-3 text-sm text-fg", tones[tone])}>
      {title && <p className="font-semibold">{title}</p>}
      {children}
    </div>
  );
}

export function KeyboardHint({ keys }: { keys: string[] }) {
  return (
    <span className="inline-flex gap-0.5" aria-label={`Keyboard shortcut: ${keys.join(" ")}`}>
      {keys.map((k) => (
        <kbd key={k} className="rounded-sm border border-border bg-surface-sunken px-1 font-mono text-xs text-fg-muted">
          {k}
        </kbd>
      ))}
    </span>
  );
}
