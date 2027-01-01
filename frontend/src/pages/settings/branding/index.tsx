import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useBlocker } from "react-router-dom";
import { Button } from "../../../components/ui/Button";
import { Alert, ErrorState, LoadingBlock, PermissionDenied } from "../../../components/ui/Feedback";
import { Checkbox, Field, Input } from "../../../components/ui/Form";
import { Dialog } from "../../../components/ui/Overlay";
import { Segmented } from "../../../components/ui/Page";
import { useToast } from "../../../components/ui/Toast";
import { type SessionInfo } from "../../../lib/api";
import { brandingApi, DEFAULT_BRANDING, pickMark, type AssetField, type Branding, type BrandingEditor, type Mode, type ModeBranding } from "../../../lib/branding";
import { cn } from "../../../lib/cn";
import { hardToSee, mainColors, samplePixels, type Rgb } from "../../../lib/color";
import { can, SESSION_KEY } from "../../../lib/session";
import { reloadBranding } from "../../../lib/theme";
import { Adjustments, ColorField, LogoSlot } from "./fields";
import { BrandingPreview } from "./Preview";

const BRANDING_KEY = ["branding"] as const;
const UPLOADED_FONT = "Uploaded Font Preview";

const FONTS: { id: string; label: string; family: string }[] = [
  { id: "inter", label: "Inter", family: "Inter Variable" },
  { id: "geist", label: "Geist", family: "Geist Variable" },
  { id: "ibm-plex-sans", label: "IBM Plex Sans", family: "IBM Plex Sans Variable" },
  { id: "public-sans", label: "Public Sans", family: "Public Sans Variable" },
  { id: "dm-sans", label: "DM Sans", family: "DM Sans Variable" },
  { id: "manrope", label: "Manrope", family: "Manrope Variable" },
  { id: "source-sans-3", label: "Source Sans", family: "Source Sans 3 Variable" },
  { id: "system", label: "System font", family: "system-ui" },
];

const readAsDataUrl = (f: File) =>
  new Promise<string>((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result as string);
    r.onerror = () => reject(r.error ?? new Error("The file couldn't be read."));
    r.readAsDataURL(f);
  });

function Section({ id, title, description, children }: { id: string; title: string; description?: ReactNode; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="border-t border-border pt-7 pb-8 first-of-type:border-t-0 first-of-type:pt-0">
      <h2 id={id} className="text-base font-semibold text-fg">
        {title}
      </h2>
      {description && <p className="mt-0.5 max-w-xl text-sm text-fg-muted">{description}</p>}
      <div className="mt-5 flex flex-col gap-5">{children}</div>
    </section>
  );
}

export function BrandingSettingsPage({ session }: { session: SessionInfo }) {
  const q = useQuery({ queryKey: BRANDING_KEY, queryFn: brandingApi.get, enabled: can.readSettings(session), refetchOnMount: "always" });
  if (!can.readSettings(session)) return <PermissionDenied what="branding" />;
  if (q.error) return <ErrorState title="Couldn't load the branding" error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <LoadingBlock label="Loading branding" rows={6} />;
  return <Editor saved={q.data} session={session} />;
}

