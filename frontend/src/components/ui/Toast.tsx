import { CheckCircle2, Info, X, XCircle } from "lucide-react";
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import { cn } from "../../lib/cn";

type ToastTone = "success" | "info" | "danger";
interface ToastItem {
  id: number;
  tone: ToastTone;
  message: string;
  action?: ToastAction;
}
/** One step back, offered while the message is up. */
export interface ToastAction {
  label: string;
  onClick: () => void;
}

const ToastContext = createContext<(message: string, tone?: ToastTone, action?: ToastAction) => void>(() => {});

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const dismiss = useCallback((id: number) => setItems((xs) => xs.filter((x) => x.id !== id)), []);
  const push = useCallback(
    (message: string, tone: ToastTone = "success", action?: ToastAction) => {
      const id = Date.now() + Math.random();
      // The latest result replaces the one before; an error stays until it is dismissed.
      setItems((xs) => [...xs.filter((x) => x.tone === "danger").slice(-3), { id, tone, message, action }]);
      if (tone !== "danger") setTimeout(() => dismiss(id), action ? 9000 : 5000);
    },
    [dismiss],
  );
  const value = useMemo(() => push, [push]);
  const icons = { success: CheckCircle2, info: Info, danger: XCircle };
  const iconTone = { success: "text-success", info: "text-info", danger: "text-danger" };
  return (
    <ToastContext.Provider value={value}>
      {children}
      {/* On the left: the right-hand bottom corner is where decisions are made. */}
      <div aria-live="polite" role="region" aria-label="Notifications" className="fixed bottom-4 left-4 z-50 flex w-80 flex-col gap-2 max-md:right-4 max-md:bottom-20 max-md:w-auto">
        {items.map((t) => {
          const Icon = icons[t.tone];
          return (
            <div
              key={t.id}
              role={t.tone === "danger" ? "alert" : "status"}
              className={cn(
                "flex items-start gap-2 animate-pop rounded-lg border border-border bg-surface-raised p-3 text-sm text-fg shadow-raised",
              )}
            >
              <Icon size={16} aria-hidden="true" className={cn("mt-0.5 shrink-0", iconTone[t.tone])} />
              <span className="flex-1">{t.message}</span>
              {t.action && (
                <button
                  type="button"
                  onClick={() => {
                    t.action!.onClick();
                    dismiss(t.id);
                  }}
                  className="rounded-sm font-medium text-accent hover:underline"
                >
                  {t.action.label}
                </button>
              )}
              <button type="button" aria-label="Dismiss notification" onClick={() => dismiss(t.id)} className="text-fg-muted hover:text-fg">
                <X size={14} aria-hidden="true" />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);
