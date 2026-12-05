"""Property 4: BOMs and multibyte characters (UTF-8 multibyte, UTF-16 surrogate pairs, cp1252 high range)."""

from __future__ import annotations

import pytest

from .corpus import read
from .helpers import csv_rows, export, load, sha

CASES = [
    ("utf8-bom.csv", "utf-8-sig", "Ünïcödé 🔐 中文 — ok"),
    ("utf16le-bom.csv", "utf-16", "Surrogates 😀 𝔘 and ü"),
    ("utf16be-bom.csv", "utf-16", "Big-endian 😀 ✓"),
    ("utf16-astral.csv", "utf-16", "More astral 🛡️ 🔑"),
    ("cp1252.csv", "cp1252", "High range: € “quotes” – é ß"),
]


@pytest.mark.parametrize(("name", "codec", "value"), CASES)
def test_bom_kept_and_multibyte_values_round_trip(name: str, codec: str, value: str) -> None:
    original = read("corpus", name)
    L = load(original)
    e = export(L, {0: {"choice": "Yes", "text": value}})
    assert e.blocking() == [] and e.report.ok
    assert e.data[:3] == original[:3]  # BOM (or first bytes) unchanged
    text = e.data.decode(codec)
    assert value in text
    # Unchanged rows keep their bytes: the tail after the first data record is identical.
    if len(L.parsed.records) > 2:
        tail = original[L.parsed.records[2].source_ref["start"] :]
        assert e.data.endswith(tail)
    # The header record's bytes are untouched.
    head_end = L.parsed.records[0].source_ref["end"]
    assert e.data[:head_end] == original[:head_end]


def test_utf16_spans_land_on_code_unit_boundaries() -> None:
    original = read("corpus", "utf16-astral.csv")
    L = load(original)
    for r in L.parsed.records:
        for start, end, _quoted in r.source_ref["fields"]:
            assert (start - 2) % 2 == 0 and (end - 2) % 2 == 0
    assert sha(export(L).data) == sha(original)


def test_csv_reader_agrees_on_utf8_bom_output() -> None:
    L = load(read("corpus", "utf8-bom.csv"))
    e = export(L, {1: {"choice": "No", "text": "ünïcödé"}})
    assert csv_rows(e.data, "utf-8-sig")[2] == ["2", "Is MFA enforced, for all users?", "No", "ünïcödé"]