function Editor({ saved, session }: { saved: BrandingEditor; session: SessionInfo }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [b, setB] = useState<Branding>(saved.branding);
  const [screen, setScreen] = useState<"app" | "sign-in">("app");
  // Uploads aren't public until they're saved, so until then the editor shows its own copy of the file.
  const [local, setLocal] = useState<Record<string, string>>({});
  const [fontName, setFontName] = useState(saved.assets.font_file?.filename ?? null);
  const [localFont, setLocalFont] = useState(false);
  const [busy, setBusy] = useState<AssetField | null>(null);
  const [uploadError, setUploadError] = useState<{ field: AssetField; message: string } | null>(null);
  const fontInput = useRef<HTMLInputElement>(null);
  const readOnly = !can.manageSettings(session);

  const dirty = JSON.stringify(b) !== JSON.stringify(saved.branding);
  const set = (patch: Partial<Branding>) => setB((x) => ({ ...x, ...patch }));
  const setColor = (mode: Mode, key: keyof ModeBranding) => (v: string | null) => setB((x) => ({ ...x, [mode]: { ...x[mode], [key]: v } }));

  // The server builds the theme (one engine for the preview and the real thing); dragging in the color picker
  // settles for a moment first.
  const themed = useMemo(
    () => JSON.stringify({ light: b.light, dark: b.dark, navigation: b.navigation, corners: b.corners, font: b.font, font_file: b.font_file }),
    [b.light, b.dark, b.navigation, b.corners, b.font, b.font_file],
  );
  const [settled, setSettled] = useState(themed);
  useEffect(() => {
    const t = setTimeout(() => setSettled(themed), 80);
    return () => clearTimeout(t);
  }, [themed]);
  const live = useQuery({
    queryKey: [...BRANDING_KEY, "preview", settled],
    queryFn: ({ signal }) => brandingApi.preview({ ...DEFAULT_BRANDING, ...JSON.parse(settled) }, signal),
    enabled: dirty && !readOnly,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  });
  const preview = (dirty && live.data) || saved.preview;

  const url = (f: AssetField) => {
    const id = b[f];
    return id ? (local[id] ?? saved.assets[f]?.url ?? Object.values(saved.assets).find((a) => a?.id === id)?.url) : undefined;
  };

  // Colors found in the logo, and whether each image can be seen on the backgrounds it lands on.
  const sources = [...new Set((["logo_light", "logo_dark", "symbol_light", "symbol_dark"] as const).map(url).filter((u): u is string => !!u))];
  const [pixels, setPixels] = useState<Record<string, Rgb[]>>({});
  const sourceKey = sources.join("|");
  useEffect(() => {
    let current = true;
    for (const s of sources) if (!pixels[s]) void samplePixels(s).then((px) => current && setPixels((x) => ({ ...x, [s]: px })));
    return () => {
      current = false;
    };
  }, [sourceKey]);
  const suggested = useMemo(() => mainColors(sources.flatMap((s) => pixels[s] ?? [])), [sourceKey, pixels]);

  const upload = async (field: AssetField, file: File) => {
    setBusy(field);
    setUploadError(null);
    try {
      const font = field === "font_file";
      const asset = await brandingApi.upload(file, font ? "font" : "image");
      if (font) {
        document.fonts.add(await new FontFace(UPLOADED_FONT, await file.arrayBuffer(), { weight: "100 900" }).load());
        setFontName(file.name);
        setLocalFont(true);
        set({ font_file: asset.id, font: "custom" });
      } else {
        // The browser needs the type the server detected, whatever the file was called.
        const shown = await readAsDataUrl(new File([file], file.name, { type: asset.media_type }));
        setLocal((x) => ({ ...x, [asset.id]: shown }));
        set({ [field]: asset.id });
      }
    } catch (e) {
      setUploadError({ field, message: e instanceof Error ? e.message : "The upload failed." });
    } finally {
      setBusy(null);
    }
  };

  const save = useMutation({
    mutationFn: () => brandingApi.save(b),
    onSuccess: async (d) => {
      qc.setQueryData(BRANDING_KEY, d);
      setB(d.branding);
      await Promise.all([reloadBranding(), qc.invalidateQueries({ queryKey: SESSION_KEY })]);
      toast("Branding saved. Everyone sees it from their next page load.");
    },
  });
  const discard = () => {
    setB(saved.branding);
    setUploadError(null);
    setFontName(saved.assets.font_file?.filename ?? null);
    save.reset();
  };

  const blocker = useBlocker(dirty && !readOnly);
  useEffect(() => {
    if (!dirty || readOnly) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty, readOnly]);

  const slot = (kind: "logo" | "symbol", mode: Mode) => {
    const field: AssetField = `${kind}_${mode}`;
    const shown = pickMark(kind, mode === "dark", b, url);
    const t = preview.modes[mode].tokens;
    const lostOn = (bg: string) => !!shown && hardToSee(pixels[shown.url] ?? [], bg, shown.recolor);
    // The sign-in page shows it on the page background; the sidebar may be a brand-colored background of its own.
    const sidebars = (["light", "dark"] as const).filter((m) => preview.modes[m].nav_is_dark === (mode === "dark"));
    const warning = lostOn(t.bg!)
      ? `Hard to see here. Upload a version made for this background${b[field] || b.recolor_missing ? "" : ", or recolor it below"}.`
      : sidebars.some((m) => lostOn(preview.modes[m].tokens["nav-bg"]!))
        ? "Partly disappears into the sidebar. Use a one-color version, or another sidebar style."
        : undefined;
    return (
      <LogoSlot
        label={`${kind === "logo" ? "Logo" : "Symbol"} on ${mode} backgrounds`}
        background={t.bg!}
        own={!!b[field]}
        shown={shown}
        tall={kind === "symbol"}
        busy={busy === field}
        warning={
          uploadError?.field === field ? (
            <span role="alert" className="text-danger">
              {uploadError.message}
            </span>
          ) : (
            warning
          )
        }
        onFile={(f) => void upload(field, f)}
        onRemove={() => set({ [field]: null })}
      />
    );
  };
  const onlyOne = (["logo", "symbol"] as const).some((k) => !!b[`${k}_light`] !== !!b[`${k}_dark`]);

  const colors = (mode: Mode) => {
    const t = preview.modes[mode].tokens;
    const own = b[mode];
    const name = mode === "light" ? "Light" : "Dark";
    return (
      <div className="flex min-w-0 flex-col gap-4">
        <ColorField
          label={`${name} mode brand color`}
          value={own.brand}
          derived={t.brand!}
          derivedLabel={mode === "dark" && b.light.brand ? "Same as light" : "Default"}
          onChange={setColor(mode, "brand")}
        />
        <Adjustments mode={mode} items={preview.modes[mode].adjustments.filter((a) => a.role === "brand" || a.role === "link")} />
      </div>
    );
  };
  const neutrals = (mode: Mode) => {
    const t = preview.modes[mode].tokens;
    const name = mode === "light" ? "Light" : "Dark";
    return (
      <div className="flex min-w-0 flex-col gap-4">
        <ColorField label={`${name} mode background`} value={b[mode].background} derived={t.bg!} onChange={setColor(mode, "background")} />
        <ColorField label={`${name} mode panels`} value={b[mode].surface} derived={t.surface!} onChange={setColor(mode, "surface")} />
        <ColorField label={`${name} mode text`} value={b[mode].text} derived={t.fg!} onChange={setColor(mode, "text")} />
        <Adjustments mode={mode} items={preview.modes[mode].adjustments.filter((a) => a.role !== "brand" && a.role !== "link")} />
      </div>
    );
  };
  const customNeutrals = (["light", "dark"] as const).some((m) => b[m].background || b[m].surface || b[m].text);
  const unbranded = JSON.stringify(b) === JSON.stringify({ ...DEFAULT_BRANDING });

  return (
    <div className="grid grid-cols-1 items-start gap-x-12 gap-y-8 xl:grid-cols-[minmax(0,1fr)_27rem]">
      <div className="min-w-0 xl:sticky xl:top-0 xl:order-2">
        <div className="mb-3 flex items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-fg">Preview</h2>
          <Segmented
            label="Previewed page"
            name="screen"
            value={screen}
            options={[
              { value: "app", label: "App" },
              { value: "sign-in", label: "Sign-in" },
            ]}
            onChange={setScreen}
          />
        </div>
        <BrandingPreview screen={screen} branding={b} preview={preview} company={session.workspace_name} fontFamily={b.font === "custom" && localFont ? UPLOADED_FONT : undefined} url={url} />
        <Link to="/settings/components" className="mt-3 inline-block rounded-sm text-xs text-fg-muted underline hover:text-fg">
          See every component with the saved branding
        </Link>
        {live.error && <p className="mt-2 text-xs text-danger">The preview couldn't be updated: {live.error.message}</p>}
      </div>

      <form
        className="min-w-0"
        onSubmit={(e) => {
          e.preventDefault();
          if (dirty) save.mutate();
        }}
      >
        <fieldset disabled={readOnly} className="min-w-0">
          <legend className="sr-only">Branding</legend>
          {readOnly && (
            <div className="mb-6">
              <Alert tone="info">Administrators can change the branding.</Alert>
            </div>
          )}
          <Section id="b-logo" title="Logo" description="The logo is the full version with your company's name. The symbol is the small square one, used when the sidebar is collapsed and in the browser tab. SVG works best.">
            <div className="grid grid-cols-1 gap-x-5 gap-y-6 sm:grid-cols-2">
              {slot("logo", "light")}
              {slot("logo", "dark")}
              {slot("symbol", "light")}
              {slot("symbol", "dark")}
            </div>
            {onlyOne && (
              <Checkbox
                label="Recolor for the other background"
                description="Turns dark parts light and the other way round, and keeps the hue. Good for one-color logos."
                checked={b.recolor_missing}
                onChange={(e) => set({ recolor_missing: e.target.checked })}
              />
            )}
          </Section>

          <Section id="b-color" title="Color" description="One brand color is enough. Buttons show it exactly; everything else is derived from it and stays readable in both modes.">
            {suggested.length > 0 && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-fg-muted">From your logo</span>
                {suggested.map((c) => (
                  <button
                    key={c}
                    type="button"
                    aria-pressed={b.light.brand === c}
                    onClick={() => setColor("light", "brand")(c)}
                    className={cn("inline-flex h-7 items-center gap-1.5 rounded-full border bg-surface pr-2.5 pl-1.5 text-xs text-fg enabled:hover:bg-surface-sunken", b.light.brand === c ? "border-accent" : "border-border")}
                  >
                    <span aria-hidden="true" className="h-4 w-4 rounded-full border border-border" style={{ background: c }} /> {c}
                  </button>
                ))}
              </div>
            )}
            <div className="grid gap-5 sm:grid-cols-2">
              {colors("light")}
              {colors("dark")}
            </div>
            <details className="group" open={customNeutrals || undefined}>
              <summary className="inline-block rounded-sm text-sm font-medium text-accent hover:underline">Backgrounds and text</summary>
              <div className="mt-4 grid gap-5 sm:grid-cols-2">
                {neutrals("light")}
                {neutrals("dark")}
              </div>
            </details>
            <div className="flex flex-col gap-2">
              <span className="text-xs font-medium text-fg">Sidebar</span>
              <div>
                <Segmented
                  label="Sidebar"
                  name="navigation"
                  value={b.navigation}
                  disabled={readOnly}
                  options={[
                    { value: "panel", label: "Like the page" },
                    { value: "dark", label: "Always dark" },
                    { value: "brand", label: "Brand color" },
                  ]}
                  onChange={(navigation) => set({ navigation })}
                />
              </div>
            </div>
          </Section>

          <Section id="b-type" title="Typeface and corners">
            <div role="radiogroup" aria-label="Typeface" className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {[...FONTS, ...(b.font_file ? [{ id: "custom", label: fontName ?? "Your font", family: localFont ? UPLOADED_FONT : "Workspace Font" }] : [])].map((f) => (
                <label
                  key={f.id}
                  className={cn(
                    "relative flex items-center gap-3 rounded-md border px-3 py-2.5 has-focus-visible:outline-2 has-focus-visible:outline-focus",
                    b.font === f.id ? "border-accent bg-accent-subtle" : "border-border bg-surface hover:border-border-strong",
                  )}
                >
                  <input type="radio" name="font" value={f.id} checked={b.font === f.id} onChange={() => set({ font: f.id })} className="sr-only" />
                  <span aria-hidden="true" className="text-lg font-semibold text-fg" style={{ fontFamily: `"${f.family}", sans-serif` }}>
                    Ag
                  </span>
                  <span className="min-w-0 truncate text-xs text-fg">{f.label}</span>
                </label>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <Button size="sm" onClick={() => fontInput.current?.click()} loading={busy === "font_file"}>
                {b.font_file ? "Replace your font" : "Upload your own font"}
              </Button>
              <span className="text-xs text-fg-muted">One WOFF2 file, ideally a variable font. Check that its license allows web use.</span>
              <input
                ref={fontInput}
                type="file"
                tabIndex={-1}
                aria-label="Font file"
                accept=".woff2,font/woff2"
                className="sr-only"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void upload("font_file", f);
                  e.target.value = "";
                }}
              />
              {uploadError?.field === "font_file" && (
                <p role="alert" className="basis-full text-xs text-danger">
                  {uploadError.message}
                </p>
              )}
            </div>
            <div className="flex flex-col gap-2">
              <span className="text-xs font-medium text-fg">Corners</span>
              <div>
                <Segmented
                  label="Corners"
                  name="corners"
                  value={b.corners}
                  disabled={readOnly}
                  options={(
                    [
                      ["square", "Square", 0],
                      ["subtle", "Slight", 3],
                      ["default", "Medium", 6],
                      ["round", "Round", 11],
                    ] as const
                  ).map(([value, text, r]) => ({
                    value,
                    label: (
                      <>
                        <span aria-hidden="true" className="h-3 w-3 border-t-2 border-l-2 border-current" style={{ borderTopLeftRadius: r }} /> {text}
                      </>
                    ),
                  }))}
                  onChange={(corners) => set({ corners })}
                />
              </div>
            </div>
          </Section>

          <Section id="b-name" title="Name">
            <Field label="Product name" hint={`What people call this tool. Empty: ${session.workspace_name ?? "the workspace name"}.`}>
              <Input value={b.product_name ?? ""} maxLength={60} placeholder="e.g. Trust desk" onChange={(e) => set({ product_name: e.target.value || null })} className="max-w-md" />
            </Field>
            <Field label="Sign-in message" hint="One line under the logo on the sign-in page. Anyone who can open that page can read it.">
              <Input value={b.tagline ?? ""} maxLength={160} onChange={(e) => set({ tagline: e.target.value || null })} className="max-w-md" />
            </Field>
          </Section>

          <Section id="b-mode" title="Light and dark mode">
            <div className="flex flex-col gap-2">
              <span className="text-xs font-medium text-fg">Mode for people who haven't chosen one</span>
              <div>
                <Segmented
                  label="Default mode"
                  name="default_mode"
                  value={b.default_mode}
                  disabled={readOnly}
                  options={[
                    { value: "system", label: "Match their system" },
                    { value: "light", label: "Light" },
                    { value: "dark", label: "Dark" },
                  ]}
                  onChange={(default_mode) => set({ default_mode })}
                />
              </div>
            </div>
            <Checkbox
              label="Let people switch"
              description={b.allow_mode_switch ? "Each person can pick light, dark or their system's setting." : "Everyone gets the mode above, whatever they picked before."}
              checked={b.allow_mode_switch}
              onChange={(e) => set({ allow_mode_switch: e.target.checked })}
            />
          </Section>
        </fieldset>

        {save.error && <ErrorState title="The branding wasn't saved" error={save.error} saved="nothing" />}
        {!readOnly && (
          <div className="sticky -bottom-4 z-10 -mx-1 -mb-4 flex flex-wrap items-center gap-2 border-t border-border bg-bg px-1 py-4 md:-bottom-8 md:-mb-8">
            <Button type="submit" variant="primary" disabled={!dirty || !!busy} loading={save.isPending}>
              Save branding
            </Button>
            {dirty && (
              <Button variant="ghost" onClick={discard} disabled={save.isPending}>
                Discard changes
              </Button>
            )}
            <span className="flex-1" />
            {!unbranded && (
              <Button variant="ghost" icon={<RotateCcw size={14} aria-hidden="true" />} onClick={() => setB({ ...DEFAULT_BRANDING })}>
                Start from the default
              </Button>
            )}
          </div>
        )}
      </form>

      <Dialog
        open={blocker.state === "blocked"}
        onOpenChange={(o) => !o && blocker.reset?.()}
        title="Leave without saving?"
        description="Your branding changes aren't saved yet. Leaving discards them."
        footer={
          <>
            <Button onClick={() => blocker.reset?.()}>Keep editing</Button>
            <Button variant="danger" onClick={() => blocker.proceed?.()}>
              Leave and discard
            </Button>
          </>
        }
      >
        {null}
      </Dialog>
    </div>
  );
}
