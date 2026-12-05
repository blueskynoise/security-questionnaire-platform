"""Property 2: every byte outside written spans is identical (V10), including non-editable fields."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from .corpus import read
from .helpers import export, load


def _check_outside_spans(original: bytes, out: bytes, splices) -> None:  # type: ignore[no-untyped-def]
    pos_o = pos_n = 0
    for s in sorted(splices, key=lambda s: s.start):
        seg = original[pos_o : s.start]
        assert out[pos_n : pos_n + len(seg)] == seg
        pos_n += len(seg) + len(s.data)
        pos_o = s.end
    assert out[pos_n:] == original[pos_o:]


@settings(max_examples=60, deadline=None)
@given(st.data())
def test_random_writes_on_template_change_only_written_spans(data: st.DataObject) -> None:
    original = read("templates", "kestrel-assurance.csv")
    L = load(original)
    n = len(L.extraction.questions)
    picks = data.draw(st.lists(st.integers(0, n - 1), min_size=1, max_size=25, unique=True))
    values = {
        i: {
            "choice": data.draw(st.sampled_from(["Yes", "No", "N/A"])),
            "text": data.draw(
                st.text(st.characters(codec="utf-8", exclude_categories=("Cs", "Cc")), max_size=40)
            ),
        }
        for i in picks
    }
    # Avoid values that V7 would block; formula handling is property-tested separately.
    values = {i: v for i, v in values.items() if not v["text"].startswith(("=", "@", "+", "-", "\t"))}
    e = export(L, values)
    assert e.blocking() == []
    assert e.report.ok, e.report.issues
    _check_outside_spans(original, e.data, e.plan.opaque["splices"])
    # Non-editable fields (ID, domain, question text) decode identically in every record.
    out = load(e.data, mapping=L.mapping)
    for a, b in zip(L.parsed.records, out.parsed.records, strict=True):
        for idx in (0, 1, 2):
            if idx < len(a.values):
                assert a.values[idx] == b.values[idx]


def test_writes_never_touch_customer_columns() -> None:
    original = read("templates", "tamarack-supplier-assessment.csv")
    L = load(original)
    roles = list(L.mapping["roles"])
    # Operator correction: column 5 ("Comments", second) is the vendor explanation; column 3 is customer's.
    roles[3], roles[5] = "vendor_metadata", "explanation"
    mapping = dict(L.mapping, roles=roles, write_authorized=[4, 5])
    L = load(original, mapping=mapping)
    e = export(L, {i: {"choice": "Yes", "text": "Documented in policy SEC-12."} for i in range(0, 50)})
    assert e.report.ok
    out = load(e.data, mapping=mapping)
    for a, b in zip(L.parsed.records, out.parsed.records, strict=True):
        if len(a.values) > 3:
            assert a.values[3] == b.values[3]  # customer comments column untouched
