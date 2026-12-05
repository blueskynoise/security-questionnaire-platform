"""Property 1: byte-identical unchanged round trips (zero writes and no-op 'approve existing' writes)."""

from __future__ import annotations

import pytest
from hypothesis import given, settings

from .corpus import all_valid
from .helpers import export, load, sha
from .strategies import csv_document


@pytest.mark.parametrize(("name", "data"), all_valid(), ids=[n for n, _ in all_valid()])
def test_zero_write_export_is_byte_identical(name: str, data: bytes) -> None:
    e = export(load(data))
    assert sha(e.data) == sha(data)
    assert e.report.ok and e.plan.applied == 0


@pytest.mark.parametrize(("name", "data"), all_valid(), ids=[n for n, _ in all_valid()])
def test_approving_every_existing_value_is_byte_identical(name: str, data: bytes) -> None:
    """'Approve existing response' writes the identical value; no-op writes must not touch bytes."""
    L = load(data)
    values = {}
    for i, q in enumerate(L.extraction.questions):
        slots = {}
        for slot, target in q.targets.items():
            rec = L.parsed.records[target["ordinal"]]
            if target["field"] < len(rec.values):
                slots[slot] = rec.values[target["field"]].replace("\r\n", "\n").replace("\r", "\n")
        values[i] = slots
    e = export(L, values)
    assert sha(e.data) == sha(data), e.plan.issues
    assert e.report.ok
    assert e.plan.applied == 0  # every write was recognised as a no-op, not rewritten identically


@settings(max_examples=150, deadline=None)
@given(csv_document(min_rows=2))
def test_generated_documents_round_trip(doc: tuple[str, list[list[str]]]) -> None:
    text, _ = doc
    data = ("ID,Question,Response\n" + text).encode()
    from sqp.core.format_port import SourceInput

    from .helpers import ADAPTER, LIMITS

    profile = {"encoding": "utf-8", "delimiter": ","}
    parsed = ADAPTER.parse(SourceInput(data, "g.csv"), profile, LIMITS)
    mapping = {
        "header_row": 0,
        "roles": ["question_id", "question_text", "response"],
        "write_authorized": [2],
    }
    from .helpers import Loaded

    L = Loaded(SourceInput(data, "g.csv"), parsed, mapping, ADAPTER.extract(parsed, mapping))
    e = export(L)
    assert e.data == data and e.report.ok


def test_noop_keeps_bytes_that_a_rewrite_would_change() -> None:
    """Cases where re-encoding the same value would change bytes: unquoted surrounding spaces (a rewrite
    would quote them) and a CRLF inside a field of an LF-convention file (a rewrite would use LF)."""
    data = b'ID,Question,Response,Comments\n1,Q?, Yes ,"line one\r\nline two"\n2,R?,,"a\nb"\n'
    L = load(
        data,
        mapping={
            "header_row": 0,
            "roles": ["question_id", "question_text", "response", "explanation"],
            "write_authorized": [2, 3],
        },
    )
    assert L.parsed.profile["multiline_newline"] in ("LF", "CRLF")
    e = export(L, {0: {"choice": " Yes ", "text": "line one\nline two"}})
    assert e.data == data
    assert e.plan.applied == 0
