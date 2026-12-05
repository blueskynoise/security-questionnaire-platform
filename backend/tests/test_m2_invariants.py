"""INV-9, INV-13, INV-14 and INV-15 over every fictional template, through the real API.

Each template gets a seeded random mix of question states (untouched, prefilled, draft, approved,
approved-then-redrafted, N/A, restricted), including formula-like and bullet-list answers. The
working export is then compared cell by cell with the original using the standard-library reader:
- every changed cell is a write-authorized field of a question record and holds exactly the approved
  value of that question (INV-13, INV-15);
- no draft text and no prefilled-but-unapproved value is ever written (INV-15);
- app-written formula-like values appear only with an approver's acknowledgment, and customer fields
  are never modified, formula-like or not (INV-9);
- with nothing approved, the export is the original byte for byte (INV-14).
"""

from __future__ import annotations

import random
from typing import Any

import pytest

from tests.conftest import create_login_person, login_ready, new_client
from tests.m2_helpers import (
    TEMPLATES,
    approve_ok,
    export,
    export_bytes,
    import_with,
    questions,
    rows,
    save_ok,
)
from tests.test_m2_workflow import _larkspur_fix, _tamarack_fix

CASES = {
    "kestrel-assurance.csv": (None, 3, {3: "choice", 4: "text"}),
    "larkspur-tprm.csv": (_larkspur_fix, 0, {3: "choice", 4: "text"}),
    "meridian-vendor-review.csv": (None, 0, {4: "choice", 5: "text"}),
    "quillon-security-survey.csv": (None, 0, {2: "text"}),
    "tamarack-supplier-assessment.csv": (_tamarack_fix, 0, {4: "choice", 5: "text"}),
}
SAMPLE = 60  # questions touched per template (the rest stay untouched)


def _value(rng: random.Random, i: int) -> str:
    return rng.choice(
        [
            f"Reviewed quarterly; evidence {i} available on request.",
            f"- Encryption at rest\n- Encryption in transit (item {i})",
            f"=SUM(A{i}:B{i})",  # formula-like: needs an acknowledgment
            f'Policy "v{i}", approved by the board; see section {i}.',
            f"  Leading and trailing spaces {i}  ",
        ]
    )


@pytest.mark.parametrize("name", sorted(CASES))
def test_exports_write_only_approved_values_into_authorized_fields(
    name: str, app: Any, admin_client: Any
) -> None:
    fix, header_row, writable = CASES[name]
    path = TEMPLATES / name
    c = admin_client
    qn = import_with(c, path, mapping_edit=fix)["questionnaire_id"]
    original = path.read_bytes()

    data, _ = export_bytes(c, qn, "working")
    assert data == original  # INV-14: nothing approved, nothing written

    create_login_person(c, "inv-approver@example.test", ["approver"], password="approver long pass 99")
    approver = new_client(app)
    login_ready(approver, "inv-approver@example.test", "approver long pass 99")

    rng = random.Random(name)
    width = len(rows(original)[header_row])
    short = {i for i, r in enumerate(rows(original)) if len(r) < width}  # covered by the extension test
    qs = [q for q in questions(c, qn) if q["ordinal"] not in short]
    expected: dict[int, dict[str, str | None]] = {}  # ordinal -> approved values
    forbidden: dict[int, set[str]] = {}  # ordinal -> values that must not be written
    untouched: set[int] = set()  # prefilled (or empty) and never approved: the row must not change
    for q in rng.sample(qs, min(SAMPLE, len(qs))):
        allowed = (q["constraints"].get("choice") or {}).get("allowed_values")
        choice = rng.choice(allowed) if allowed and "choice" in q["slots"] else None
        if choice is None and "choice" in q["slots"] and q["current"]:
            choice = q["current"]["choice"]  # keep the file's response: an empty one would now block (M1)
        state = rng.choice(["draft", "approved", "approved", "redrafted", "na", "restricted", "prefilled"])
        if state in ("na", "restricted"):
            status = "not_applicable" if state == "na" else "restricted"
            r = c.post(f"/api/questions/{q['id']}/status", json={"status": status, "revision": q["revision"]})
            assert r.status_code == 200
            continue
        if state == "prefilled":
            untouched.add(q["ordinal"])
            continue
        text = _value(rng, q["ordinal"])
        q = save_ok(c, q, text, choice)
        if state == "draft":
            forbidden.setdefault(q["ordinal"], set()).add(text)
            continue
        q = approve_ok(c, q)
        if text.startswith("="):
            ack = {"slot": "text", "kind": "formula", "reason": "Customer template expects this exact text"}
            if "text" in q["slots"]:
                assert approver.post(f"/api/questions/{q['id']}/acknowledgments", json=ack).status_code == 201
        if state == "redrafted":
            r = c.post(f"/api/questions/{q['id']}/reopen", json={"revision": q["revision"]})
            q = r.json()["question"]
            draft = f"Unapproved rewrite {q['ordinal']}"
            save_ok(c, q, draft, choice)
            forbidden.setdefault(q["ordinal"], set()).add(draft)
            continue
        expected[q["ordinal"]] = {"choice": choice, "text": text}

    data, body = export_bytes(c, qn, "working")
    assert not [i for i in body["issues"] if i["severity"] == "block"]
    before, after = rows(original), rows(data)
    assert len(before) == len(after)
    for r_i in untouched:
        assert after[r_i] == before[r_i], (name, r_i, "prefilled row changed")
    for r_i, (b, a) in enumerate(zip(before, after, strict=True)):
        assert len(b) == len(a)
        for col, (x, y) in enumerate(zip(b, a, strict=True)):
            if x == y:
                continue
            # INV-13 / INV-15: a changed cell is an authorized field holding the approved value.
            assert r_i > header_row and col in writable, (name, r_i, col)
            assert r_i in expected, (name, r_i, "changed without an approval")
            slot = writable[col]
            want = expected[r_i][slot]
            assert want is not None and y.replace("\r\n", "\n").replace("\r", "\n") == want, (name, r_i, col)
        for bad in forbidden.get(r_i, set()):
            assert bad not in b  # draft texts are generated, never already in the file
            assert bad not in a, (name, r_i, "unapproved text exported")
    # Every approved value with a target was written (or was already identical).
    for ordinal, vals in expected.items():
        for col, slot in writable.items():
            if vals[slot]:
                got = after[ordinal][col].replace("\r\n", "\n").replace("\r", "\n")
                assert got == vals[slot], (name, ordinal, col)


