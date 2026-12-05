"""Property 5: UTF-8, UTF-16 LE/BE with BOM, Windows-1252 — and strict rejection of unrepresentable text."""

from __future__ import annotations

import pytest

from sqp.core.format_port import FormatError, SourceInput

from .corpus import read
from .helpers import ADAPTER, LIMITS, export, load


@pytest.mark.parametrize(
    ("name", "encoding"),
    [
        ("utf8.csv", "utf-8"),
        ("utf8-bom.csv", "utf-8"),
        ("utf16le-bom.csv", "utf-16-le"),
        ("utf16be-bom.csv", "utf-16-be"),
        ("cp1252.csv", "cp1252"),
    ],
)
def test_detected_encoding(name: str, encoding: str) -> None:
    d = ADAPTER.detect(SourceInput(read("corpus", name), name), LIMITS)
    assert d.profile["encoding"] == encoding


def test_windows_1252_requires_confirmation_with_preview() -> None:
    d = ADAPTER.detect(SourceInput(read("corpus", "cp1252.csv"), "c.csv"), LIMITS)
    assert "encoding_windows_1252" in d.needs_confirmation
    chars = {c["char"] for c in d.preview["non_ascii"]}
    assert {"é", "€", "“", "–"} <= chars


def test_unrepresentable_character_blocks_and_is_listed() -> None:
    L = load(read("corpus", "cp1252.csv"))
    e = export(L, {0: {"choice": "Yes", "text": "Latency ≥ 99.9% ✓"}})
    v6 = [i for i in e.plan.issues if i.check == "V6"]
    assert v6 and v6[0].severity == "block"
    assert set(v6[0].detail["characters"]) == {"≥", "✓"}
    # Nothing was substituted: the field is not written at all.
    assert e.plan.applied == 0 or all(b"?" not in s.data for s in e.plan.opaque["splices"])


def test_template_encoding_never_changes() -> None:
    original = read("templates", "larkspur-tprm.csv")
    L = load(original)
    e = export(L, {0: {"choice": "Oui — yes", "text": "Résumé of controls"}})
    assert e.report.ok
    e.data.decode("cp1252")  # still valid Windows-1252
    try:
        e.data.decode("utf-8")
        raised = False
    except UnicodeDecodeError:
        raised = True
    assert raised  # not silently converted to UTF-8


def test_bomless_utf16_is_refused() -> None:
    with pytest.raises(FormatError) as exc:
        ADAPTER.detect(SourceInput(read("malformed", "bomless-utf16.csv"), "b.csv"), LIMITS)
    assert exc.value.problem.code == "bomless_utf16"
