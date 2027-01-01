import { ImageUp, Trash2, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Button, IconButton } from "../../../components/ui/Button";
import { Spinner } from "../../../components/ui/Feedback";
import type { Adjustment, Mark } from "../../../lib/branding";
import { cn } from "../../../lib/cn";
import { parseColor } from "../../../lib/color";

/** A color as a swatch and a hex value. Empty means "derived"; the derived color is shown in its place. */
export function ColorField({
  label,
  value,
  derived,
  derivedLabel = "Automatic",
  onChange,
}: {
  label: string;
  value: string | null;
  derived: string;
  derivedLabel?: string;
  onChange: (v: string | null) => void;
}) {
  const id = useId();
  const [text, setText] = useState(value ?? "");
  useEffect(() => setText((t) => (parseColor(t) === value ? t : (value ?? ""))), [value]);
  const invalid = text.trim() !== "" && !parseColor(text);
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <label htmlFor={id} className="text-xs font-medium text-fg">
        {label}
      </label>
      <div className={cn("flex h-9 items-center gap-2 rounded-md border bg-surface pr-1 pl-1.5 has-[input[type=text]:focus-visible]:outline-2 has-[input[type=text]:focus-visible]:outline-focus", invalid ? "border-danger" : "border-border-strong")}>
        <span className="relative h-6 w-6 shrink-0 overflow-hidden rounded-sm border border-border-strong has-focus-visible:outline-2 has-focus-visible:outline-focus" style={{ background: value ?? derived }}>
          <input type="color" aria-label={`Pick: ${label}`} value={value ?? derived} onChange={(e) => onChange(e.target.value)} className="absolute -inset-2 h-10 w-10 cursor-pointer opacity-0 disabled:cursor-not-allowed" />
        </span>
        <input
          id={id}
          type="text"
          spellCheck={false}
          autoComplete="off"
          value={text}
          placeholder={derivedLabel}
          aria-invalid={invalid || undefined}
          aria-describedby={invalid ? `${id}-e` : undefined}
          onChange={(e) => {
            setText(e.target.value);
            const c = parseColor(e.target.value);
            if (c || !e.target.value.trim()) onChange(c);
          }}
          onBlur={() => !invalid && setText(value ?? "")}
          className="min-w-0 flex-1 bg-transparent text-sm text-fg outline-none placeholder:text-fg-muted disabled:cursor-not-allowed"
        />
        {value && <IconButton label={`Clear: ${label}`} icon={<X size={14} aria-hidden="true" />} onClick={() => onChange(null)} className="h-7 w-7" />}
      </div>
      {invalid && (
        <p id={`${id}-e`} role="alert" className="text-xs text-danger">
          Enter a color such as #2f5bd7.
        </p>
      )}
    </div>
  );
}

const WHY: Record<Adjustment["role"], (mode: string) => string> = {
  brand: (m) => `would disappear into the ${m} background. Buttons use`,
  link: () => "is used as it is on buttons. It's hard to read as text, so links and icons use",
  background: (m) => `is too ${m === "light" ? "dark" : "light"} for a ${m}-mode background. The page uses`,
  surface: (m) => `is too ${m === "light" ? "dark" : "light"} for ${m}-mode panels. They use`,
  text: () => "is hard to read on these backgrounds. Text uses",
};

/** Says which requested colors were moved, where and why, instead of changing them silently. */
export function Adjustments({ mode, items }: { mode: string; items: Adjustment[] }) {
  if (!items.length) return null;
  const chip = (c: string) => (
    <span className="inline-flex items-center gap-1 align-middle whitespace-nowrap text-fg">
      <span aria-hidden="true" className="h-3 w-3 rounded-full border border-border-strong" style={{ background: c }} />
      {c}
    </span>
  );
  return (
    <ul className="flex flex-col gap-1.5">
      {items.map((a) => (
        <li key={a.role} className="text-xs text-fg-muted">
          {chip(a.requested)} {WHY[a.role](mode)} {chip(a.used)}.
        </li>
      ))}
    </ul>
  );
}

/** One image slot, shown on the background it's for. */
export function LogoSlot({
  label,
  background,
  own,
  shown,
  tall,
  busy,
  warning,
  onFile,
  onRemove,
}: {
  label: string;
  background: string;
  /** Uploaded for this slot, as opposed to borrowed from the other background. */
  own: boolean;
  shown: Mark | null;
  tall?: boolean;
  busy: boolean;
  warning?: ReactNode;
  onFile: (f: File) => void;
  onRemove: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <span className="text-xs font-medium text-fg">{label}</span>
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          const f = e.dataTransfer.files[0];
          if (f) onFile(f);
        }}
        className={cn("flex h-28 items-center justify-center rounded-lg border p-5", over ? "border-accent outline-2 outline-accent" : "border-border")}
        style={{ background }}
      >
        {shown ? (
          <img src={shown.url} alt={`${label}, current`} className={cn("max-h-full max-w-full object-contain", tall && "h-12 w-12", !own && "opacity-90", shown.recolor && "recolor-logo")} />
        ) : (
          <ImageUp size={22} aria-hidden="true" className="text-[#85898f]" />
        )}
      </div>
      <div className="flex min-h-8 items-center gap-1">
        <Button size="sm" onClick={() => input.current?.click()} aria-label={`${own ? "Replace" : "Upload"}: ${label}`} disabled={busy}>
          {busy ? <Spinner size={13} label="" /> : null}
          {own ? "Replace" : "Upload"}
        </Button>
        {own && <IconButton label={`Remove: ${label}`} icon={<Trash2 size={14} aria-hidden="true" />} onClick={onRemove} />}
        {!own && shown && <span className="text-xs text-fg-muted">Using the other one</span>}
        <input
          ref={input}
          type="file"
          tabIndex={-1}
          aria-label={`File: ${label}`}
          accept=".svg,.png,.webp,.jpg,.jpeg,image/svg+xml,image/png,image/webp,image/jpeg"
          className="sr-only"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) onFile(f);
            e.target.value = "";
          }}
        />
      </div>
      {warning && <p className="text-xs text-warning">{warning}</p>}
    </div>
  );
}
