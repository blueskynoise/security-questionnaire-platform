import { NavLink, Outlet } from "react-router-dom";
import { PageHeader } from "../../components/ui/Page";
import type { SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { can } from "../../lib/session";

export function SettingsLayout({ session }: { session: SessionInfo }) {
  const tabs = [
    { to: "/settings/workspace", label: "Workspace", show: can.readSettings(session) },
    { to: "/settings/branding", label: "Branding", show: can.readSettings(session) },
    { to: "/settings/people", label: "People", show: can.readPeople(session) },
    { to: "/settings/scopes", label: "Scopes", show: can.readScopes(session) },
    { to: "/settings/ai", label: "AI processing", show: can.readSettings(session) && !!session.person?.processing_access },
    { to: "/settings/audit", label: "Audit log", show: can.readAudit(session) },
    { to: "/settings/account", label: "Your account", show: true },
  ].filter((t) => t.show);
  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader title="Settings" />
      <nav aria-label="Settings sections" className="mt-4 flex gap-1 overflow-x-auto shadow-[inset_0_-1px_0_var(--sqp-border)]">
        {tabs.map((t) => (
          <NavLink
            key={t.to}
            to={t.to}
            className={({ isActive }) =>
              cn(
                "border-b-2 px-3 py-2.5 text-sm font-medium whitespace-nowrap -outline-offset-2",
                isActive ? "border-accent text-fg" : "border-transparent text-fg-muted hover:text-fg",
              )
            }
          >
            {t.label}
          </NavLink>
        ))}
      </nav>
      <div className="pt-8">
        <Outlet />
      </div>
    </div>
  );
}
