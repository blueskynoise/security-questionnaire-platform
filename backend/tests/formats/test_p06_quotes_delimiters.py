"""Property 6: escaped quotes and embedded delimiters."""

from __future__ import annotations

import pytest

from .corpus import read
from .helpers import csv_rows, export, load


def test_values_with_quotes_and_delimiters_are_quoted_and_doubled() -> None:
    L = load(read("corpus", "quotes-delims.csv"))
    assert L.parsed.records[1].values[1] == 'She said "yes", then "no"'
    assert L.parsed.records[3].values[1] == '5" screen'  # literal quote inside an unquoted field
    value = 'He said "maybe", then left; a|b\tc'
    e = export(L, {0: {"choice": "Yes", "text": value}})
    assert e.report.ok
    assert csv_rows(e.data, "utf-8")[1][3] == value
    assert b'"He said ""maybe"", then left; a|b\tc"' in e.data


@pytest.mark.parametrize(("name", "delim"), [("semicolon.csv", ";"), ("tab.csv", "\t"), ("pipe.csv", "|")])
def test_value_containing_the_files_delimiter(name: str, delim: str) -> None:
    L = load(read("corpus", name))
    value = f"one{delim}two{delim}three"
    e = export(L, {0: {"choice": "Yes", "text": value}})
    assert e.report.ok
    assert csv_rows(e.data, "utf-8", delim)[1][3] == value


def test_originally_quoted_field_stays_quoted() -> None:
    L = load(read("corpus", "quoted-everything.csv"))
    e = export(L, {0: {"choice": "Yes", "text": "plain"}})
    assert b'"1","Encrypted?","Yes","plain"' in e.data


def test_surrounding_whitespace_is_quoted() -> None:
    """11 §5.3: values with leading or trailing whitespace are quoted, so tools that trim unquoted fields
    still see the approved value."""
    L = load(read("corpus", "utf8.csv"))
    e = export(L, {0: {"choice": " Yes", "text": "trailing "}})
    assert b'," Yes","trailing "\r\n' in e.data
