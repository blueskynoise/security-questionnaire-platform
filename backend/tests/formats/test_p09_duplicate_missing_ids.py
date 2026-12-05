"""Property 9: duplicate and missing question identifiers, and duplicate wording."""

from __future__ import annotations

from .corpus import read
from .helpers import csv_rows, export, load


def test_duplicates_are_separate_questions_answered_at_their_own_position() -> None:
    L = load(read("corpus", "duplicate-ids.csv"))
    qs = L.extraction.questions
    assert [q.vendor_question_id for q in qs] == ["1", "1", None, "2"]
    assert qs[0].text == qs[1].text == "Same wording?"
    codes = {w.code for w in L.extraction.warnings}
    assert {"duplicate_question_ids", "missing_question_ids"} <= codes
    e = export(
        L,
        {
            0: {"choice": "Yes", "text": "first"},
            1: {"choice": "No", "text": "second"},
            2: {"choice": "Yes", "text": "no id"},
        },
    )
    rows = csv_rows(e.data, "utf-8")
    assert rows[1][2:] == ["Yes", "first"]
    assert rows[2][2:] == ["No", "second"]
    assert rows[3][2:] == ["Yes", "no id"]
    assert rows[4][2:] == ["", ""]


def test_template_duplicate_ids_and_wording_map_by_record_position() -> None:
    L = load(read("templates", "quillon-security-survey.csv"))
    qs = L.extraction.questions
    ids = [q.vendor_question_id for q in qs]
    assert len(ids) != len(set(ids))  # duplicates present
    ordinals = [q.ordinal for q in qs]
    assert len(set(ordinals)) == len(ordinals)  # but every question has its own record
    texts = [q.text for q in qs]
    dup = next(t for t in texts if texts.count(t) > 1)
    a, b = [i for i, t in enumerate(texts) if t == dup][:2]
    e = export(L, {a: {"text": "answer A"}, b: {"text": "answer B"}})
    rows = csv_rows(e.data, "utf-8")
    assert rows[qs[a].ordinal][2] == "answer A" and rows[qs[b].ordinal][2] == "answer B"
