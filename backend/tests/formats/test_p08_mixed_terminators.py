"""Property 8: mixed line endings within one file are preserved per record."""

from __future__ import annotations

from .corpus import read
from .helpers import export, load


def test_each_record_keeps_its_own_terminator() -> None:
    original = read("corpus", "mixed-terminators.csv")
    L = load(original)
    assert [r.source_ref["terminator"] for r in L.parsed.records] == ["CRLF", "LF", "CR", "CRLF"]
    assert L.parsed.profile["mixed_terminators"] is True
    e = export(L, {i: {"choice": "Yes", "text": f"answer {i}"} for i in range(3)})
    assert e.report.ok
    out = load(e.data, mapping=L.mapping)
    assert [r.source_ref["terminator"] for r in out.parsed.records] == ["CRLF", "LF", "CR", "CRLF"]


def test_trailing_newline_presence_preserved() -> None:
    for name, expect in (("no-trailing-newline.csv", False), ("utf8.csv", True)):
        L = load(read("corpus", name))
        assert L.parsed.profile["trailing_newline"] is expect
        e = export(L, {1: {"choice": "No", "text": "x"}})
        assert e.data.endswith(b"\r\n") is expect


def test_template_with_mixed_terminators_round_trips() -> None:
    original = read("templates", "tamarack-supplier-assessment.csv")
    L = load(original)
    assert L.parsed.profile["mixed_terminators"]
    e = export(L, {i: {"choice": "Yes"} for i in range(0, 2400, 37)})
    assert e.report.ok
