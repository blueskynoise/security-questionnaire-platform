import type { BrandingView, Mark } from "../../lib/branding";
import { cn } from "../../lib/cn";

/** The initial on the brand color, for workspaces without an uploaded symbol. */
function InitialTile({ name, onNav, className }: { name: string; onNav?: boolean; className?: string }) {
  const initial = Array.from(name).find((c) => /[\p{L}\p{N}]/u.test(c)) ?? "Q";
  return (
    <span
      aria-hidden="true"
      className={cn(
        "flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-sm font-bold select-none",
        onNav ? "bg-nav-mark text-nav-mark-fg" : "bg-brand text-brand-fg",
        className,
      )}
    >
      {initial.toUpperCase()}
    </span>
  );
}

function MarkImage({ mark, alt, className }: { mark: Mark; alt: string; className?: string }) {
  return <img src={mark.url} alt={alt} className={cn("block object-contain object-left", mark.recolor && "recolor-logo", className)} />;
}

type Marks = Pick<BrandingView, "logo" | "symbol">;

/**
 * The logo if there is one, with the product name under it (a logo usually carries only the company name). Without
 * a logo: the symbol, or an initial, next to the product or company name. `compact` shows only the symbol.
 */
export function BrandMark({
  marks,
  company,
  product,
  onDark,
  onNav,
  compact,
  large,
}: {
  marks: Marks;
  company: string | null;
  product: string | null;
  onDark: boolean;
  onNav?: boolean;
  compact?: boolean;
  large?: boolean;
}) {
  const name = product ?? company ?? "Security questionnaires";
  const side = onDark ? "on_dark" : "on_light";
  const logo = marks.logo[side];
  const symbol = marks.symbol[side];
  const tile = symbol ? (
    <MarkImage mark={symbol} alt={compact ? name : ""} className={cn("shrink-0 object-center", large ? "h-10 w-10" : "h-7 w-7")} />
  ) : (
    <InitialTile name={name} onNav={onNav} className={large ? "h-10 w-10 text-lg" : undefined} />
  );
  if (compact)
    return (
      <>
        {tile}
        {!symbol && <span className="sr-only">{name}</span>}
      </>
    );
  if (logo) {
    return (
      <span className={cn("flex min-w-0 flex-col", large ? "gap-2.5" : "gap-1.5")}>
        <MarkImage mark={logo} alt={company ?? name} className={large ? "h-9 max-w-64" : "h-6 max-w-40"} />
        {product && <span className={cn("truncate", large ? "text-sm" : "text-2xs", onNav ? "text-nav-muted" : "text-fg-muted")}>{product}</span>}
      </span>
    );
  }
  return (
    <span className="flex min-w-0 items-center gap-2.5">
      {tile}
      <span className={cn("truncate font-semibold", large ? "text-base" : "text-sm", onNav ? "text-nav-fg" : "text-fg")} title={name}>
        {name}
      </span>
    </span>
  );
}
