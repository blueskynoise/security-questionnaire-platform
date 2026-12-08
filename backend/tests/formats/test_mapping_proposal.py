"""Template discovery: header row, role proposals, fingerprints, constraints (11 §4)."""

from __future__ import annotations

from sqp.core.format_port import MappingProposal, SourceInput

from .corpus import read
from .helpers import ADAPTER, LIMITS, load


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


def _proposal(text: str) -> MappingProposal:
    src = SourceInput(text.encode(), "t.csv")
    return ADAPTER.propose_mapping(ADAPTER.parse(src, ADAPTER.detect(src, LIMITS).profile, LIMITS))


def test_a_lone_answer_column_of_sentences_is_proposed_as_the_explanation() -> None:
    p = _proposal(
        "#,Question,Answer\r\n"
        "1,Do you encrypt data at rest?,Yes. All customer data is encrypted with AES-256 managed in KMS.\r\n"
        "2,Do you run penetration tests?,Yes. An external firm tests the platform every year.\r\n"
        "3,Is MFA enforced?,Yes. MFA is enforced for every employee through our identity provider.\r\n"
    )
    assert [c.role for c in p.columns] == ["question_id", "question_text", "explanation"]
    assert p.confident


def test_a_lone_answer_column_of_picks_stays_the_response() -> None:
    p = _proposal("#,Question,Answer\r\n1,Encrypted at rest?,Yes\r\n2,Pen tested?,No\r\n3,MFA?,Yes\r\n")
    assert p.columns[2].role == "response"


def test_an_answer_column_with_an_unknown_header_is_recognized_from_its_values() -> None:
    p = _proposal(
        "Seq,Question,Vendor pick\r\n"
        "1,Do you encrypt data at rest for every customer?,Yes\r\n"
        "2,Do you run annual penetration tests on the platform?,No\r\n"
        "3,Is multi-factor authentication enforced for all staff?,N/A\r\n"
    )
    assert p.header_row == 0
    assert [c.role for c in p.columns][1:] == ["question_text", "response"]


def test_a_sheet_with_no_questions_is_never_confident() -> None:
    p = _proposal(
        "SKU,Description,Unit price,Currency\r\nA-100,Atlas seat,12.00,EUR\r\nB-200,Beacon seat,9.00,EUR\r\n"
    )
    assert not p.confident
