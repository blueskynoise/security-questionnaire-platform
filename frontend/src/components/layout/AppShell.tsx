import * as DM from "@radix-ui/react-dropdown-menu";
import { useQueryClient } from "@tanstack/react-query";
import { ChevronsLeft, ChevronsRight, LogOut, Moon, Search, Sun, User } from "lucide-react";
import { useCallback, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { api, type SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { SESSION_KEY } from "../../lib/session";
import { currentTheme, setTheme, type Theme } from "../../lib/theme";
import { IconButton } from "../ui/Button";
import { KeyboardHint } from "../ui/Feedback";
import { DemoBanner, ReadinessNotice } from "./Banners";
import { CommandPalette, useCommandPaletteHotkey } from "./CommandPalette";
import { visibleNav } from "./nav";

export function AppShell({ session }: { session: SessionInfo }) {
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("sqp-nav-collapsed") === "1");
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [theme, setThemeState] = useState<Theme>(currentTheme());
  const qc = useQueryClient();
  const navigate = useNavigate();
  const nav = visibleNav(session);

  const openPalette = useCallback(() => setPaletteOpen(true), []);
  useCommandPaletteHotkey(openPalette);

  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    setThemeState(next);
  };
  const logout = async () => {
    await api("/api/auth/logout", { method: "POST" }).catch(() => undefined);
    // Drop every cached response from the signed-in session, then install the server's current view.
    // (qc.clear() would detach the mounted session observer, leaving the shell rendered.)
    qc.removeQueries({ predicate: (q) => q.queryKey[0] !== SESSION_KEY[0] });
    const fresh = await api<SessionInfo>("/api/auth/session").catch(() => null);
    if (fresh) qc.setQueryData(SESSION_KEY, fresh);
    else await qc.invalidateQueries({ queryKey: SESSION_KEY });
    navigate("/");
  };
  const toggleCollapsed = () => {
    setCollapsed((c) => {
      localStorage.setItem("sqp-nav-collapsed", c ? "0" : "1");
      return !c;
    });
  };

  return (
    <div className="flex min-h-screen flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-surface focus:px-3 focus:py-2">
        Skip to content
      </a>
      {session.environment === "demo" && <DemoBanner />}
      {session.readiness_notice && <ReadinessNotice text={session.readiness_notice} />}
      <div className="flex flex-1">
        <nav aria-label="Primary" className={cn("flex shrink-0 flex-col border-r border-border bg-surface", collapsed ? "w-14" : "w-56")}>
          <div className="flex h-12 items-center justify-between border-b border-border px-3">
            {!collapsed && <span className="truncate text-sm font-semibold text-fg" title={session.workspace_name ?? ""}>{session.workspace_name}</span>}
            <IconButton
              label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              icon={collapsed ? <ChevronsRight size={16} /> : <ChevronsLeft size={16} />}
              onClick={toggleCollapsed}
            />
          </div>
          <div className="flex flex-1 flex-col gap-4 overflow-y-auto py-3">
            {nav.map((g) => (
              <div key={g.label}>
                {!collapsed && <h2 className="px-4 pb-1 text-xs font-semibold tracking-wide text-fg-muted uppercase">{g.label}</h2>}
                <ul>
                  {g.items.map((i) => (
                    <li key={i.to}>
                      <NavLink
                        to={i.to}
                        end={i.to === "/"}
                        title={collapsed ? i.label : undefined}
                        className={({ isActive }) =>
                          cn(
                            "mx-2 flex items-center gap-2.5 rounded-md px-2 py-1.5 text-sm",
                            isActive ? "bg-accent-subtle font-medium text-fg" : "text-fg-muted hover:bg-surface-sunken hover:text-fg",
                          )
                        }
                      >
                        <i.icon size={16} aria-hidden="true" className="shrink-0" />
                        {collapsed ? <span className="sr-only">{i.label}</span> : <span className="truncate">{i.label}</span>}
                        {!collapsed && i.plannedFor && <span className="ml-auto text-xs text-fg-muted">{i.plannedFor}</span>}
                      </NavLink>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </nav>
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex h-12 items-center gap-3 border-b border-border bg-surface px-4">
            <button
              type="button"
              onClick={openPalette}
              className="flex h-8 w-72 max-w-full items-center gap-2 rounded-md border border-border-strong bg-surface-sunken px-2.5 text-sm text-fg-muted hover:text-fg"
            >
              <Search size={14} aria-hidden="true" />
              <span className="flex-1 text-left">Search or jump to…</span>
              <KeyboardHint keys={["Ctrl", "K"]} />
            </button>
            <div className="ml-auto flex items-center gap-1">
              <IconButton label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"} icon={theme === "dark" ? <Sun size={16} /> : <Moon size={16} />} onClick={toggleTheme} />
              <DM.Root>
                <DM.Trigger asChild>
                  <button type="button" className="flex h-8 items-center gap-2 rounded-md px-2 text-sm text-fg hover:bg-surface-sunken" aria-label={`Account menu for ${session.person?.display_name}`}>
                    <User size={16} aria-hidden="true" />
                    <span className="hidden sm:inline">{session.person?.display_name}</span>
                  </button>
                </DM.Trigger>
                <DM.Portal>
                  <DM.Content align="end" sideOffset={4} className="z-50 min-w-48 rounded-md border border-border bg-surface-raised p-1 shadow-raised">
                    <DM.Label className="px-2 py-1 text-xs text-fg-muted">{session.person?.email}</DM.Label>
                    <DM.Item onSelect={() => navigate("/settings/account")} className="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm text-fg outline-none data-[highlighted]:bg-accent-subtle">
                      <User size={14} aria-hidden="true" /> Account
                    </DM.Item>
                    <DM.Item onSelect={logout} className="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm text-fg outline-none data-[highlighted]:bg-accent-subtle">
                      <LogOut size={14} aria-hidden="true" /> Sign out
                    </DM.Item>
                  </DM.Content>
                </DM.Portal>
              </DM.Root>
            </div>
          </header>
          <main id="main" className="flex-1 overflow-auto p-6">
            <Outlet />
          </main>
        </div>
      </div>
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} nav={nav} onLogout={logout} />
    </div>
  );
}
