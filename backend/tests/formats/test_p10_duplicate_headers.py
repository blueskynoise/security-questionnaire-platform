"""Property 10: duplicate header names — columns are identified by index, not name."""

from __future__ import annotations

from .corpus import read
from .helpers import csv_rows, export, load


def test_duplicate_header_names_are_distinct_columns() -> None:
    L = load(read("corpus", "duplicate-headers.csv"))
    header = L.parsed.records[0].values
    assert header.count("Comments") == 2
    # Operator maps the SECOND "Comments" (index 4) as the explanation; the first is the customer's.
    mapping = {
        "header_row": 0,
        "roles": ["question_id", "question_text", "vendor_metadata", "response", "explanation"],
        "write_authorized": [3, 4],
    }
    L = load(read("corpus", "duplicate-headers.csv"), mapping=mapping)
    e = export(L, {0: {"choice": "Yes", "text": "vendor reply"}})
    rows = csv_rows(e.data, "utf-8")
    assert rows[1] == ["1", "Q?", "customer note", "Yes", "vendor reply"]


def test_fingerprint_includes_duplicates_in_order() -> None:
    from sqp.formats.csv.mapping import fingerprint

    a = fingerprint(",", 0, ("ID", "Comments", "Comments"))
    b = fingerprint(",", 0, ("ID", "Comments"))
    c = fingerprint(",", 0, ("Comments", "ID", "Comments"))
    assert len({a, b, c}) == 3
