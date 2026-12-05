"""Template discovery: header row, role proposals, fingerprints, constraints (11 §4)."""

from __future__ import annotations

from .corpus import read
from .helpers import ADAPTER, load


def test_header_row_found_below_preamble() -> None:
    L = load(read("templates", "kestrel-assurance.csv"))
    assert L.mapping["header_row"] == 3
    assert L.extraction.counts["preamble"] == 3


def test_header_annotation_is_proposed_not_applied_silently() -> None:
    L = load(read("corpus", "header-annotation.csv"))
    p = ADAPTER.propose_mapping(L.parsed)
    assert p.constraints["2"]["allowed_values"] == ["Yes", "No", "N/A"]
    assert p.constraints["2"]["source"] == "header_annotation"


def test_existing_values_are_hints_never_constraints() -> None:
    L = load(read("corpus", "prefilled.csv"))
    p = ADAPTER.propose_mapping(L.parsed)
    resp = next(c for c in p.columns if c.role == "response")
    assert set(resp.hints) == {"Yes", "No"}
    assert str(resp.index) not in p.constraints


def test_per_row_allowed_values() -> None:
    L = load(read("corpus", "per-row-allowed.csv"))
    qs = L.extraction.questions
    assert qs[0].constraints["choice"]["allowed_values"] == ["Yes", "No", "Partial"]
    assert qs[1].constraints["choice"]["allowed_values"] == ["EU", "US", "Other"]
    assert qs[0].constraints["choice"]["source"] == "row"


def test_response_only_free_text_maps_text_to_response() -> None:
    L = load(read("corpus", "response-only.csv"))
    assert set(L.extraction.questions[0].targets) == {"text"}


def test_competing_columns_lower_confidence() -> None:
    L = load(read("templates", "larkspur-tprm.csv"))
    p = ADAPTER.propose_mapping(L.parsed)
    assert not p.confident and "competing_question_text" in p.reasons


def test_prefilled_responses_extracted_as_prefilled() -> None:
    L = load(read("corpus", "prefilled.csv"))
    pre = [q.prefilled for q in L.extraction.questions]
    assert pre[0] == {"choice": "Yes", "text": "Enforced via SSO"}
    assert pre[1] == {"choice": "No", "text": ""}
    assert pre[2] is None


def test_fingerprint_changes_with_any_header_change() -> None:
    a = ADAPTER.fingerprint(load(read("corpus", "utf8.csv")).parsed, 0)[0]
    b = ADAPTER.fingerprint(load(read("corpus", "utf8-bom.csv")).parsed, 0)[0]
    c = ADAPTER.fingerprint(load(read("corpus", "semicolon.csv")).parsed, 0)[0]
    assert a == b  # encoding/BOM is not part of the template identity
    assert a != c  # the delimiter is
