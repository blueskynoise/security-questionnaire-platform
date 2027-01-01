"""Validation of uploaded logos and fonts.

These files are shown on the sign-in page, so they are served to anyone. An SVG can carry scripts. Three
things keep them from running: logos are only rendered through <img>, which never runs them; the asset route
adds a sandboxing policy for anyone who opens the file directly; and files with active content or outside
references are refused.
"""

from __future__ import annotations

import re
import struct
from typing import Literal
from xml.etree import ElementTree

Kind = Literal["image", "font"]
MAX_BYTES: dict[Kind, int] = {"image": 1024 * 1024, "font": 2 * 1024 * 1024}
MAX_PIXELS_PER_SIDE = 8000

_FORBIDDEN_ELEMENTS = {"script", "foreignobject", "iframe", "object", "embed", "audio", "video", "handler"}
_XML_ENCODING = re.compile(r"""^<\?xml[^>]*encoding=["']([^"']+)["']""", re.IGNORECASE)
_CSS_URL = re.compile(r"url\(\s*['\"]?\s*([^'\")\s]*)", re.IGNORECASE)


class AssetRejected(ValueError):
    """The message is shown to the person uploading."""


def inspect(data: bytes, kind: Kind) -> str:
    """Return the media type, judged by content (never by file name), or raise AssetRejected."""
    if not data:
        raise AssetRejected("The file is empty.")
    if len(data) > MAX_BYTES[kind]:
        raise AssetRejected(f"The file is larger than {MAX_BYTES[kind] // (1024 * 1024)} MB.")
    if kind == "font":
        if data[:4] != b"wOF2":
            raise AssetRejected("Upload the font as a WOFF2 file.")
        return "font/woff2"
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR" and len(data) >= 24:
        _check_size(*struct.unpack(">II", data[16:24]))
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if b"<svg" in data[:4096]:
        _check_svg(data)
        return "image/svg+xml"
    raise AssetRejected("Use an SVG, PNG, WebP or JPEG image.")


def _check_size(width: int, height: int) -> None:
    if not (0 < width <= MAX_PIXELS_PER_SIDE and 0 < height <= MAX_PIXELS_PER_SIDE):
        raise AssetRejected(f"Images are limited to {MAX_PIXELS_PER_SIDE} pixels per side.")


def _check_svg(data: bytes) -> None:
    try:
        source = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AssetRejected("Save the SVG as UTF-8.") from exc
    declared = _XML_ENCODING.match(source.lstrip())
    if declared and declared.group(1).lower() not in ("utf-8", "us-ascii"):
        raise AssetRejected("Save the SVG as UTF-8.")
    lowered = source.lower()
    if "<!entity" in lowered or re.search(r"<!doctype[^>]*\[", lowered):
        raise AssetRejected("This SVG defines XML entities. Export it again as a plain SVG.")
    if "<?xml-stylesheet" in lowered:
        raise AssetRejected("This SVG loads an outside stylesheet. Export it with embedded styles.")
    try:
        root = ElementTree.fromstring(source)  # noqa: S314 (entities are refused above)
    except ElementTree.ParseError as exc:
        raise AssetRejected("This SVG isn't valid XML.") from exc
    if _local(root.tag) != "svg":
        raise AssetRejected("This file isn't an SVG image.")
    if not root.tag.startswith("{http://www.w3.org/2000/svg}"):
        raise AssetRejected(
            'The SVG is missing xmlns="http://www.w3.org/2000/svg", so browsers won\'t draw it.'
        )
    for element in root.iter():
        name = _local(element.tag)
        if name in _FORBIDDEN_ELEMENTS:
            raise AssetRejected(f"The SVG contains <{name}>, which a logo doesn't need. Remove it and retry.")
        if name == "style":
            _check_css(element.text or "")
        for attribute, value in element.attrib.items():
            key = _local(attribute)
            if key.startswith("on"):
                raise AssetRejected("The SVG contains scripts. Export it again without interactivity.")
            if key in ("href", "src") and not _is_inert_reference(value):
                raise AssetRejected("The SVG refers to something outside the file. Embed it and retry.")
            _check_css(value)


def _check_css(css: str) -> None:
    if "@import" in css.lower() or any(not _is_inert_reference(u) for u in _CSS_URL.findall(css)):
        raise AssetRejected("The SVG refers to something outside the file. Embed it and retry.")


def _is_inert_reference(value: str) -> bool:
    v = value.strip().lower()
    return v == "" or v.startswith(("#", "data:image/png", "data:image/jpeg", "data:image/webp"))


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""
