"""Color arithmetic for theming: sRGB hex <-> OKLCH, WCAG contrast, and minimal contrast repair.

OKLCH is used because moving its lightness keeps a brand color recognizably the same hue, which HSL does not.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from typing import NamedTuple

HEX_RE = re.compile(r"^#[0-9a-f]{6}$")


class Oklch(NamedTuple):
    l: float  # noqa: E741 (the conventional name)
    c: float
    h: float  # radians


def _to_linear(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else float(((v + 0.055) / 1.055) ** 2.4)


def _from_linear(v: float) -> float:
    return v * 12.92 if v <= 0.0031308 else float(1.055 * v ** (1 / 2.4) - 0.055)


def _linear_rgb(hex_: str) -> tuple[float, float, float]:
    r, g, b = (_to_linear(int(hex_[i : i + 2], 16) / 255) for i in (1, 3, 5))
    return r, g, b


def luminance(hex_: str) -> float:
    r, g, b = _linear_rgb(hex_)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """WCAG 2.x contrast ratio, 1 to 21."""
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def to_oklch(hex_: str) -> Oklch:
    r, g, b = _linear_rgb(hex_)
    l_ = math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
    m_ = math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
    s_ = math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
    lightness = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_
    a = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    bb = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    return Oklch(lightness, math.hypot(a, bb), math.atan2(bb, a))


def _oklch_to_linear(color: Oklch) -> tuple[float, float, float]:
    a, b = color.c * math.cos(color.h), color.c * math.sin(color.h)
    l_ = (color.l + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (color.l - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (color.l - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (
        4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
        -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
        -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_,
    )


def _in_gamut(rgb: tuple[float, float, float]) -> bool:
    return all(-1e-4 <= v <= 1 + 1e-4 for v in rgb)


def to_hex(color: Oklch) -> str:
    """Nearest displayable color: lightness and hue are kept, chroma is reduced until it fits sRGB."""
    color = Oklch(min(1.0, max(0.0, color.l)), max(0.0, color.c), color.h)
    rgb = _oklch_to_linear(color)
    if not _in_gamut(rgb):
        lo, hi = 0.0, color.c
        for _ in range(18):
            mid = (lo + hi) / 2
            if _in_gamut(_oklch_to_linear(color._replace(c=mid))):
                lo = mid
            else:
                hi = mid
        rgb = _oklch_to_linear(color._replace(c=lo))
    channels = (round(_from_linear(min(1.0, max(0.0, v))) * 255) for v in rgb)
    return "#" + "".join(f"{v:02x}" for v in channels)


def oklch(lightness: float, chroma: float, like: Oklch) -> str:
    """A color with the hue of `like`."""
    return to_hex(Oklch(lightness, chroma, like.h))


def mix(a: str, b: str, share_of_b: float) -> str:
    """Straight mix in sRGB, like CSS opacity of b over a."""
    parts = []
    for i in (1, 3, 5):
        x, y = int(a[i : i + 2], 16), int(b[i : i + 2], 16)
        parts.append(round(x + (y - x) * share_of_b))
    return "#" + "".join(f"{v:02x}" for v in parts)


def readable(color: str, on: Iterable[str], minimum: float) -> str:
    """`color` itself if it has `minimum` contrast on every background, else the nearest lighter or darker
    version of the same hue that does."""
    backgrounds = list(on)

    def worst(c: str) -> float:
        return min(contrast(c, b) for b in backgrounds)

    if worst(color) >= minimum:
        return color
    base = to_oklch(color)
    dark_backgrounds = sum(luminance(b) for b in backgrounds) / len(backgrounds) < 0.18
    # Try the direction away from the backgrounds first; mid-tones may only work the other way.
    for end in (1.0, 0.0) if dark_backgrounds else (0.0, 1.0):
        extreme = to_hex(base._replace(l=end))
        if worst(extreme) < minimum:
            continue
        lo, hi = 0.0, 1.0  # share of the way from base to the extreme; hi always passes
        for _ in range(14):
            mid = (lo + hi) / 2
            if worst(to_hex(base._replace(l=base.l + (end - base.l) * mid))) >= minimum:
                hi = mid
            else:
                lo = mid
        return to_hex(base._replace(l=base.l + (end - base.l) * hi))
    return max(("#000000", "#ffffff"), key=worst)
