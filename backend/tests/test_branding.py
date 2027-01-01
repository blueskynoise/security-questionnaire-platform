"""Branding: legible themes for any color, safe uploads, and what the public can see."""

from __future__ import annotations

import re
import struct
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from sqp.branding.assets import AssetRejected, inspect
from sqp.branding.color import contrast, to_hex, to_oklch
from sqp.branding.config import Branding, stylesheet
from sqp.branding.theme import DEFAULT, ModeColors, build, failures
from tests.conftest import Client, create_login_person, login_ready, new_client

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path fill="#0a7" d="M0 0h10v10z"/></svg>'
PNG = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 64, 64) + b"\x08\x06\0\0\0"
WOFF2 = b"wOF2" + b"\0" * 44

hex_colors = st.one_of(
    st.sampled_from(["#000000", "#ffffff", "#ffff00", "#00ffff", "#767676", "#808080", "#0000ff", "#ff0000"]),
    st.integers(0, 0xFFFFFF).map(lambda n: f"#{n:06x}"),
)
optional = st.none() | hex_colors
mode_colors = st.builds(ModeColors, optional, optional, optional, optional)


# --- theme engine


@settings(max_examples=250, deadline=None)
@given(light=mode_colors, dark=mode_colors, navigation=st.sampled_from(["panel", "dark", "brand"]))
def test_any_colors_give_a_legible_theme(light: ModeColors, dark: ModeColors, navigation: Any) -> None:
    for mode, theme in build({"light": light, "dark": dark}, navigation).items():
        assert failures(theme.tokens) == [], mode


def test_the_contract_detects_an_illegible_theme() -> None:
    tokens = build({})["light"].tokens
    assert failures({**tokens, "accent": "#00ffff"})


@given(hex_colors)
def test_oklch_round_trips(color: str) -> None:
    back = to_hex(to_oklch(color))
    assert all(abs(int(color[i : i + 2], 16) - int(back[i : i + 2], 16)) <= 1 for i in (1, 3, 5))


def test_brand_color_is_used_exactly_and_links_are_made_readable() -> None:
    t = build({"light": ModeColors(brand="#ffd400")})
    light = t["light"]
    assert light.tokens["brand"] == "#ffd400"  # the button is the company's yellow…
    assert contrast(light.tokens["brand-fg"], "#ffd400") >= 4.5  # …with dark ink
    assert light.tokens["accent"] != "#ffd400"  # links can't be yellow on white
    assert [(a.role, a.requested) for a in light.adjustments] == [("link", "#ffd400")]
    assert t["dark"].tokens["accent"] == "#ffd400"  # fine on dark, so untouched
    assert t["dark"].adjustments == []


def test_black_brand_flips_in_dark_mode() -> None:
    t = build({"light": ModeColors(brand="#000000"), "dark": ModeColors(background="#000000")})
    assert t["light"].tokens["brand"] == "#000000"
    assert contrast(t["dark"].tokens["brand"], "#000000") > 7


def test_page_colors_stay_light_or_dark_and_say_when_moved() -> None:
    t = build({"light": ModeColors(background="#102040"), "dark": ModeColors(background="#fafafa")})
    assert to_oklch(t["light"].tokens["bg"]).l > 0.9
    assert to_oklch(t["dark"].tokens["bg"]).l < 0.35
    assert {a.role for m in t.values() for a in m.adjustments} == {"background"}


def test_default_theme_matches_the_frontend_tokens() -> None:
    css = (Path(__file__).parents[2] / "frontend/src/styles/tokens.css").read_text()
    for mode, theme in build({}).items():
        block = css[css.index(f'[data-theme="{mode}"]') :]
        block = block[block.index("{") : block.index("}")]
        found = dict(re.findall(r"--sqp-([a-z-]+):\s*(#[0-9a-f]{6});", block))
        assert {k: found.get(k) for k in theme.tokens} == theme.tokens
        assert set(DEFAULT[mode]) <= set(found)


def test_stylesheet_contains_only_expected_syntax() -> None:
    css = stylesheet(Branding(product_name='"} body{display:none}', tagline="</style>"))
    assert "body" not in css and "style>" not in css


# --- uploads


@pytest.mark.parametrize(("data", "media"), [(SVG, "image/svg+xml"), (PNG, "image/png")])
def test_images_are_recognized_by_content(data: bytes, media: str) -> None:
    assert inspect(data, "image") == media


@pytest.mark.parametrize(
    "inner",
    [
        "<script>alert(1)</script>",
        '<g onload="alert(1)"/>',
        "<foreignObject><p/></foreignObject>",
        '<image href="https://tracker.test/x.png"/>',
        '<use xmlns:x="http://www.w3.org/1999/xlink" x:href="https://tracker.test/a.svg#a"/>',
        '<a href="javascript:alert(1)"/>',
        "<style>@import 'https://tracker.test/a.css';</style>",
        '<path fill="url(https://tracker.test/a)"/>',
        '<image href="data:image/svg+xml;base64,PHN2Zz4="/>',
    ],
)
def test_svg_with_active_or_outside_content_is_refused(inner: str) -> None:
    with pytest.raises(AssetRejected):
        inspect(f'<svg xmlns="http://www.w3.org/2000/svg">{inner}</svg>'.encode(), "image")


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"GIF89a....",
        b"<html><svg></svg></html>",
        b"<svg><path/></svg>",
        b'<!DOCTYPE svg [<!ENTITY a "b">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>',
        b'<?xml version="1.0" encoding="utf-7"?><svg xmlns="http://www.w3.org/2000/svg"/>',
        SVG + b" " * (1024 * 1024),
        PNG[:16] + struct.pack(">II", 100_000, 100_000),
    ],
)
def test_unusable_images_are_refused(data: bytes) -> None:
    with pytest.raises(AssetRejected):
        inspect(data, "image")


