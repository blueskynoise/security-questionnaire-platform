import * as RD from "@radix-ui/react-dialog";
import * as DM from "@radix-ui/react-dropdown-menu";
import { useQueryClient } from "@tanstack/react-query";
import { Check, ChevronsUpDown, LogOut, Menu, Monitor, Moon, PanelLeftClose, PanelLeftOpen, Search, Sun, User, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api, type SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { MOD_KEY } from "../../lib/platform";
import { useMedia, usePref } from "../../lib/prefs";
import { SESSION_KEY } from "../../lib/session";
import { setTheme, themeChoice, useTheme, type ThemeChoice } from "../../lib/theme";
import { DemoBanner, ReadinessNotice } from "./Banners";
import { BrandMark } from "./BrandMark";
import { CommandPalette, useCommandPaletteHotkey } from "./CommandPalette";
import { visibleNav, type NavItem } from "./nav";

const MODES = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "Match system", icon: Monitor },
] as const;

const initials = (name = "") =>
  name
    .split(/\s+/)
    .filter(Boolean)
    .map((w) => Array.from(w)[0])
    .filter((_, i, all) => i === 0 || i === all.length - 1)
    .join("")
    .toUpperCase();

const menuItem = "flex cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 text-sm text-fg outline-none data-[highlighted]:bg-accent-subtle";
const navButton = "flex items-center justify-center rounded-md text-nav-muted hover:bg-nav-hover hover:text-nav-fg";

function AccountMenu({ session, compact, onLogout }: { session: SessionInfo; compact: boolean; onLogout: () => void }) {
  const navigate = useNavigate();
  const [mode, setMode] = useState<ThemeChoice>(themeChoice);
  const name = session.person?.display_name;
  return (
    <DM.Root onOpenChange={(o) => o && setMode(themeChoice())}>
      <DM.Trigger asChild>
        <button
          type="button"
          className={cn("relative flex items-center gap-2.5 rounded-md p-1.5 text-left text-sm text-nav-fg hover:bg-nav-hover data-[state=open]:bg-nav-hover", compact ? "justify-center" : "w-full")}
        >
          <span className="sr-only">Account menu for{compact && ` ${name}`} </span>
          <span aria-hidden="true" className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-nav-border bg-nav-active text-2xs font-semibold text-nav-active-fg">
            {initials(name)}
          </span>
          {!compact && (
            <>
              <span className="min-w-0 flex-1 truncate font-medium">{name}</span>
              <ChevronsUpDown size={14} aria-hidden="true" className="shrink-0 text-nav-muted" />
            </>
          )}
        </button>
      </DM.Trigger>
      <DM.Portal>
        <DM.Content align="start" side="top" sideOffset={6} className="animate-pop z-50 min-w-56 rounded-lg border border-border bg-surface-raised p-1.5 shadow-raised">
          <DM.Label className="px-2 pt-1 pb-2">
            <span className="block text-sm font-medium text-fg">{name}</span>
            <span className="block text-xs text-fg-muted">{session.person?.email}</span>
          </DM.Label>
          {session.branding.allow_mode_switch && (
            <>
              <DM.Separator className="-mx-1.5 my-1 h-px bg-border" />
              <DM.Label className="px-2 py-1 text-2xs font-medium text-fg-muted">Appearance</DM.Label>
              <DM.RadioGroup
                value={mode}
                onValueChange={(v) => {
                  setTheme(v as ThemeChoice);
                  setMode(v as ThemeChoice);
                }}
              >
                {MODES.map((m) => (
                  <DM.RadioItem key={m.value} value={m.value} className={menuItem} onSelect={(e) => e.preventDefault()}>
                    <m.icon size={15} aria-hidden="true" className="text-fg-muted" /> {m.label}
                    <DM.ItemIndicator className="ml-auto">
                      <Check size={14} aria-hidden="true" className="text-accent" />
                    </DM.ItemIndicator>
                  </DM.RadioItem>
                ))}
              </DM.RadioGroup>
            </>
          )}
          <DM.Separator className="-mx-1.5 my-1 h-px bg-border" />
          <DM.Item onSelect={() => navigate("/settings/account")} className={menuItem}>
            <User size={15} aria-hidden="true" className="text-fg-muted" /> Your account
          </DM.Item>
          <DM.Item onSelect={onLogout} className={menuItem}>
            <LogOut size={15} aria-hidden="true" className="text-fg-muted" /> Sign out
          </DM.Item>
        </DM.Content>
      </DM.Portal>
    </DM.Root>
  );
}

