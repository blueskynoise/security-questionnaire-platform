"""Odd and very long input in search and in the checks on wording."""

from __future__ import annotations

import time
from typing import Any

import pytest

from sqp.core import search_terms
from sqp.normalization import topics
from sqp.normalization.features import extract
from tests.test_library import MFA, PEN_QUARTER, PEN_YEAR, REST, Library
from tests.test_library import lib as lib  # noqa: PLC0414
from tests.test_library import settings as settings  # noqa: PLC0414

ODD = [
    "1.2",
    "..",
    "a.b.c",
    "'",
    "''",
    "'; drop table person; --",
    "a & b | !c",
    ":*",
    "a:*b",
    "<->",
    "\\",
    "%",
    "_",
    "%%%",
    "(",
    ")",
    "((",
    "*",
    "é ü ß",
    "漢字",
    "🙂",
    "a" * 300,
    "- -",
    "\u200b",
    "a\u0000b",
    '"',
    '"x',
    "AES-256",
    "tls1.2",
    "1.",
    ".1",
    "a.",
    "the",
    "x\ty\n",
    "!",
    "&",
    "|",
    "NULL",
    "\ud7ff",
    "٣",
    "ﬁ",
]


def test_odd_searches_are_answered(lib: Library) -> None:
    for n, more in (("a", PEN_YEAR), ("b", PEN_QUARTER), ("c", REST)):
        lib.add(n, MFA, more)
    lib.build()
    bad: list[Any] = []
    for path in ("/api/search", "/api/history/search", "/api/history/topics", "/api/knowledge"):
        for q in ODD:
            try:
                r = lib.c.get(path, params={"q": q})
            except Exception as exc:  # noqa: BLE001
                bad.append((path, q, type(exc).__name__, str(exc)[:120]))
                continue
            if r.status_code >= 500:
                bad.append((path, q, r.status_code))
    assert not bad


@pytest.mark.parametrize(
    "text",
    ["a", " ", "1.", "a ", "-", "every ", "12 ", "aes ", "a.b", "1,1", "Customer-", "not ", "A B "],
)
def test_no_pattern_runs_away(text: str) -> None:
    text *= 32_767 // len(text)  # the most one spreadsheet cell holds
    spent = {}
    for name, f in {
        "terms": search_terms.parse,
        "measures": topics.measures,
        "numbers": topics._numbers,
        "extract": extract,
    }.items():
        t = time.monotonic()
        f(text)
        spent[name] = round(time.monotonic() - t, 2)
    assert max(spent.values()) < 5, spent
