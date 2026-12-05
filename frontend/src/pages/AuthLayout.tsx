import type { ReactNode } from "react";
import { DemoBanner } from "../components/layout/Banners";

export function AuthLayout({ title, subtitle, demo, children }: { title: string; subtitle?: string; demo?: boolean; children: ReactNode }) {
  return (
    <div className="flex min-h-screen flex-col">
      {demo && <DemoBanner />}
      <main id="main" className="flex flex-1 items-start justify-center px-4 pt-[10vh]">
        <div className="w-full max-w-sm rounded-lg border border-border bg-surface p-6 shadow-raised">
          <h1 className="text-xl font-semibold text-fg">{title}</h1>
          {subtitle && <p className="mt-1 text-sm text-fg-muted">{subtitle}</p>}
          <div className="mt-5">{children}</div>
        </div>
      </main>
    </div>
  );
}
