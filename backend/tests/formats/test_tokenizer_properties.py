"""Tokenizer properties (11 §3.2): reconstruction identity, value agreement with csv.reader, spans."""

from __future__ import annotations

import csv
import io

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from sqp.core.format_port import FormatError
from sqp.formats.csv.tokenizer import tokenize

from .strategies import csv_document

ENCODINGS = ["utf-8", "utf-16-le", "utf-16-be"]


def reconstruct(data: bytes, records: list) -> bytes:  # type: ignore[type-arg]
    out = bytearray()
    for r in records:
        out += data[r.start : r.term_end]
    return bytes(out)


@settings(max_examples=400, deadline=None)
@given(st.text(st.sampled_from(list('ab,;"\r\n\t|é😀 ')), max_size=60), st.sampled_from(ENCODINGS))
def test_reconstruction_identity_or_located_failure(text: str, encoding: str) -> None:
    """Arbitrary text either tokenizes into records whose bytes concatenate to the input, or fails with a
    location; it never silently loses or invents bytes."""
    data = text.encode(encoding)
    try:
        records = list(tokenize(text, delimiter=",", encoding=encoding))
    except FormatError as exc:
        assert exc.problem.byte_offset is not None and 0 <= exc.problem.byte_offset <= len(data)
        return
    assert reconstruct(data, records) == data
    # Records are contiguous.
    pos = 0
    for r in records:
        assert r.start == pos
        pos = r.term_end
    assert pos == len(data)


@settings(max_examples=300, deadline=None)
@given(csv_document(), st.sampled_from(ENCODINGS + ["utf-8-bom"]))
def test_values_agree_with_csv_reader_and_spans_hold_tokens(
    doc: tuple[str, list[list[str]]], enc: str
) -> None:
    text, rows = doc
    bom = b"\xef\xbb\xbf" if enc == "utf-8-bom" else b""
    encoding = "utf-8" if enc == "utf-8-bom" else enc
    data = bom + text.encode(encoding)
    records = list(tokenize(text, delimiter=",", encoding=encoding, base=len(bom)))
    ours = [list(r.values) for r in records]
    assert ours == rows
    theirs = [r or [""] for r in csv.reader(io.StringIO(text, newline=""))]
    assert ours == theirs
    for r in records:
        for f in r.fields:
            token = data[f.start : f.end].decode(encoding)
            if f.quoted:
                assert token.startswith('"') and token.endswith('"')
                assert token[1:-1].replace('""', '"') == f.value
            else:
                assert token == f.value
    assert reconstruct(data, records) == data[len(bom) :]


@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
@settings(max_examples=100, deadline=None)
@given(data=st.data())
def test_every_delimiter(delimiter: str, data: st.DataObject) -> None:
    text, rows = data.draw(csv_document(delimiter=delimiter))
    records = list(tokenize(text, delimiter=delimiter, encoding="utf-8"))
    assert [list(r.values) for r in records] == rows


def test_terminators_recorded_per_record() -> None:
    text = "a\r\nb\nc\rd"
    records = list(tokenize(text, delimiter=",", encoding="utf-8"))
    assert [r.terminator for r in records] == ["\r\n", "\n", "\r", ""]


def test_values_are_never_coerced() -> None:
    text = "007,1E5,2024-01-02,0012.50,TRUE, 1 \n"
    (r,) = tokenize(text, delimiter=",", encoding="utf-8")
    assert r.values == ("007", "1E5", "2024-01-02", "0012.50", "TRUE", " 1 ")
