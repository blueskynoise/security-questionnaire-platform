"""Property 12: malformed or ambiguous structures are surfaced with a location, never partially imported."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from sqp.core.format_port import FormatError, Limits, SourceInput

from .corpus import MANIFEST, read
from .helpers import ADAPTER, LIMITS


@pytest.mark.parametrize(("name", "code"), sorted(MANIFEST["malformed"].items()))
def test_malformed_file_rejected_with_reason(name: str, code: str) -> None:
    data = read("malformed", name)
    with pytest.raises(FormatError) as exc:
        ADAPTER.detect(SourceInput(data, name), LIMITS)
    assert exc.value.problem.code == code
    if code in ("unterminated_quote", "nul_byte", "backslash_escape", "text_after_closing_quote"):
        assert exc.value.problem.byte_offset is not None and exc.value.problem.line == 2


def test_failure_late_in_file_rejects_the_whole_document() -> None:
    good = "ID,Question,Response\n" + "".join(f"{i},Question {i}?,\n" for i in range(500))
    data = (good + '501,"never closed,\n').encode()
    with pytest.raises(FormatError) as exc:
        ADAPTER.detect(SourceInput(data, "late.csv"), LIMITS)
    assert exc.value.problem.code == "unterminated_quote" and exc.value.problem.line == 502
    with pytest.raises(FormatError):
        ADAPTER.parse(SourceInput(data, "late.csv"), {"encoding": "utf-8", "delimiter": ","}, LIMITS)


def test_ambiguous_delimiter_needs_confirmation() -> None:
    data = b"a;b,c\n1;2,3\n"
    d = ADAPTER.detect(SourceInput(data, "amb.csv"), LIMITS)
    assert "delimiter_ambiguous" in d.needs_confirmation


def test_safety_limits_are_enforced() -> None:
    data = b"ID,Question\n" + b"1,q\n" * 50
    with pytest.raises(FormatError) as exc:
        ADAPTER.detect(SourceInput(data, "big.csv"), Limits(max_records=10))
    assert exc.value.problem.code == "limit_exceeded"
    with pytest.raises(FormatError) as exc:
        ADAPTER.detect(SourceInput(data, "big.csv"), Limits(max_bytes=100))
    assert exc.value.problem.code == "limit_exceeded"


@settings(max_examples=300, deadline=None)
@given(st.binary(max_size=200))
def test_arbitrary_bytes_never_crash(data: bytes) -> None:
    """Fuzz: any byte string either imports or fails with a FormatError — never another exception."""
    try:
        d = ADAPTER.detect(SourceInput(data, "fuzz.csv"), LIMITS)
        parsed = ADAPTER.parse(SourceInput(data, "fuzz.csv"), d.profile, LIMITS)
    except FormatError:
        return
    p = ADAPTER.propose_mapping(parsed)
    assert p.header_row >= 0
