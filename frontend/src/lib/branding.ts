import { api } from "./api";

export interface Mark {
  url: string;
  recolor: boolean;
}
type Marks = { on_light: Mark | null; on_dark: Mark | null };

/** Public part of the branding, delivered with the session so the sign-in page has it too. */
export interface BrandingView {
  product_name: string | null;
  tagline: string | null;
  default_mode: "system" | "light" | "dark";
  allow_mode_switch: boolean;
  nav_is_dark: { light: boolean; dark: boolean };
  logo: Marks;
  symbol: Marks;
}

export interface ModeBranding {
  brand: string | null;
  background: string | null;
  surface: string | null;
  text: string | null;
}
export type Mode = "light" | "dark";
export type AssetField = "logo_light" | "logo_dark" | "symbol_light" | "symbol_dark" | "font_file";

export interface Branding {
  product_name: string | null;
  tagline: string | null;
  light: ModeBranding;
  dark: ModeBranding;
  navigation: "panel" | "dark" | "brand";
  corners: "square" | "subtle" | "default" | "round";
  font: string;
  font_file: string | null;
  default_mode: "system" | "light" | "dark";
  allow_mode_switch: boolean;
  logo_light: string | null;
  logo_dark: string | null;
  symbol_light: string | null;
  symbol_dark: string | null;
  recolor_missing: boolean;
}

export interface Adjustment {
  role: "brand" | "link" | "background" | "surface" | "text";
  requested: string;
  used: string;
}
export interface Preview {
  /** Corners and typeface, as CSS variables. */
  shape: Record<string, string>;
  modes: Record<Mode, { tokens: Record<string, string>; nav_is_dark: boolean; adjustments: Adjustment[] }>;
}

export interface BrandAsset {
  id: string;
  filename: string | null;
  media_type: string;
  size_bytes: number;
  url: string;
}
export interface BrandingEditor {
  branding: Branding;
  assets: Partial<Record<AssetField, BrandAsset>>;
  preview: Preview;
}

export const brandingApi = {
  get: () => api<BrandingEditor>("/api/branding"),
  preview: (body: Branding, signal?: AbortSignal) => api<Preview>("/api/branding/preview", { method: "POST", body, signal }),
  save: (body: Branding) => api<BrandingEditor>("/api/branding", { method: "PUT", body }),
  upload: (file: File, kind: "image" | "font") =>
    api<BrandAsset>(`/api/branding/assets?kind=${kind}&filename=${encodeURIComponent(file.name.slice(0, 300))}`, { method: "POST", raw: file }),
};

export const DEFAULT_BRANDING: Branding = {
  product_name: null,
  tagline: null,
  light: { brand: null, background: null, surface: null, text: null },
  dark: { brand: null, background: null, surface: null, text: null },
  navigation: "panel",
  corners: "default",
  font: "inter",
  font_file: null,
  default_mode: "system",
  allow_mode_switch: true,
  logo_light: null,
  logo_dark: null,
  symbol_light: null,
  symbol_dark: null,
  recolor_missing: false,
};

/** The same choice the API makes: the version made for this background, else the other one, recolored if asked. */
export function pickMark(kind: "logo" | "symbol", onDark: boolean, b: Branding, url: (field: AssetField) => string | undefined): Mark | null {
  const own = url(`${kind}_${onDark ? "dark" : "light"}`);
  if (own) return { url: own, recolor: false };
  const other = url(`${kind}_${onDark ? "light" : "dark"}`);
  return other ? { url: other, recolor: b.recolor_missing } : null;
}
