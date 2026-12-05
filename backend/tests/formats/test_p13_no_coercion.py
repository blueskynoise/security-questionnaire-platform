"""Property 13: leading zeros and numeric-looking identifiers are never coerced."""

from __future__ import annotations

from .corpus import read
from .helpers import export, load


def test_identifiers_kept_verbatim() -> None:
    original = read("corpus", "leading-zeros.csv")
    L = load(original)
    assert [q.vendor_question_id for q in L.extraction.questions] == ["007", "1E5", "2024-01-02", "0012.50"]
    e = export(L, {i: {"choice": "Yes", "text": "0042"} for i in range(4)})
    assert e.data.splitlines()[1] == b"007,Leading zero id?,Yes,0042"
    assert e.data.splitlines()[2].startswith(b"1E5,")