def test_svg_gradients_and_embedded_bitmaps_are_allowed() -> None:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="a"/></defs>'
        '<path fill="url(#a)" style="fill:url(\'#a\')"/><image href="data:image/png;base64,AAAA"/></svg>'
    )
    assert inspect(svg.encode(), "image") == "image/svg+xml"


# --- API


def upload(client: Client, data: bytes, kind: str = "image") -> Any:
    return client.post(f"/api/branding/assets?kind={kind}&filename=brand", content=data)


def test_defaults_before_and_after_setup(client: Client, admin_client: Client) -> None:
    anonymous = new_client(admin_client.app)
    assert "--sqp-brand: #2f5bd7;" in anonymous.get("/api/branding/theme.css").text
    assert anonymous.get("/api/branding/icon").headers["content-type"] == "image/svg+xml"
    assert anonymous.get("/api/auth/session").json()["branding"]["logo"]["on_light"] is None


def test_theme_before_setup(client: Client) -> None:
    r = client.get("/api/branding/theme.css")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/css")
    assert client.get("/api/auth/session").json()["setup_required"] is True


def test_save_branding_shows_on_the_sign_in_page_and_is_audited(admin_client: Client) -> None:
    logo = upload(admin_client, SVG).json()
    font = upload(admin_client, WOFF2, "font").json()
    anonymous = new_client(admin_client.app)
    assert anonymous.get(logo["url"]).status_code == 404  # uploaded, not published

    body = {
        "product_name": "  Trust Desk ",
        "light": {"brand": "#FFD400"},
        "navigation": "dark",
        "corners": "square",
        "font": "custom",
        "font_file": font["id"],
        "logo_light": logo["id"],
        "recolor_missing": True,
        "default_mode": "dark",
    }
    r = admin_client.put("/api/branding", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["assets"]["logo_light"]["filename"] == "brand"

    css = anonymous.get("/api/branding/theme.css").text
    for expected in ("--sqp-brand: #ffd400;", "--radius-md: 0px;", "--sqp-default-mode: dark;", font["url"]):
        assert expected in css
    shown = anonymous.get("/api/auth/session").json()["branding"]
    assert shown["product_name"] == "Trust Desk"
    assert shown["nav_is_dark"] == {"light": True, "dark": True}
    assert shown["logo"]["on_light"] == {"url": logo["url"], "recolor": False}
    assert shown["logo"]["on_dark"] == {"url": logo["url"], "recolor": True}

    served = anonymous.get(logo["url"])
    assert served.content == SVG
    assert "sandbox" in served.headers["content-security-policy"]
    assert served.headers["x-content-type-options"] == "nosniff"
    assert "immutable" in served.headers["cache-control"]

    events = admin_client.get("/api/audit/events?type=branding.changed").json()["items"]
    assert len(events) == 1 and "logo_light" in events[0]["payload"]["paths"]
    admin_client.put("/api/branding", json=body)  # no change, no event
    assert len(admin_client.get("/api/audit/events?type=branding.changed").json()["items"]) == 1

    admin_client.put("/api/branding", json={})
    assert anonymous.get(logo["url"]).status_code == 404  # no longer published


def test_branding_cannot_publish_other_stored_files(admin_client: Client) -> None:
    questionnaire = admin_client.post(
        "/api/imports?filename=q.csv", content=b"Question,Answer\nIs it?,\n"
    ).json()
    sha = questionnaire["document"]["sha256"]
    r = admin_client.put("/api/branding", json={"logo_light": sha})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unknown_asset"
    assert new_client(admin_client.app).get(f"/api/branding/assets/{sha}").status_code == 404


def test_a_font_is_not_a_logo(admin_client: Client) -> None:
    font = upload(admin_client, WOFF2, "font").json()
    assert admin_client.put("/api/branding", json={"logo_light": font["id"]}).status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"light": {"brand": "red"}},
        {"light": {"brand": "#fff;} body{}"}},
        {"font": "comic"},
        {"unknown": 1},
        {"product_name": "x" * 61},
    ],
)
def test_invalid_branding_is_rejected(admin_client: Client, body: dict[str, Any]) -> None:
    assert admin_client.put("/api/branding", json=body).status_code == 422


def test_preview_stores_nothing(admin_client: Client) -> None:
    r = admin_client.post("/api/branding/preview", json={"light": {"brand": "#ffd400"}})
    assert r.json()["modes"]["light"]["tokens"]["brand"] == "#ffd400"
    assert admin_client.get("/api/branding").json()["branding"]["light"]["brand"] is None


def test_rejected_upload_says_why(admin_client: Client) -> None:
    r = upload(admin_client, b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>')
    assert r.status_code == 422 and "<script>" in r.json()["error"]["message"]


def test_only_administrators_change_branding(admin_client: Client) -> None:
    create_login_person(admin_client, "c@example.test", ["compliance"])
    other = new_client(admin_client.app)
    login_ready(other, "c@example.test", "a fine long password 1")
    assert other.get("/api/branding").status_code == 200
    assert other.put("/api/branding", json={}).status_code == 403
    assert upload(other, SVG).status_code == 403
