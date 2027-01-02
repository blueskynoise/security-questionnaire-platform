"""Adding many questions by hand, and resolving many without an answer (the manual questionnaire path)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.models import Event, Question
from tests.m2_helpers import TEMPLATES, import_with, questions, save_ok


def _manual(c: Any) -> str:
    r = c.post("/api/questionnaires", json={"title": "Manual (synthetic)", "customer_name": "Example Co."})
    return r.json()["id"]  # type: ignore[no-any-return]


def _paste(c: Any, qn: str, n: int, **extra: Any) -> Any:
    rows = [
        {"text": f"Question {i}?", "section": "Access" if i < 2 else None, "vendor_question_id": f"A-{i}"}
        for i in range(n)
    ]
    return c.post(f"/api/questionnaires/{qn}/questions/bulk", json={"questions": rows, **extra})


def test_pasted_questions_are_added_in_order_and_audited(admin_client: Any, db: Session) -> None:
    c = admin_client
    qn = _manual(c)
    assert c.post(f"/api/questionnaires/{qn}/questions", json={"text": "First?"}).status_code == 201
    r = _paste(c, qn, 3)
    assert r.status_code == 201, r.text
    got = questions(c, qn)
    assert [q["text"] for q in got] == ["First?", "Question 0?", "Question 1?", "Question 2?"]
    assert [q["section"] for q in got] == [None, "Access", "Access", None]
    assert [q["vendor_question_id"] for q in got] == [None, "A-0", "A-1", "A-2"]
    assert not any(q["is_follow_up"] for q in got)
    assert len({q["display_id"] for q in got}) == 4
    ids = [str(i) for i in db.scalars(select(Question.id).where(Question.questionnaire_id == qn))]
    added = db.scalars(select(Event).where(Event.type == "question.added", Event.subject_id.in_(ids)))
    assert len(list(added)) == 4


def test_a_blank_question_rejects_the_whole_paste(admin_client: Any) -> None:
    c = admin_client
    qn = _manual(c)
    body = {"questions": [{"text": "Fine?"}, {"text": "   "}]}
    r = c.post(f"/api/questionnaires/{qn}/questions/bulk", json=body)
    assert r.status_code == 422
    assert questions(c, qn) == []


def test_an_imported_questionnaire_takes_follow_ups_only(admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, TEMPLATES / "kestrel-assurance.csv", title="Imported")["questionnaire_id"]
    before = questions(c, qn)
    assert _paste(c, qn, 2).status_code == 409
    assert _paste(c, qn, 2, is_follow_up=True).status_code == 201
    after = questions(c, qn)
    assert len(after) == len(before) + 2
    assert all(q["is_follow_up"] and not q["slots"] for q in after[-2:])


def test_many_questions_are_marked_at_once_and_conflicts_are_reported(admin_client: Any) -> None:
    c = admin_client
    qn, other = _manual(c), _manual(c)
    _paste(c, qn, 4)
    _paste(c, other, 1)
    a, b, stale, done = questions(c, qn)
    elsewhere = questions(c, other)[0]
    save_ok(c, stale, "Changed after the list was read.")
    c.post(f"/api/questions/{done['id']}/status", json={"status": "restricted", "revision": done["revision"]})
    r = c.post(
        f"/api/questionnaires/{qn}/statuses",
        json={
            "status": "not_applicable",
            "items": [
                {"question_id": q["id"], "revision": q["revision"]} for q in (a, b, stale, done, elsewhere)
            ],
        },
    )
    assert r.status_code == 200, r.text
    assert {q["id"] for q in r.json()["changed"]} == {a["id"], b["id"]}
    assert {s["question_id"]: s["code"] for s in r.json()["skipped"]} == {
        stale["id"]: "stale",
        done["id"]: "stale",
        elsewhere["id"]: "not_found",
    }
    assert [q["status"] for q in questions(c, qn)] == [
        "not_applicable",
        "not_applicable",
        "drafted",
        "restricted",
    ]
    assert questions(c, other)[0]["status"] == "open"
