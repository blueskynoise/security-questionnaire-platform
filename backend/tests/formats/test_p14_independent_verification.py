"""Property 14: post-export verification that only authorized fields changed (V9-V11), with an
independent re-read through Python's csv module; and the verifier really catches corruption."""

from __future__ import annotations

from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from sqp.core.format_port import ExportArtifact, FieldWrite

from .corpus import all_valid, read
from .helpers import ADAPTER, export, load

SAFE_TEXT = st.text(st.characters(codec="utf-8", exclude_categories=("Cs", "Cc")), max_size=30).filter(
    lambda s: not s.startswith(("=", "@", "+", "-"))
)


@pytest.mark.parametrize(("name", "data"), all_valid(), ids=[n for n, _ in all_valid()])
@settings(max_examples=8, deadline=None)
@given(st.data())
def test_random_authorized_writes_verify_on_every_fixture(name: str, data: bytes, d: st.DataObject) -> None:
    L = load(data)
    qs = L.extraction.questions
    if not qs:
        return
    picks = d.draw(st.lists(st.integers(0, len(qs) - 1), max_size=6, unique=True))
    enc = L.parsed.profile["encoding"]
    values = {}
    for i in picks:
        slots = {}
        for slot in qs[i].targets:
            v = d.draw(SAFE_TEXT)
            try:
                v.encode(enc)
            except UnicodeEncodeError:
                continue
            slots[slot] = v
        values[i] = slots
    e = export(L, values, confirm_structural_extensions=True)
    assert e.blocking() == []
    assert e.report.ok, (name, e.report.issues)
    assert e.report.checks == {"V9": True, "V10": True, "V11": True, "V11_independent": True}


def _plan(data: bytes):  # type: ignore[no-untyped-def]
    L = load(data)
    q = L.extraction.questions[0]
    writes = [FieldWrite("q0", "text", q.targets["text"], "approved value")]
    plan = ADAPTER.plan_export(L.parsed, L.mapping, writes, {})
    return L, plan


def test_verifier_detects_byte_change_outside_spans() -> None:
    data = read("corpus", "utf8.csv")
    L, plan = _plan(data)
    good = ADAPTER.render(L.src, plan).data
    assert good is not None
    corrupted = good.replace(b"Do you encrypt", b"Do you ENCRYPT")
    report = ADAPTER.verify(L.src, ExportArtifact("text/csv", data=corrupted), plan)
    assert not report.ok and not report.checks["V10"]


def test_verifier_detects_wrong_written_value() -> None:
    data = read("corpus", "utf8.csv")
    L, plan = _plan(data)
    splices = plan.opaque["splices"]
    bad = [replace(splices[0], data=b"tampered value")]
    plan.opaque["splices"] = bad
    out = ADAPTER.render(L.src, plan).data
    plan.opaque["splices"] = splices  # verify against what should have been written
    report = ADAPTER.verify(L.src, ExportArtifact("text/csv", data=out), plan)
    assert not report.ok


def test_verifier_detects_structure_change() -> None:
    data = read("corpus", "utf8.csv")
    L, plan = _plan(data)
    out = ADAPTER.render(L.src, plan).data
    assert out is not None
    report = ADAPTER.verify(L.src, ExportArtifact("text/csv", data=out + b"extra,row\r\n"), plan)
    assert not report.ok


def test_write_to_unauthorized_field_is_blocked_v5() -> None:
    L = load(read("corpus", "utf8.csv"))
    q = L.extraction.questions[0]
    target = dict(q.targets["text"], field=1)  # the question text column
    plan = ADAPTER.plan_export(L.parsed, L.mapping, [FieldWrite("q0", "text", target, "x")], {})
    assert [i.check for i in plan.issues if i.severity == "block"] == ["V5"]
    assert plan.applied == 0
    # A header or non-question record is refused too.
    plan = ADAPTER.plan_export(
        L.parsed, L.mapping, [FieldWrite("q0", "text", {"ordinal": 0, "field": 3}, "x")], {}
    )
    assert [i.check for i in plan.issues if i.severity == "block"] == ["V5"]


def test_ragged_short_record_needs_structural_extension_confirmation() -> None:
    L = load(read("corpus", "ragged.csv"))
    e = export(L, {0: {"choice": "Yes", "text": "added"}})
    assert "structural_extension" in e.blocking()
    e = export(L, {0: {"choice": "Yes", "text": "added"}}, confirm_structural_extensions=True)
    assert e.report.ok and e.data.splitlines()[1] == b"1,Short row?,Yes,added"
