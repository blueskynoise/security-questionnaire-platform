// WCAG 2.2 contrast check for the design tokens in both themes (04 §2). Exits non-zero on failure.
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../src/styles/tokens.css", import.meta.url), "utf8");

function block(selector) {
  const start = css.indexOf(selector);
  if (start < 0) throw new Error(`missing ${selector}`);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  const out = {};
  for (const m of body.matchAll(/--sqp-([a-z-]+):\s*(#[0-9a-f]{6})\s*;/gi)) out[m[1]] = m[2];
  return out;
}

function luminance(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const lin = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

export function ratio(a, b) {
  const [l1, l2] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (l1 + 0.05) / (l2 + 0.05);
}

const TEXT = 4.5; // normal text
const UI = 3.0; // component boundaries, focus indicators, icons (1.4.11)
const surfaces = ["bg", "surface", "surface-raised", "surface-sunken"];
const checks = [];
for (const s of surfaces) {
  checks.push(["fg", s, TEXT], ["fg-muted", s, TEXT], ["accent", s, TEXT], ["danger", s, TEXT]);
  checks.push(["border-strong", s, UI], ["focus", s, UI]);
}
checks.push(["accent-fg", "accent", TEXT], ["accent-fg", "accent-hover", TEXT], ["accent", "accent-subtle", TEXT]);
checks.push(["fg", "accent-subtle", TEXT]);
for (const k of ["success", "warning", "danger", "info"]) {
  checks.push([k, `${k}-bg`, TEXT], [k, "surface", TEXT], ["fg", `${k}-bg`, TEXT]);
}
checks.push(["brand-fg", "brand", TEXT], ["brand-fg", "brand-hover", TEXT], ["nav-mark-fg", "nav-mark", TEXT]);
checks.push(["nav-fg", "nav-bg", TEXT], ["nav-fg", "nav-hover", TEXT], ["nav-muted", "nav-bg", TEXT], ["nav-muted", "nav-hover", TEXT]);
checks.push(["nav-active-fg", "nav-active", TEXT], ["nav-focus", "nav-bg", UI]);
checks.push(["demo-fg", "demo", TEXT]);

let failed = 0;
for (const [theme, selector] of [["light", '[data-theme="light"]'], ["dark", '[data-theme="dark"]']]) {
  const t = block(selector);
  for (const [fg, bg, min] of checks) {
    if (!t[fg] || !t[bg]) {
      console.error(`${theme}: missing token ${t[fg] ? bg : fg}`);
      failed++;
      continue;
    }
    const r = ratio(t[fg], t[bg]);
    const ok = r >= min;
    if (!ok) failed++;
    if (!ok || process.argv.includes("--verbose"))
      console.log(`${ok ? "ok  " : "FAIL"} ${theme.padEnd(5)} ${fg} on ${bg}: ${r.toFixed(2)} (min ${min})`);
  }
}
console.log(failed ? `${failed} contrast check(s) failed` : `all ${checks.length * 2} contrast checks passed`);
process.exit(failed ? 1 : 0);
