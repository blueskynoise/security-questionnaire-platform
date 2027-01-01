"""The stored branding choices, and the stylesheet and sign-in details derived from them."""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Any, Literal, get_args
from xml.sax.saxutils import escape

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from sqp.branding.theme import Mode, ModeColors, Navigation, Theme, build

HexColor = Annotated[
    str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^#[0-9a-fA-F]{6}$")
]
AssetId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Font = Literal[
    "inter",
    "geist",
    "ibm-plex-sans",
    "public-sans",
    "dm-sans",
    "manrope",
    "source-sans-3",
    "system",
    "custom",
]
Corners = Literal["square", "subtle", "default", "round"]

_FALLBACK = 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif'
# Bundled with the frontend (frontend/src/styles/fonts.css): nothing is fetched from a font service.
_FAMILIES: dict[str, str] = {
    "geist": "Geist Variable",
    "ibm-plex-sans": "IBM Plex Sans Variable",
    "public-sans": "Public Sans Variable",
    "dm-sans": "DM Sans Variable",
    "manrope": "Manrope Variable",
    "source-sans-3": "Source Sans 3 Variable",
    "inter": "Inter Variable",
    "custom": "Workspace Font",
}
# sm, md, lg, xl in px. "default" matches frontend/src/styles/index.css.
_RADII: dict[str, tuple[int, int, int, int]] = {
    "square": (0, 0, 0, 0),
    "subtle": (2, 4, 6, 8),
    "default": (5, 8, 12, 16),
    "round": (8, 14, 20, 26),
}
ASSET_FIELDS = ("logo_light", "logo_dark", "symbol_light", "symbol_dark", "font_file")


class ModeBranding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    brand: HexColor | None = None
    background: HexColor | None = None
    surface: HexColor | None = None
    text: HexColor | None = None


class Branding(BaseModel):
    """Everything is optional: an empty configuration is the neutral default look."""

    model_config = ConfigDict(extra="forbid")

    product_name: str | None = Field(None, max_length=60)
    tagline: str | None = Field(None, max_length=160)
    light: ModeBranding = Field(default_factory=ModeBranding)
    dark: ModeBranding = Field(default_factory=ModeBranding)
    navigation: Navigation = "panel"
    corners: Corners = "default"
    font: Font = "inter"
    font_file: AssetId | None = None
    default_mode: Literal["system", "light", "dark"] = "system"
    allow_mode_switch: bool = True
    # A logo is stored per background. With only one, the other background reuses it, recolored if asked.
    logo_light: AssetId | None = None
    logo_dark: AssetId | None = None
    symbol_light: AssetId | None = None
    symbol_dark: AssetId | None = None
    recolor_missing: bool = False

    @field_validator("product_name", "tagline")
    @classmethod
    def _blank_is_unset(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    def asset_ids(self) -> dict[str, str]:
        return {f: v for f in ASSET_FIELDS if (v := getattr(self, f))}


def themes_for(config: Branding) -> dict[Mode, Theme]:
    return _themes(
        ModeColors(**config.light.model_dump()), ModeColors(**config.dark.model_dump()), config.navigation
    )


@lru_cache(maxsize=64)
def _themes(light: ModeColors, dark: ModeColors, navigation: Navigation) -> dict[Mode, Theme]:
    return build({"light": light, "dark": dark}, navigation)


def asset_url(sha256: str) -> str:
    return f"/api/branding/assets/{sha256}"


def _shape(config: Branding) -> dict[str, str]:
    """Corners and typeface: the same in both modes."""
    sm, md, lg, xl = _RADII[config.corners]
    family = _FAMILIES.get(config.font)
    if config.font == "custom" and not config.font_file:
        family = _FAMILIES["inter"]
    return {
        "--radius-sm": f"{sm}px",
        "--radius-md": f"{md}px",
        "--radius-lg": f"{lg}px",
        "--radius-xl": f"{xl}px",
        "--font-sans": f'"{family}", {_FALLBACK}' if family else _FALLBACK,
    }


def stylesheet(config: Branding) -> str:
    """Loaded in <head> before first paint. Every value is a validated hex color or a constant above."""
    root = {
        # Read by theme-init.js to pick the mode for someone who hasn't chosen one.
        "--sqp-default-mode": config.default_mode,
        "--sqp-mode-switch": "on" if config.allow_mode_switch else "off",
        **_shape(config),
    }
    out = []
    if config.font == "custom" and config.font_file:
        out.append(
            f'@font-face {{ font-family: "{_FAMILIES["custom"]}"; font-weight: 100 900; font-display: swap; '
            f'src: url("{asset_url(config.font_file)}") format("woff2"); }}'
        )
    out.append(_rule(":root", root))
    for mode, theme in themes_for(config).items():
        out.append(_rule(f':root[data-theme="{mode}"]', {f"--sqp-{k}": v for k, v in theme.tokens.items()}))
    return "\n".join(out) + "\n"


def _rule(selector: str, declarations: dict[str, str]) -> str:
    body = "\n".join(f"  {k}: {v};" for k, v in declarations.items())
    return f"{selector} {{\n{body}\n}}"


def _mark(config: Branding, kind: Literal["logo", "symbol"], on_dark: bool) -> dict[str, Any] | None:
    own, other = ("dark", "light") if on_dark else ("light", "dark")
    exact = getattr(config, f"{kind}_{own}")
    if exact:
        return {"url": asset_url(exact), "recolor": False}
    fallback = getattr(config, f"{kind}_{other}")
    return {"url": asset_url(fallback), "recolor": config.recolor_missing} if fallback else None


def public_view(config: Branding) -> dict[str, Any]:
    """What the sign-in page needs, so it is readable by anyone."""
    themes = themes_for(config)
    return {
        "product_name": config.product_name,
        "tagline": config.tagline,
        "default_mode": config.default_mode,
        "allow_mode_switch": config.allow_mode_switch,
        "nav_is_dark": {m: t.nav_is_dark for m, t in themes.items()},
        "logo": {"on_light": _mark(config, "logo", False), "on_dark": _mark(config, "logo", True)},
        "symbol": {"on_light": _mark(config, "symbol", False), "on_dark": _mark(config, "symbol", True)},
    }


def preview(config: Branding) -> dict[str, Any]:
    """Everything the settings page shows while editing. Nothing is stored."""
    return {
        "shape": _shape(config),
        "modes": {
            mode: {
                "tokens": theme.tokens,
                "nav_is_dark": theme.nav_is_dark,
                "adjustments": [vars(a) for a in theme.adjustments],
            }
            for mode, theme in themes_for(config).items()
        },
    }


def default_icon(config: Branding, name: str) -> str:
    """A browser-tab icon for workspaces without a symbol: the initial on the brand color."""
    t = themes_for(config)["light"].tokens
    initial = escape(next((ch for ch in name if ch.isalnum()), "Q").upper())
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        f'<rect width="32" height="32" rx="{min(_RADII[config.corners][1], 12)}" fill="{t["brand"]}"/>'
        f'<text x="16" y="22.5" font-family="system-ui, sans-serif" font-size="18" font-weight="700" '
        f'text-anchor="middle" fill="{t["brand-fg"]}">{initial}</text></svg>'
    )


assert set(_FAMILIES) | {"system"} == set(get_args(Font)), "every font option needs a family"
