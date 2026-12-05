"""Property 7: multiline responses (embedded LF and CRLF; newline convention selection)."""

from __future__ import annotations

from .corpus import read
from .helpers import csv_rows, export, load


def test_internal_newlines_use_the_files_multiline_convention() -> None:
    L = load(read("corpus", "multiline.csv"))
    assert L.parsed.profile["multiline_newline"] == "LF"  # the file's existing multiline fields use LF
    e = export(L, {1: {"choice": "Yes", "text": "Line A\nLine B\nLine C"}})
    assert e.report.ok
    assert b'"Line A\nLine B\nLine C"' in e.data


def test_falls_back_to_dominant_terminator_without_existing_multiline_fields() -> None:
    L = load(read("corpus", "utf8.csv"))  # CRLF file, no multiline fields
    assert L.parsed.profile["multiline_newline"] is None
    e = export(L, {0: {"choice": "Yes", "text": "first\nsecond"}})
    assert b'"first\r\nsecond"' in e.data
    assert csv_rows(e.data, "utf-8")[1][3] == "first\r\nsecond"


def test_existing_crlf_multiline_value_kept_by_noop_approval() -> None:
    original = read("corpus", "multiline.csv")
    L = load(original)
    # Record 2 has a CRLF inside its question; its explanation is empty. Approving the same text is a no-op.
    e = export(L, {0: {"choice": "", "text": "Existing\nmultiline"}})
    assert e.data == original
