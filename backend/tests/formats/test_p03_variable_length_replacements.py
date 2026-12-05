"""Property 3: several replacements of different byte lengths in one export."""

from __future__ import annotations

from .helpers import csv_rows, export, load

DATA = (
    b"ID,Question,Response,Comments\r\n"
    b"1,First?,Yes,a fairly long existing explanation that will shrink\r\n"
    b"2,Second?,No,x\r\n"
    b"3,Third?,,\r\n"
    b"4,Fourth?,Partial,to be emptied\r\n"
)


def test_shorter_longer_empty_and_cleared_in_one_export() -> None:
    L = load(
        DATA,
        mapping={
            "header_row": 0,
            "roles": ["question_id", "question_text", "response", "explanation"],
            "write_authorized": [2, 3],
        },
    )
    e = export(
        L,
        {
            0: {"choice": "No", "text": "short"},  # shorter
            1: {"choice": "Yes", "text": "a much, much longer explanation with a comma"},  # longer + quoting
            2: {"choice": "Yes", "text": "now filled"},  # empty -> non-empty
            3: {"choice": "", "text": ""},  # non-empty -> empty
        },
    )
    assert e.report.ok
    assert csv_rows(e.data, "utf-8") == [
        ["ID", "Question", "Response", "Comments"],
        ["1", "First?", "No", "short"],
        ["2", "Second?", "Yes", "a much, much longer explanation with a comma"],
        ["3", "Third?", "Yes", "now filled"],
        ["4", "Fourth?", "", ""],
    ]
    assert e.data.count(b"\r\n") == DATA.count(b"\r\n")
