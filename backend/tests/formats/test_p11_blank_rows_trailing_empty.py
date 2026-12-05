"""Property 11: blank rows and trailing empty fields are kept exactly."""

from __future__ import annotations

from .corpus import read
from .helpers import export, load


def test_blank_and_section_rows_classified_and_untouched() -> None:
    original = read("corpus", "sections-blanks.csv")
    L = load(original)
    kinds = [r.kind for r in L.extraction.records]
    assert kinds == ["header", "section", "question", "blank", "blank", "section", "question"]
    assert [q.section for q in L.extraction.questions] == ["1. Access", "2. Data"]
    e = export(L, {0: {"choice": "Yes", "text": "a"}, 1: {"choice": "No", "text": "b"}})
    assert b"\n,,,\n\n2. Data,,,\n" in e.data


def test_trailing_empty_fields_preserved() -> None:
    original = read("corpus", "trailing-empty.csv")
    L = load(original)
    assert [len(r.values) for r in L.parsed.records] == [6, 6, 6]
    e = export(L, {0: {"choice": "No", "text": "x"}})
    assert e.data.splitlines()[1] == b"1,Q?,No,x,,"
