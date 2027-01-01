// Small color helpers for the branding editor. The theme itself is built by the server (sqp/branding/theme.py).

export type Rgb = [number, number, number];

/** "1fd", "#1F2D3D", "rgb(31, 45, 61)" → "#1f2d3d"; null when it isn't a color. */
export function parseColor(input: string): string | null {
  const s = input.trim().toLowerCase();
  const hex = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/.exec(s)?.[1];
  if (hex) return `#${hex.length === 3 ? [...hex].map((c) => c + c).join("") : hex}`;
  const rgb = /^(?:rgba?\()?\s*(\d{1,3})[\s,]+(\d{1,3})[\s,]+(\d{1,3})\s*\)?$/.exec(s);
  if (!rgb) return null;
  const parts = rgb.slice(1, 4).map(Number) as Rgb;
  return parts.some((n) => n > 255) ? null : toHex(parts);
}

export const toHex = (c: Rgb): string => `#${c.map((n) => Math.round(Math.min(255, Math.max(0, n))).toString(16).padStart(2, "0")).join("")}`;
export const toRgb = (hex: string): Rgb => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)) as Rgb;

function luminance(c: Rgb): number {
  const [r, g, b] = c.map((n) => {
    const v = n / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  }) as Rgb;
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a: Rgb, b: Rgb): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

/** What the `recolor-logo` style (invert, then turn the hue back) does to one color. */
function recolored([r, g, b]: Rgb): Rgb {
  const [x, y, z] = [255 - r, 255 - g, 255 - b];
  return [-0.574 * x + 1.43 * y + 0.144 * z, 0.426 * x + 0.43 * y + 0.144 * z, 0.426 * x + 1.43 * y - 0.856 * z].map((n) => Math.min(255, Math.max(0, n))) as Rgb;
}

const chroma = (c: Rgb) => Math.max(...c) - Math.min(...c);

/** The visible pixels of an image, sampled small. Empty when the browser can't read it. */
export async function samplePixels(url: string): Promise<Rgb[]> {
  const img = new Image();
  img.src = url;
  try {
    await img.decode();
  } catch {
    return [];
  }
  // An SVG without width and height has no natural size; any square works for counting colors.
  const ratio = img.naturalWidth && img.naturalHeight ? img.naturalWidth / img.naturalHeight : 1;
  const canvas = document.createElement("canvas");
  canvas.width = ratio >= 1 ? 160 : Math.max(1, Math.round(160 * ratio));
  canvas.height = ratio >= 1 ? Math.max(1, Math.round(160 / ratio)) : 160;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return [];
  ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
  const { data } = ctx.getImageData(0, 0, canvas.width, canvas.height);
  const out: Rgb[] = [];
  for (let i = 0; i < data.length; i += 4) if (data[i + 3]! > 200) out.push([data[i]!, data[i + 1]!, data[i + 2]!]);
  return out;
}

/** The main colors, most used first. Blacks, whites and grays only count when there is nothing else. */
export function mainColors(pixels: Rgb[], limit = 5): string[] {
  const groups = new Map<string, { n: number; sum: Rgb }>();
  for (const p of pixels) {
    const key = p.map((v) => v >> 4).join();
    const g = groups.get(key) ?? { n: 0, sum: [0, 0, 0] as Rgb };
    g.n++;
    p.forEach((v, i) => (g.sum[i]! += v));
    groups.set(key, g);
  }
  const ranked = [...groups.values()].sort((a, b) => b.n - a.n).map((g) => ({ share: g.n / pixels.length, rgb: g.sum.map((v) => v / g.n) as Rgb }));
  const vivid = ranked.filter((c) => c.share > 0.01 && chroma(c.rgb) > 40);
  const picked: Rgb[] = [];
  for (const c of vivid.length ? vivid : ranked.filter((c) => c.share > 0.05)) {
    if (picked.every((p) => Math.hypot(p[0] - c.rgb[0], p[1] - c.rgb[1], p[2] - c.rgb[2]) > 48)) picked.push(c.rgb);
    if (picked.length === limit) break;
  }
  return picked.map(toHex);
}

/** Whether a good part of an image, such as the company's name next to a symbol, would disappear on this background. */
export function hardToSee(pixels: Rgb[], background: string, recolor: boolean): boolean {
  if (!pixels.length) return false;
  const bg = toRgb(background);
  const visible = pixels.filter((p) => contrast(recolor ? recolored(p) : p, bg) >= 1.6).length;
  return visible / pixels.length < 0.75;
}
