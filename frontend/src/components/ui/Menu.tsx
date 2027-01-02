import * as DM from "@radix-ui/react-dropdown-menu";
import type { ReactNode } from "react";
import { cn } from "../../lib/cn";

export interface MenuItem {
  label: string;
  icon?: ReactNode;
  onSelect?: () => void;
  href?: string;
  disabled?: boolean;
  hint?: string;
  /** Draws a line above this item. */
  separated?: boolean;
}

/** Secondary actions behind one button, so a toolbar never wraps. */
export function Menu({ trigger, items, align = "end" }: { trigger: ReactNode; items: (MenuItem | false | null | undefined)[]; align?: "start" | "end" }) {
  const item = "flex cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 text-sm text-fg outline-none data-[disabled]:cursor-not-allowed data-[disabled]:text-fg-muted data-[highlighted]:bg-accent-subtle";
  return (
    <DM.Root modal={false}>
      <DM.Trigger asChild>{trigger}</DM.Trigger>
      <DM.Portal>
        <DM.Content align={align} sideOffset={6} className="animate-pop z-50 min-w-52 rounded-lg border border-border bg-surface-raised p-1.5 shadow-raised">
          {items.map((i) =>
            !i ? null : (
              <div key={i.label} role="presentation">
                {i.separated && <DM.Separator className="-mx-1.5 my-1 h-px bg-border" />}
                <DM.Item asChild={!!i.href} disabled={i.disabled} onSelect={() => i.onSelect?.()} className={cn(item)}>
                  {i.href ? (
                    <a href={i.href}>
                      <span className="text-fg-muted">{i.icon}</span> {i.label}
                    </a>
                  ) : (
                    <>
                      <span aria-hidden="true" className="text-fg-muted">{i.icon}</span>
                      <span className="flex-1">{i.label}</span>
                      {i.hint && <span className="text-xs text-fg-muted">{i.hint}</span>}
                    </>
                  )}
                </DM.Item>
              </div>
            ),
          )}
        </DM.Content>
      </DM.Portal>
    </DM.Root>
  );
}