function NavLinks({ items, compact }: { items: NavItem[]; compact: boolean }) {
  const { pathname } = useLocation();
  return (
    <ul className="flex flex-col gap-0.5">
      {items.map((i) => (
        <li key={i.to}>
          <NavLink
            to={i.to}
            end={i.to === "/"}
            title={compact ? i.label : undefined}
            aria-current={i.also?.some((p) => pathname.startsWith(p)) ? "page" : undefined}
            className={({ isActive }) =>
              cn(
                "flex h-9 items-center gap-3 rounded-md text-sm",
                compact ? "justify-center" : "px-2.5",
                isActive || i.also?.some((p) => pathname.startsWith(p)) ? "bg-nav-active font-medium text-nav-active-fg" : "text-nav-muted hover:bg-nav-hover hover:text-nav-fg",
              )
            }
          >
            <i.icon size={17} aria-hidden="true" className="shrink-0" />
            <span className={compact ? "sr-only" : "truncate"}>{i.label}</span>
          </NavLink>
        </li>
      ))}
    </ul>
  );
}

function Sidebar({
  session,
  compact,
  onSearch,
  onLogout,
  onToggle,
}: {
  session: SessionInfo;
  compact: boolean;
  onSearch: () => void;
  onLogout: () => void;
  onToggle?: () => void;
}) {
  const theme = useTheme();
  const nav = visibleNav(session, { built: true });
  const b = session.branding;
  return (
    <>
      <div className={cn("flex items-center gap-1 pt-4 pb-3", compact ? "flex-col px-2" : "pr-2 pl-4")}>
        <NavLink to="/" className="min-w-0 flex-1 rounded-sm">
          <BrandMark
            marks={b}
            company={session.workspace_name}
            product={b.product_name}
            onDark={b.nav_is_dark[theme]}
            onNav
            compact={compact}
          />
        </NavLink>
        {onToggle && (
          <button type="button" aria-label={compact ? "Expand sidebar" : "Collapse sidebar"} title={compact ? "Expand sidebar" : "Collapse sidebar"} onClick={onToggle} className={cn(navButton, "h-8 w-8 shrink-0", compact && "mt-2")}>
            {compact ? <PanelLeftOpen size={16} aria-hidden="true" /> : <PanelLeftClose size={16} aria-hidden="true" />}
          </button>
        )}
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-3 pt-1 pb-3">
        <button
          type="button"
          onClick={onSearch}
          title={compact ? "Search or jump to" : undefined}
          className={cn("flex h-9 shrink-0 items-center gap-3 rounded-md border border-nav-border text-sm text-nav-muted hover:bg-nav-hover hover:text-nav-fg", compact ? "justify-center" : "px-2.5")}
        >
          <Search size={15} aria-hidden="true" className="shrink-0" />
          <span className={compact ? "sr-only" : "flex-1 truncate text-left"}>Search…</span>
          {!compact && <kbd className="font-sans text-2xs">{MOD_KEY} K</kbd>}
        </button>
        <NavLinks items={nav.filter((i) => i.to !== "/settings")} compact={compact} />
        <div className="mt-auto">
          <NavLinks items={nav.filter((i) => i.to === "/settings")} compact={compact} />
        </div>
      </div>
      <div className={cn("flex border-t border-nav-border p-2", compact && "justify-center")}>
        <AccountMenu session={session} compact={compact} onLogout={onLogout} />
      </div>
    </>
  );
}

