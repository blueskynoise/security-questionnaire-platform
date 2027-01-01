"""Turns a few brand choices into a complete set of design tokens for light and dark mode.

Brand colors are rarely usable as they are: a vivid cyan or yellow is unreadable as link text on white, and
white text on it fails as a button. So one brand color becomes two roles:

- `brand`   the exact color, used as a fill (buttons, the workspace mark), with the ink that reads best on it;
- `accent`  the same hue, moved only as far as needed to be readable as text, icons and focus rings.

Every pair in `REQUIRED` meets WCAG 2.2 AA for any input (property-tested). Whatever had to move is reported,
so the settings page can say so instead of silently changing a company's color. Status colors stay semantic
and are never branded: a red brand must not make everything look like an error.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from sqp.branding.color import contrast, luminance, mix, oklch, readable, to_oklch

Mode = Literal["light", "dark"]
Navigation = Literal["panel", "dark", "brand"]
Tokens = dict[str, str]

TEXT, UI = 4.5, 3.0

# The neutral default look. frontend/src/styles/tokens.css carries the same values (a test compares them), so
# an unbranded workspace, or one whose theme can't be loaded, still renders correctly.
DEFAULT: dict[Mode, Tokens] = {
    "light": {
        "bg": "#f7f8fa",
        "surface": "#ffffff",
        "surface-raised": "#ffffff",
        "surface-sunken": "#f0f2f5",
        "border": "#e1e4ea",
        "border-strong": "#848a95",
        "fg": "#16191f",
        "fg-muted": "#596070",
        "brand": "#2f5bd7",
        "success": "#1b6e40",
        "success-bg": "#e7f5ed",
        "warning": "#7f5200",
        "warning-bg": "#fdf3dc",
        "danger": "#b3261e",
        "danger-bg": "#fdeeec",
        "info": "#1d5a9e",
        "info-bg": "#e8f1fb",
    },
    "dark": {
        "bg": "#0e1014",
        "surface": "#15181d",
        "surface-raised": "#1c2026",
        "surface-sunken": "#0a0c0f",
        "border": "#282d35",
        "border-strong": "#6f7683",
        "fg": "#eceef2",
        "fg-muted": "#a2a9b6",
        "brand": "#7ea4ff",
        "success": "#63c98f",
        "success-bg": "#12291d",
        "warning": "#e5b553",
        "warning-bg": "#2c2210",
        "danger": "#ff8f85",
        "danger-bg": "#3a1714",
        "info": "#82b9ff",
        "info-bg": "#10233b",
    },
}
SURFACES = ("bg", "surface", "surface-raised", "surface-sunken")
STATUSES = ("success", "warning", "danger", "info")

# (foreground token, background token, minimum ratio): the contract for every generated theme.
REQUIRED: list[tuple[str, str, float]] = [
    *((fg, s, TEXT) for s in SURFACES for fg in ("fg", "fg-muted", "accent")),
    *((fg, s, UI) for s in SURFACES for fg in ("border-strong", "focus")),
    *((fg, "accent-subtle", TEXT) for fg in ("fg", "fg-muted", "accent")),
    *((s, bg, TEXT) for s in STATUSES for bg in (*SURFACES, f"{s}-bg")),
    *(("fg", f"{s}-bg", TEXT) for s in STATUSES),
    ("accent-fg", "accent", TEXT),
    ("accent-fg", "accent-hover", TEXT),
    ("brand-fg", "brand", TEXT),
    ("brand-fg", "brand-hover", TEXT),
    *(
        (fg, bg, TEXT)
        for fg, bg in (
            ("nav-fg", "nav-bg"),
            ("nav-fg", "nav-hover"),
            ("nav-muted", "nav-bg"),
            ("nav-muted", "nav-hover"),
            ("nav-active-fg", "nav-active"),
            ("nav-mark-fg", "nav-mark"),
        )
    ),
    ("nav-focus", "nav-bg", UI),
]


@dataclass(frozen=True)
class ModeColors:
    """What a company may set per mode. Everything is optional; None means derived."""

    brand: str | None = None
    background: str | None = None
    surface: str | None = None
    text: str | None = None


@dataclass(frozen=True)
class Adjustment:
    """A requested color that could not be used exactly as given, and where."""

    role: Literal["brand", "link", "background", "surface", "text"]
    requested: str
    used: str


@dataclass(frozen=True)
class Theme:
    tokens: Tokens
    nav_is_dark: bool  # which logo version the sidebar needs
    adjustments: list[Adjustment] = field(default_factory=list)


def _ink(fill: str) -> str:
    """Text color for a fill: white or near-black when they pass, pure black when only that does."""
    for candidate in ("#ffffff", "#0b0d12"):
        if contrast(candidate, fill) >= TEXT:
            return candidate
    return "#000000" if contrast("#000000", fill) >= TEXT else "#ffffff"


def _hover(fill: str, ink: str) -> str:
    """A visible step away from the fill that keeps its ink readable."""
    c = to_oklch(fill)
    step = 0.055 if luminance(ink) < 0.5 else -0.055
    for delta in (step, -step, step / 2, -step / 2):
        out = oklch(c.l + delta, c.c, c)
        if 0 < c.l + delta < 1 and out != fill and contrast(ink, out) >= TEXT:
            return out
    return fill


def _neutrals(mode: Mode, colors: ModeColors, moved: list[Adjustment]) -> Tokens:
    base = {k: v for k, v in DEFAULT[mode].items() if k != "brand"}
    if not (colors.background or colors.surface or colors.text):
        return base

    def bounded(role: Literal["background", "surface"], given: str) -> str:
        """A page color has to stay a light (or dark) page color for the mode to mean anything."""
        c = to_oklch(given)
        lightness = max(c.l, 0.93) if mode == "light" else min(c.l, 0.33)
        used = given if lightness == c.l else oklch(lightness, c.c, c)
        if used != given:
            moved.append(Adjustment(role, given, used))
        return used

    bg = bounded("background", colors.background) if colors.background else base["bg"]
    hue = to_oklch(colors.background or colors.surface or base["bg"])
    tint = min(hue.c, 0.03)
    page = to_oklch(bg)
    if mode == "light":
        surface = bounded("surface", colors.surface) if colors.surface else "#ffffff"
        raised = surface
        low = min(page.l, to_oklch(surface).l)
        sunken = oklch(low - 0.022, min(page.c, 0.02), hue)
        border = oklch(low - 0.075, min(tint, 0.015), hue)
        strong, text, muted = oklch(0.64, tint, hue), oklch(0.21, tint, hue), oklch(0.5, tint, hue)
    else:
        surface = (
            bounded("surface", colors.surface) if colors.surface else oklch(page.l + 0.035, page.c, page)
        )
        s = to_oklch(surface)
        raised = oklch(max(s.l, page.l) + 0.035, s.c, s)
        sunken = oklch(max(0.0, min(page.l, s.l) - 0.03), page.c * 0.8, page)
        border = oklch(to_oklch(raised).l + 0.06, min(max(s.c, page.c), 0.04), hue)
        strong, text, muted = oklch(0.55, tint, hue), oklch(0.95, tint / 3, hue), oklch(0.73, tint, hue)

    out = base | {"bg": bg, "surface": surface, "surface-raised": raised, "surface-sunken": sunken}
    on = [out[s] for s in SURFACES]
    text = colors.text or text
    out["fg"] = readable(text, [*on, *(out[f"{s}-bg"] for s in STATUSES)], 7.0)
    if colors.text and out["fg"] != colors.text:
        moved.append(Adjustment("text", colors.text, out["fg"]))
    out["border"] = border
    out["border-strong"] = readable(strong, on, UI)
    out["fg-muted"] = readable(muted, on, TEXT)
    return out


def _fill(mode: Mode, brand: str, t: Tokens) -> str:
    """The brand color exactly as given, unless it would vanish into the page (black on black)."""
    nearby = (t["bg"], t["surface"], t["surface-raised"])
    chroma = to_oklch(brand).c
    # Vivid yellow on white has almost no luminance contrast but is plainly visible; dark navy on black isn't.
    if min(contrast(brand, s) for s in nearby) >= 1.45 or (mode == "light" and chroma >= 0.1):
        return brand
    if chroma < 0.03:  # black-and-white brands flip with the mode
        return t["fg"]
    return readable(brand, nearby, UI)


def _accents(mode: Mode, brand: str, t: Tokens) -> None:
    c = to_oklch(brand)
    surface = to_oklch(t["surface"])
    if mode == "light":
        subtle = oklch(min(0.955, surface.l - 0.02), min(c.c * 0.3, 0.03), c)
    else:
        subtle = oklch(to_oklch(t["surface-raised"]).l + 0.035, min(c.c * 0.4, 0.05), c)
    t["accent-subtle"] = subtle
    on = [*(t[s] for s in SURFACES), subtle]
    t["fg"] = readable(t["fg"], on, TEXT)
    t["fg-muted"] = readable(t["fg-muted"], on, TEXT)
    t["accent"] = readable(brand, on, TEXT)
    t["accent-fg"] = _ink(t["accent"])
    t["accent-hover"] = _hover(t["accent"], t["accent-fg"])
    t["focus"] = t["accent"]
    t["brand-fg"] = _ink(t["brand"])
    t["brand-hover"] = _hover(t["brand"], t["brand-fg"])
    # Pale fills get an edge so a button still has a shape on a pale page.
    faint = min(contrast(t["brand"], t[s]) for s in SURFACES) < UI
    f = to_oklch(t["brand"])
    edge = oklch(f.l - 0.12 if mode == "light" else f.l + 0.12, f.c, f)
    t["brand-border"] = edge if faint else t["brand"]


def _statuses(t: Tokens) -> None:
    for s in STATUSES:
        t[s] = readable(t[s], [*(t[x] for x in SURFACES), t[f"{s}-bg"]], TEXT)


def _nav(style: Navigation, mode: Mode, t: Tokens, dark: Tokens) -> bool:
    if style == "brand":
        bg, fg = t["brand"], t["brand-fg"]
        t["nav-bg"], t["nav-fg"] = bg, fg
        t["nav-hover"] = _legible_wash(bg, fg, 0.09)
        t["nav-active"] = _legible_wash(bg, fg, 0.17)
        t["nav-active-fg"] = fg
        t["nav-muted"] = readable(mix(bg, fg, 0.78), [bg, t["nav-hover"]], TEXT)
        t["nav-border"] = mix(bg, fg, 0.16)
        t["nav-focus"] = fg
        t["nav-mark"], t["nav-mark-fg"] = fg, bg
        return luminance(fg) > 0.5
    src = dark if style == "dark" else t
    t["nav-bg"] = src["surface"] if style == "panel" or mode == "dark" else src["bg"]
    t["nav-fg"], t["nav-muted"] = src["fg"], src["fg-muted"]
    t["nav-hover"] = src["surface-sunken"] if style == "panel" else src["surface-raised"]
    t["nav-active"], t["nav-active-fg"] = src["accent-subtle"], src["fg"]
    t["nav-border"], t["nav-focus"] = src["border"], src["focus"]
    t["nav-mark"], t["nav-mark-fg"] = src["brand"], src["brand-fg"]
    return style == "dark" or mode == "dark"


def _legible_wash(bg: str, fg: str, share: float) -> str:
    """The ink washed over the fill, as strongly as the ink on top of it can take."""
    while share > 0.005:
        out = mix(bg, fg, share)
        if contrast(fg, out) >= TEXT:
            return out
        share *= 0.7
    return bg


def build(colors: dict[Mode, ModeColors], navigation: Navigation = "panel") -> dict[Mode, Theme]:
    """Both modes. Dark mode follows the light brand color unless it has its own."""
    built: dict[Mode, tuple[Tokens, list[Adjustment]]] = {}
    for mode in ("light", "dark"):
        c = colors.get(mode, ModeColors())
        moved: list[Adjustment] = []
        t = _neutrals(mode, c, moved)
        chosen = c.brand or colors.get("light", ModeColors()).brand
        asked = chosen or DEFAULT[mode]["brand"]
        t["brand"] = _fill(mode, asked, t)
        _accents(mode, t["brand"], t)
        _statuses(t)
        if chosen and t["brand"] != chosen:
            moved.append(Adjustment("brand", chosen, t["brand"]))
        elif chosen and t["accent"] != chosen:
            moved.append(Adjustment("link", chosen, t["accent"]))
        built[mode] = (t, moved)
    themes: dict[Mode, Theme] = {}
    dark = dict(built["dark"][0])
    for mode, (t, moved) in built.items():
        themes[mode] = Theme(t, _nav(navigation, mode, t, dark), moved)
    return themes


def failures(t: Tokens) -> list[str]:
    """Pairs in the contract that don't hold. Empty for every theme `build` returns."""
    return [
        f"{f} on {b}: {contrast(t[f], t[b]):.2f} < {m}" for f, b, m in REQUIRED if contrast(t[f], t[b]) < m
    ]
