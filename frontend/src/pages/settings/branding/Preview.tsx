import { ClipboardList, LayoutDashboard, ListChecks, Settings } from "lucide-react";
import type { CSSProperties, ReactNode } from "react";
import { Badge } from "../../../components/ui/Badge";
import { buttonClass } from "../../../components/ui/Button";
import { ProgressBar } from "../../../components/ui/Page";
import { BrandMark } from "../../../components/layout/BrandMark";
import { pickMark, type AssetField, type Branding, type BrandingView, type Mode, type Preview } from "../../../lib/branding";
import { cn } from "../../../lib/cn";

/**
 * A page drawn with the edited theme, next to the real page that keeps the saved one. It uses the same classes as
 * the app; only the variables under them differ. Nothing in it can be used, so it's hidden from assistive technology.
 */
function Themed({ mode, preview, fontFamily, label, children }: { mode: Mode; preview: Preview; fontFamily?: string; label: string; children: ReactNode }) {
  const style: Record<string, string> = { ...preview.shape };
  for (const [k, v] of Object.entries(preview.modes[mode].tokens)) style[`--sqp-${k}`] = v;
  if (fontFamily) style["--font-sans"] = `"${fontFamily}", ${preview.shape["--font-sans"]}`;
  return (
    <figure className="min-w-0 max-md:w-[86%] max-md:shrink-0">
      <figcaption className="mb-1.5 text-xs font-medium text-fg-muted">{label}</figcaption>
      <div aria-hidden="true" data-theme={mode} style={style as CSSProperties} className="overflow-hidden rounded-lg border border-border bg-bg font-sans text-fg select-none">
        {children}
      </div>
    </figure>
  );
}

const ROWS = [
  { name: "Vendor risk review", left: "Due tomorrow", tone: "warning", value: 46, total: 60 },
  { name: "Annual security assessment", left: "Due in 9 days", tone: "neutral", value: 12, total: 88 },
] as const;

function AppScreen({ marks, company, product, navIsDark }: Marks & { navIsDark: boolean }) {
  const item = "flex h-7 items-center gap-2 rounded-md px-2 text-2xs whitespace-nowrap [&>svg]:shrink-0";
  return (
    <div className="flex h-64">
      <div className="flex w-40 shrink-0 max-sm:w-36 flex-col gap-3 border-r border-nav-border bg-nav-bg p-2.5">
        <BrandMark marks={marks} company={company} product={product} onDark={navIsDark} onNav />
        <div className="flex flex-col gap-0.5">
          <span className={cn(item, "bg-nav-active font-medium text-nav-active-fg")}>
            <LayoutDashboard size={13} /> Overview
          </span>
          <span className={cn(item, "text-nav-muted")}>
            <ClipboardList size={13} /> Questionnaires
          </span>
          <span className={cn(item, "text-nav-muted")}>
            <ListChecks size={13} /> Review queue
          </span>
        </div>
        <span className={cn(item, "mt-auto text-nav-muted")}>
          <Settings size={13} /> Settings
        </span>
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-3 p-4">
        <div className="flex items-center justify-between gap-2">
          <span className="text-base font-semibold">Overview</span>
          <span className={buttonClass("primary", "sm", "h-7 px-2.5 text-2xs")}>Import</span>
        </div>
        <div className="rounded-lg border border-border bg-surface shadow-card">
          {ROWS.map((r) => (
            <div key={r.name} className="flex flex-col gap-1.5 border-b border-border px-3 py-2.5 last:border-0">
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-xs font-medium">{r.name}</span>
                {r.tone === "neutral" ? <span className="text-2xs whitespace-nowrap text-fg-muted">{r.left}</span> : <Badge tone={r.tone}>{r.left}</Badge>}
              </div>
              <ProgressBar value={r.value} total={r.total} />
            </div>
          ))}
        </div>
        <div className="mt-auto flex items-center gap-2">
          <span className={buttonClass("secondary", "sm", "h-7 px-2.5 text-2xs")}>Export</span>
          <Badge tone="success">Approved</Badge>
          <span className="ml-auto text-2xs font-medium whitespace-nowrap text-accent underline">View all</span>
        </div>
      </div>
    </div>
  );
}

function SignInScreen({ marks, company, product, tagline, mode }: Marks & { tagline: string | null; mode: Mode }) {
  const field = (name: string) => (
    <span className="flex flex-col gap-1">
      <span className="text-2xs font-medium">{name}</span>
      <span className="h-7 rounded-md border border-border-strong bg-surface" />
    </span>
  );
  return (
    <div className="relative isolate flex min-h-80 flex-col items-center px-6 py-7">
      <div className="absolute inset-x-0 top-0 -z-10 h-44 bg-[radial-gradient(ellipse_70%_100%_at_50%_0%,var(--sqp-accent-subtle),transparent)]" />
      <BrandMark marks={marks} company={company} product={product} onDark={mode === "dark"} large />
      {tagline && <p className="mt-2 max-w-60 text-center text-xs text-balance text-fg-muted">{tagline}</p>}
      <div className="mt-5 flex w-56 flex-col gap-3 rounded-xl border border-border bg-surface p-4 shadow-raised">
        <span className="text-sm font-semibold">Sign in</span>
        {field("Email")}
        {field("Password")}
        <span className={buttonClass("primary", "sm")}>Sign in</span>
      </div>
    </div>
  );
}

interface Marks {
  marks: Pick<BrandingView, "logo" | "symbol">;
  company: string | null;
  product: string | null;
}

export function BrandingPreview({
  screen,
  branding: b,
  preview,
  company,
  fontFamily,
  url,
}: {
  screen: "app" | "sign-in";
  branding: Branding;
  preview: Preview;
  company: string | null;
  fontFamily?: string;
  url: (f: AssetField) => string | undefined;
}) {
  const both = (kind: "logo" | "symbol") => ({ on_light: pickMark(kind, false, b, url), on_dark: pickMark(kind, true, b, url) });
  const shared: Marks = { marks: { logo: both("logo"), symbol: both("symbol") }, company, product: b.product_name?.trim() || null };
  const modes: Mode[] = b.allow_mode_switch || b.default_mode === "system" ? ["light", "dark"] : [b.default_mode];
  return (
    <div role="group" aria-label="Preview" tabIndex={0} className="flex gap-4 rounded-lg max-md:overflow-x-auto md:grid md:grid-cols-1 md:max-xl:grid-cols-2">
      {modes.map((mode) => (
        <Themed key={mode} mode={mode} preview={preview} fontFamily={fontFamily} label={mode === "light" ? "Light mode" : "Dark mode"}>
          {screen === "app" ? <AppScreen {...shared} navIsDark={preview.modes[mode].nav_is_dark} /> : <SignInScreen {...shared} tagline={b.tagline} mode={mode} />}
        </Themed>
      ))}
    </div>
  );
}
