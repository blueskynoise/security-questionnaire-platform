"""09 M2 acceptance: import each fictional template, answer every question manually, approve, export.

Golden diff, read back with the standard library: every changed cell is a write-authorized field of a
question record holding exactly that question's approved value; nothing else changes. Short records
may only grow by empty fields up to the written column, and only when the operator confirmed it.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.m2_helpers import TEMPLATES, bulk_approve, export_bytes, import_with, questions, rows, save_ok
from tests.test_m2_invariants import CASES


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_question_answered_approved_and_exported(name: str, admin_client: Any) -> None:
    fix, header_row, writable = CASES[name]
    path = TEMPLATES / name
    c = admin_client
    qn = import_with(c, path, mapping_edit=fix)["questionnaire_id"]
    qs = questions(c, qn)
    assert qs

    expected: dict[int, dict[str, str | None]] = {}
    saved = []
    for q in qs:
        allowed = (q["constraints"].get("choice") or {}).get("allowed_values")
        choice = allowed[q["ordinal"] % len(allowed)] if allowed and "choice" in q["slots"] else None
        if choice is None and "choice" in q["slots"] and q["current"]:
            choice = q["current"]["choice"]  # keep the file's response: an empty one would block (review M1)
        text = f"Answer for row {q['ordinal'] + 1} – reviewed annually, evidence on request."
        saved.append(save_ok(c, q, text, choice))
        expected[q["ordinal"]] = {"choice": choice, "text": text}
    body = bulk_approve(c, qn, saved)
    assert len(body["approved"]) == len(qs) and not body["skipped"]

    data, plan = export_bytes(c, qn, "completed", confirm_structural_extensions=True)
    assert not [i for i in plan["issues"] if i["severity"] == "block"]
    assert plan["filename"] == name  # completed: the original name, no WORKING marker
    before, after = rows(path.read_bytes()), rows(data)
    assert len(before) == len(after)
    written = 0
    for r_i, (b, a) in enumerate(zip(before, after, strict=True)):
        if len(a) != len(b):
            # Structural extension: only for a question record, only empty padding before the value.
            assert r_i in expected and len(a) > len(b), (name, r_i)
            assert all(x == "" for x in a[len(b) : max(writable)]), (name, r_i)
        padded = b + [""] * (len(a) - len(b))
        for col, (x, y) in enumerate(zip(padded, a, strict=True)):
            if x == y:
                continue
            assert r_i > header_row and col in writable and r_i in expected, (name, r_i, col)
            assert y.replace("\r\n", "\n") == expected[r_i][writable[col]], (name, r_i, col)
            written += 1
    # Every authorized slot of every question was written (or already held the same value).
    for ordinal, vals in expected.items():
        for col, slot in writable.items():
            if vals[slot] and col < len(after[ordinal]):
                assert after[ordinal][col] == vals[slot], (name, ordinal, col)
    assert written >= len(qs)
