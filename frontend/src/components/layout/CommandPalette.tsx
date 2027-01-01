import * as RD from "@radix-ui/react-dialog";
import { Command } from "cmdk";
import { LogOut, Monitor, Moon, Sun } from "lucide-react";
import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import type { SessionInfo } from "../../lib/api";
import { setTheme } from "../../lib/theme";
import { visibleNav } from "./nav";

const MODES = [
  ["light", "Use light mode", Sun],
  ["dark", "Use dark mode", Moon],
  ["system", "Match the system's mode", Monitor],
] as const;

export function useCommandPaletteHotkey(open: () => void) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        open();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);
}

export function CommandPalette({
  open,
  onOpenChange,
  session,
  onLogout,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  session: SessionInfo;
  onLogout: () => void;
}) {
  const navigate = useNavigate();
  const run = (fn: () => void) => {
    onOpenChange(false);
    fn();
  };
  const item = "flex cursor-pointer items-center gap-2.5 rounded-md px-2.5 py-2 text-sm text-fg data-[selected=true]:bg-accent-subtle";
  return (
    <RD.Root open={open} onOpenChange={onOpenChange}>
      <RD.Portal>
        <RD.Overlay className="animate-fade fixed inset-0 z-40 bg-black/50" />
        <RD.Content className="animate-pop fixed top-[15vh] left-1/2 z-50 w-[calc(100vw-2rem)] max-w-lg -translate-x-1/2 overflow-hidden rounded-xl border border-border bg-surface-raised shadow-raised">
          <RD.Title className="sr-only">Command palette</RD.Title>
          <RD.Description className="sr-only">Type to search pages and actions</RD.Description>
          <Command label="Command palette" className="flex flex-col">
            <Command.Input
              autoFocus
              placeholder="Go to a page or run an action…"
              className="h-12 border-b border-border bg-transparent px-4 text-sm text-fg outline-none placeholder:text-fg-muted"
            />
            <Command.List className="max-h-80 overflow-auto p-1.5">
              <Command.Empty className="px-2 py-3 text-sm text-fg-muted">No results.</Command.Empty>
              <Command.Group heading="Go to" className="text-xs text-fg-muted [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1">
                {visibleNav(session, { built: false }).map((i) => (
                  <Command.Item key={i.to} value={i.label} onSelect={() => run(() => navigate(i.to))} className={item}>
                    <i.icon size={15} aria-hidden="true" className="text-fg-muted" />
                    {i.label}
                    {i.planned && <span className="ml-auto text-2xs text-fg-muted">Not built yet</span>}
                  </Command.Item>
                ))}
              </Command.Group>
              <Command.Group heading="Actions" className="text-xs text-fg-muted [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1">
                {session.branding.allow_mode_switch &&
                  MODES.map(([mode, label, Icon]) => (
                    <Command.Item key={mode} value={`appearance theme ${label}`} onSelect={() => run(() => setTheme(mode))} className={item}>
                      <Icon size={15} aria-hidden="true" className="text-fg-muted" /> {label}
                    </Command.Item>
                  ))}
                <Command.Item value="sign out log out" onSelect={() => run(onLogout)} className={item}>
                  <LogOut size={15} aria-hidden="true" className="text-fg-muted" /> Sign out
                </Command.Item>
              </Command.Group>
            </Command.List>
          </Command>
        </RD.Content>
      </RD.Portal>
    </RD.Root>
  );
}
