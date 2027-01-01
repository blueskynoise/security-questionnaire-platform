import type { ReactNode } from "react";
import { DemoBanner } from "../components/layout/Banners";
import { BrandMark } from "../components/layout/BrandMark";
import type { SessionInfo } from "../lib/api";
import { useTheme } from "../lib/theme";
import { usePageTitle } from "../lib/title";

export function AuthLayout({ session, title, subtitle, children }: { session: SessionInfo; title: string; subtitle?: string; children: ReactNode }) {
  const theme = useTheme();
  usePageTitle(title);
  const b = session.branding;
  return (
    <div className="flex min-h-dvh flex-col">
      {session.environment === "demo" && <DemoBanner />}
      <main id="main" className="relative isolate flex flex-1 flex-col items-center px-4 pt-[max(3rem,12vh)] pb-12">
        {/* The brand color as a soft light behind the card; decoration only. */}
        <div aria-hidden="true" className="absolute inset-x-0 top-0 -z-10 h-[60vh] bg-[radial-gradient(ellipse_60%_100%_at_50%_0%,var(--sqp-accent-subtle),transparent)]" />
        {!session.setup_required && (
          <div className="mb-8 flex max-w-sm flex-col items-center gap-3 text-center">
            <BrandMark marks={b} company={session.workspace_name} product={b.product_name} onDark={theme === "dark"} large />
            {b.tagline && <p className="text-sm text-balance text-fg-muted">{b.tagline}</p>}
          </div>
        )}
        <div className="w-full max-w-sm rounded-xl border border-border bg-surface p-7 shadow-raised">
          <h1 className="text-lg font-semibold text-fg">{title}</h1>
          {subtitle && <p className="mt-1 text-sm text-fg-muted">{subtitle}</p>}
          <div className="mt-6">{children}</div>
        </div>
      </main>
    </div>
  );
}
