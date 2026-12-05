import * as RD from "@radix-ui/react-dialog";
import { Command } from "cmdk";
import { LogOut, Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { currentTheme, setTheme } from "../../lib/theme";
import type { NavGroup } from "./nav";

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
  nav,
  onLogout,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  nav: NavGroup[];
  onLogout: () => void;
}) {
  const navigate = useNavigate();
  const [, force] = useState(0);
  const run = (fn: () => void) => {
    onOpenChange(false);
    fn();
  };
  const item = "flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm text-fg data-[selected=true]:bg-accent-subtle";
  return (
    <RD.Root open={open} onOpenChange={onOpenChange}>
      <RD.Portal>
        <RD.Overlay className="fixed inset-0 z-40 bg-black/40" />
        <RD.Content className="fixed top-[15vh] left-1/2 z-50 w-[calc(100vw-2rem)] max-w-lg -translate-x-1/2 overflow-hidden rounded-lg border border-border bg-surface-raised shadow-raised">
          <RD.Title className="sr-only">Command palette</RD.Title>
          <RD.Description className="sr-only">Type to search pages and actions</RD.Description>
          <Command label="Command palette" className="flex flex-col">
            <Command.Input
              autoFocus
              placeholder="Go to or do…"
              className="h-11 border-b border-border bg-transparent px-3 text-sm text-fg outline-none placeholder:text-fg-muted"
            />
            <Command.List className="max-h-80 overflow-auto p-1.5">
              <Command.Empty className="px-2 py-3 text-sm text-fg-muted">No results.</Command.Empty>
              <Command.Group heading="Go to" className="text-xs text-fg-muted [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1">
                {nav.flatMap((g) =>
                  g.items.map((i) => (
                    <Command.Item key={i.to} value={`${g.label} ${i.label}`} onSelect={() => run(() => navigate(i.to))} className={item}>
                      <i.icon size={14} aria-hidden="true" />
                      {i.label}
                      {i.plannedFor && <span className="ml-auto text-xs text-fg-muted">Planned · {i.plannedFor}</span>}
                    </Command.Item>
                  )),
                )}
              </Command.Group>
              <Command.Group heading="Actions" className="text-xs text-fg-muted [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1">
                <Command.Item
                  value="toggle theme dark light"
                  onSelect={() =>
                    run(() => {
                      setTheme(currentTheme() === "dark" ? "light" : "dark");
                      force((n) => n + 1);
                    })
                  }
                  className={item}
                >
                  {currentTheme() === "dark" ? <Sun size={14} aria-hidden="true" /> : <Moon size={14} aria-hidden="true" />}
                  Switch to {currentTheme() === "dark" ? "light" : "dark"} theme
                </Command.Item>
                <Command.Item value="sign out log out" onSelect={() => run(onLogout)} className={item}>
                  <LogOut size={14} aria-hidden="true" /> Sign out
                </Command.Item>
              </Command.Group>
            </Command.List>
          </Command>
        </RD.Content>
      </RD.Portal>
    </RD.Root>
  );
}