// Focus rings inside the sidebar need the color made for its background.
const navPanel = "flex flex-col border-nav-border bg-nav-bg [--sqp-focus:var(--sqp-nav-focus)]";

export function AppShell({ session }: { session: SessionInfo }) {
  const [collapsed, setCollapsed] = usePref<boolean>("nav-collapsed", false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const main = useRef<HTMLElement>(null);
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  // A questionnaire needs the width more than the sidebar does. On a laptop-sized window it gives way by
  // itself and comes back on the next page; opening it there is honoured until the page is left.
  const tight = useMedia("(max-width: 1279px)") && /^\/questionnaires\/[^/]+$/.test(pathname);
  const [keptOpen, setKeptOpen] = useState(false);
  const compact = tight ? !keptOpen : collapsed;
  const theme = useTheme();
  const b = session.branding;

  const openPalette = useCallback(() => {
    setDrawer(false);
    setPaletteOpen(true);
  }, []);
  useCommandPaletteHotkey(openPalette);

  useEffect(() => {
    setDrawer(false);
    setKeptOpen(false);
    main.current?.scrollTo?.(0, 0);
  }, [pathname]);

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
  const toggleCollapsed = () => (tight ? setKeptOpen(compact) : setCollapsed(!collapsed));
  const sidebar = { session, onSearch: openPalette, onLogout: () => void logout() };

  return (
    <div className="flex h-dvh flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-surface focus:px-3 focus:py-2">
        Skip to content
      </a>
      {session.environment === "demo" && <DemoBanner />}
      {session.readiness_notice && <ReadinessNotice text={session.readiness_notice} />}
      <div className="flex min-h-0 flex-1 max-md:flex-col">
        <nav aria-label="Primary" className={cn(navPanel, "shrink-0 border-r max-md:hidden", compact ? "w-16" : "w-60")}>
          <Sidebar {...sidebar} compact={compact} onToggle={toggleCollapsed} />
        </nav>
        {/* Narrow screens: a bar with the brand, and the same navigation in a drawer. */}
        <div className={cn(navPanel, "h-14 shrink-0 flex-row! items-center gap-2 border-b px-3 md:hidden")}>
          <RD.Root open={drawer} onOpenChange={setDrawer}>
            <RD.Trigger aria-label="Open navigation" className={cn(navButton, "h-9 w-9")}>
              <Menu size={18} aria-hidden="true" />
            </RD.Trigger>
            <RD.Portal>
              <RD.Overlay className="animate-fade fixed inset-0 z-40 bg-black/50" />
              <RD.Content className={cn(navPanel, "fixed inset-y-0 left-0 z-50 w-72 max-w-[85vw] border-r shadow-raised")}>
                <RD.Title className="sr-only">Navigation</RD.Title>
                <RD.Description className="sr-only">Pages in this workspace</RD.Description>
                <RD.Close aria-label="Close navigation" className={cn(navButton, "absolute top-3.5 right-2 h-8 w-8")}>
                  <X size={16} aria-hidden="true" />
                </RD.Close>
                <nav aria-label="Primary" className="flex min-h-0 flex-1 flex-col">
                  <Sidebar {...sidebar} compact={false} />
                </nav>
              </RD.Content>
            </RD.Portal>
          </RD.Root>
          <BrandMark marks={b} company={session.workspace_name} product={b.product_name} onDark={b.nav_is_dark[theme]} onNav />
        </div>
        <main id="main" ref={main} tabIndex={-1} className="relative min-h-0 min-w-0 flex-1 overflow-auto p-4 outline-none md:p-8">
          <Outlet />
        </main>
      </div>
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} session={session} onLogout={() => void logout()} />
    </div>
  );
}
