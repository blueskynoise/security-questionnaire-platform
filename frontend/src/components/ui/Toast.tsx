import { CheckCircle2, Info, X, XCircle } from "lucide-react";
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import { cn } from "../../lib/cn";

type ToastTone = "success" | "info" | "danger";
interface ToastItem {
  id: number;
  tone: ToastTone;
  message: string;
}

const ToastContext = createContext<(message: string, tone?: ToastTone) => void>(() => {});

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const dismiss = useCallback((id: number) => setItems((xs) => xs.filter((x) => x.id !== id)), []);
  const push = useCallback(
    (message: string, tone: ToastTone = "success") => {
      const id = Date.now() + Math.random();
      setItems((xs) => [...xs.slice(-3), { id, tone, message }]);
      if (tone !== "danger") setTimeout(() => dismiss(id), 5000);
    },
    [dismiss],
  );
  const value = useMemo(() => push, [push]);
  const icons = { success: CheckCircle2, info: Info, danger: XCircle };
  const iconTone = { success: "text-success", info: "text-info", danger: "text-danger" };
  return (
    <ToastContext.Provider value={value}>
      {children}
      <div aria-live="polite" role="region" aria-label="Notifications" className="fixed right-4 bottom-4 z-50 flex w-80 flex-col gap-2">
        {items.map((t) => {
          const Icon = icons[t.tone];
          return (
            <div
              key={t.id}
              role={t.tone === "danger" ? "alert" : "status"}
              className={cn(
                "flex items-start gap-2 rounded-md border bg-surface-raised p-3 text-sm text-fg shadow-raised",
                t.tone === "danger" ? "border-danger" : t.tone === "success" ? "border-success" : "border-info",
              )}
            >
              <Icon size={16} aria-hidden="true" className={cn("mt-0.5 shrink-0", iconTone[t.tone])} />
              <span className="flex-1">{t.message}</span>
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