def test_formula_like_values_never_leave_without_acknowledgment(admin_client: Any) -> None:
    """INV-9 for every trigger character the policy treats as executable."""
    c = admin_client
    qn = import_with(c, TEMPLATES / "quillon-security-survey.csv")["questionnaire_id"]
    qs = questions(c, qn)
    values = [
        "=1+1",
        "+A1",
        "-SUM(A1:A3)",
        "@cmd",
        "\t=1+1",
        "\r=1+1",
        "+1-2",
        "+2+5+cmd|' /C calc'!A0",  # review H1
        "-2+3+cmd|' /C calc'!A0",
        "--A1",
        '-"a"&"b"',
    ]
    for q, v in zip(qs, values, strict=False):
        approve_ok(c, save_ok(c, q, v))
    r = export(c, qn, "working")
    assert r.status_code == 422
    blocked = {i["question"] for i in r.json()["issues"] if i["check"] == "V7" and i["severity"] == "block"}
    assert len(blocked) == len(values)


def test_customer_formula_fields_are_never_modified(admin_client: Any) -> None:
    c = admin_client
    path = TEMPLATES / "tamarack-supplier-assessment.csv"
    qn = import_with(c, path, mapping_edit=_tamarack_fix)["questionnaire_id"]
    qs = questions(c, qn)
    for q in qs[:120]:
        save_ok(c, q, "Approved explanation", "Yes")
    for q in questions(c, qn)[:120]:
        approve_ok(c, q)
    data, body = export_bytes(c, qn, "working")
    before, after = rows(path.read_bytes()), rows(data)
    formula_cells = [(i, 3) for i, r in enumerate(before) if len(r) > 3 and r[3].startswith("=")]
    assert formula_cells
    assert all(after[i][j] == before[i][j] for i, j in formula_cells)
    notice = [i for i in body["issues"] if i["check"] == "customer_formula"][0]
    assert notice["severity"] == "info" and notice["detail"]["count"] == len(formula_cells)


def test_short_record_write_needs_confirmed_structural_extension(admin_client: Any) -> None:
    c = admin_client
    path = TEMPLATES / "tamarack-supplier-assessment.csv"
    qn = import_with(c, path, mapping_edit=_tamarack_fix)["questionnaire_id"]
    before = rows(path.read_bytes())
    q = next(q for q in questions(c, qn) if len(before[q["ordinal"]]) < 7)
    approve_ok(c, save_ok(c, q, "Answered on a short row"))
    r = export(c, qn, "working")
    assert r.status_code == 422
    assert [i["check"] for i in r.json()["issues"] if i["severity"] == "block"] == ["structural_extension"]
    data, body = export_bytes(c, qn, "working", confirm_structural_extensions=True)
    after = rows(data)
    assert after[q["ordinal"]][5] == "Answered on a short row" and len(after[q["ordinal"]]) == 6
    assert [r for i, r in enumerate(after) if i != q["ordinal"]] == [
        r for i, r in enumerate(before) if i != q["ordinal"]
    ]
