import * as RD from "@radix-ui/react-dialog";
import * as RT from "@radix-ui/react-tooltip";
import { X } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../../lib/cn";

export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  wide,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: string;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  return (
    <RD.Root open={open} onOpenChange={onOpenChange}>
      <RD.Portal>
        <RD.Overlay className="fixed inset-0 z-40 bg-black/40" />
        <RD.Content
          aria-describedby={description ? undefined : undefined}
          className={cn(
            "fixed top-[12vh] left-1/2 z-50 w-[calc(100vw-2rem)] -translate-x-1/2 rounded-lg border border-border bg-surface-raised p-5 shadow-raised",
            wide ? "max-w-2xl" : "max-w-md",
          )}
        >
          <div className="mb-3 flex items-start justify-between gap-4">
            <div>
              <RD.Title className="text-lg font-semibold text-fg">{title}</RD.Title>
              {description ? (
                <RD.Description className="text-sm text-fg-muted">{description}</RD.Description>
              ) : (
                <RD.Description className="sr-only">{title}</RD.Description>
              )}
            </div>
            <RD.Close aria-label="Close" className="rounded-md p-1 text-fg-muted hover:bg-surface-sunken hover:text-fg">
              <X size={16} aria-hidden="true" />
            </RD.Close>
          </div>
          {children}
          {footer && <div className="mt-5 flex justify-end gap-2">{footer}</div>}
        </RD.Content>
      </RD.Portal>
    </RD.Root>
  );
}

export function Sheet({
  open,
  onOpenChange,
  title,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  children: ReactNode;
}) {
  return (
    <RD.Root open={open} onOpenChange={onOpenChange}>
      <RD.Portal>
        <RD.Overlay className="fixed inset-0 z-40 bg-black/30" />
        <RD.Content className="fixed top-0 right-0 z-50 flex h-full w-full max-w-md flex-col border-l border-border bg-surface-raised shadow-raised">
          <div className="flex items-center justify-between border-b border-border px-4 py-3">
            <RD.Title className="text-base font-semibold text-fg">{title}</RD.Title>
            <RD.Description className="sr-only">{title}</RD.Description>
            <RD.Close aria-label="Close" className="rounded-md p-1 text-fg-muted hover:bg-surface-sunken hover:text-fg">
              <X size={16} aria-hidden="true" />
            </RD.Close>
          </div>
          <div className="flex-1 overflow-auto p-4">{children}</div>
        </RD.Content>
      </RD.Portal>
    </RD.Root>
  );
}

export function Tooltip({ content, children }: { content: ReactNode; children: ReactNode }) {
  return (
    <RT.Root delayDuration={300}>
      <RT.Trigger asChild>{children}</RT.Trigger>
      <RT.Portal>
        <RT.Content
          sideOffset={4}
          className="z-50 max-w-xs rounded-md border border-border bg-surface-raised px-2 py-1 text-xs text-fg shadow-raised"
        >
          {content}
        </RT.Content>
      </RT.Portal>
    </RT.Root>
  );
}

export const TooltipProvider = RT.Provider;
