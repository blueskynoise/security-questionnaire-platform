"""Regression tests for the independent M2 review findings (docs/evidence/M2.md, "Code review")."""

from __future__ import annotations

import threading
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqp.analytics.metrics import f8_reimport_outcomes, q6_turnaround
from sqp.core.blobs import BlobStore
from tests.m2_helpers import (
    approve_ok,
    bulk_approve,
    export,
    export_bytes,
    questions,
    rows,
    save_ok,
    upload,
)
from tests.test_metrics import WINDOW, Seq

PREFILLED = (
    b"ID,Question,Response,Explanation\r\n"
    b"Q1,Do you encrypt data at rest?,,Old note from last year\r\n"
    b"Q2,Do you enforce MFA?,,\r\n"
)


def _import(c: Any, data: bytes, name: str, **mapping_edit: Any) -> str:
    up = upload(c, data, name)
    assert up.status_code == 201, up.text
    m = dict(up.json()["proposal"]["mapping"])
    m.update(mapping_edit)
    r = c.post(f"/api/imports/{up.json()['document']['id']}/confirm", json={"mapping": m})
    assert r.status_code == 201, r.text
    return str(r.json()["questionnaire_id"])


# --- M2: an approved answer from a closed list needs a response -------------------------------------


def test_approve_requires_a_choice_when_the_template_lists_allowed_values(admin_client: Any) -> None:
    c = admin_client
    qn = _import(c, PREFILLED, "choice.csv", constraints={"2": {"allowed_values": ["Yes", "No"]}})
    q = questions(c, qn)[1]
    q = save_ok(c, q, "Explanation without a response")
    r = c.post(f"/api/questions/{q['id']}/approve", json={"version_id": q["current"]["id"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "choice_required"
    body = bulk_approve(c, qn, [q])
    assert not body["approved"] and body["skipped"]
    q = save_ok(c, q, "Explanation with a response", "Yes")
    assert approve_ok(c, q)["status"] == "approved"


# --- M1: an approved question never leaves unapproved text beside its answer --------------------------


def test_existing_value_in_an_empty_approved_slot_blocks_or_is_cleared_on_request(admin_client: Any) -> None:
    c = admin_client
    qn = _import(c, PREFILLED, "prefilled.csv")
    q1 = questions(c, qn)[0]
    assert q1["text"] == "Do you encrypt data at rest?"
    approve_ok(c, save_ok(c, q1, "", "Yes"))  # response only; the file's old note stays in Explanation

    plan = c.post(f"/api/questionnaires/{qn}/export-plan", json={"kind": "working"}).json()
    blocks = [i for i in plan["issues"] if i["check"] == "unapproved_existing_value"]
    assert len(blocks) == 1 and blocks[0]["severity"] == "block" and blocks[0]["slot"] == "text"
    assert export(c, qn, "working").status_code == 422

    data, body = export_bytes(c, qn, "working", clear_unapproved_values=True)
    out = rows(data)
    assert out[1] == ["Q1", "Do you encrypt data at rest?", "Yes", ""]
    assert out[2] == ["Q2", "Do you enforce MFA?", "", ""]
    assert out[0] == rows(PREFILLED)[0]


# --- L1: approved content with nowhere to go is reported -----------------------------------------------


def test_approved_text_without_a_target_is_a_warning(admin_client: Any) -> None:
    c = admin_client
    qn = _import(c, PREFILLED, "no-explanation.csv", write_authorized=[2])  # Explanation not authorized
    q = questions(c, qn)[1]
    approve_ok(c, save_ok(c, q, "Text with no column to go to", "Yes"))
    plan = c.post(f"/api/questionnaires/{qn}/export-plan", json={"kind": "working"}).json()
    warns = [i for i in plan["issues"] if i["check"] == "no_destination"]
    assert len(warns) == 1 and warns[0]["severity"] == "warn" and warns[0]["slot"] == "text"


def test_a_question_with_no_writable_column_is_a_warning(admin_client: Any) -> None:
    c = admin_client
    qn = _import(c, PREFILLED, "read-only.csv", write_authorized=[])
    q = questions(c, qn)[1]
    approve_ok(c, save_ok(c, q, "Approved, but the operator authorized no column"))
    plan = c.post(f"/api/questionnaires/{qn}/export-plan", json={"kind": "working"}).json()
    warns = [i for i in plan["issues"] if i["check"] == "no_destination"]
    assert len(warns) == 1 and "No column of this template" in warns[0]["message"]


# --- L2: malformed input is a 422, never a 500 --------------------------------------------------------


def test_malformed_mapping_is_rejected_at_the_edge(admin_client: Any) -> None:
    c = admin_client
    up = upload(c, PREFILLED, "bad-mapping.csv").json()
    doc = up["document"]["id"]
    good = up["proposal"]["mapping"]
    for bad in (
        {**good, "header_row": -1},
        {**good, "roles": []},
        {**good, "roles": "question_text"},
        {**good, "write_authorized": ["two"]},
        {**good, "constraints": {"2": {"allowed_values": "Yes"}}},
        {**good, "constraints": {"2": {"max_length": 0}}},
    ):
        for path in ("preview", "confirm"):
            r = c.post(f"/api/imports/{doc}/{path}", json={"mapping": bad})
            assert r.status_code == 422, (path, bad, r.text)


def test_dates_without_a_time_zone_are_rejected(admin_client: Any) -> None:
    c = admin_client
    up = upload(c, PREFILLED, "naive-date.csv").json()
    r = c.post(
        f"/api/imports/{up['document']['id']}/confirm",
        json={"mapping": up["proposal"]["mapping"], "received_at": "2026-11-01T09:00:00"},
    )
    assert r.status_code == 422
    r = c.post("/api/questionnaires", json={"title": "Manual", "due_at": "2026-12-01T00:00:00"})
    assert r.status_code == 422
    r = c.post("/api/questionnaires", json={"title": "Manual", "due_at": "2026-12-01T00:00:00Z"})
    assert r.status_code == 201, r.text


def test_turnaround_reads_an_older_naive_received_at_as_utc() -> None:
    s = Seq()
    s.questionnaire("QN1", received_at="2026-11-01T09:00:00")  # no offset: written before the fix
    s.add("questionnaire.completed", "QN1", after=timedelta(hours=10), first_completion=True)
    m = q6_turnaround(s.events, WINDOW)
    assert m.n == 1 and m.value is not None


# --- L6: F8 counts outcomes of completed exports only ---------------------------------------------------


def test_f8_counts_completed_exports_only() -> None:
    s = Seq()
    s.add("export.generated", "E1", kind="completed")
    s.add("export.generated", "E2", kind="working")
    s.add(
        "export.reimport_outcome_recorded", "E1", outcome="accepted", export_kind="completed", template_id="t"
    )
    s.add(
        "export.reimport_outcome_recorded", "E2", outcome="rejected", export_kind="working", template_id="t"
    )
    m = f8_reimport_outcomes(s.events, WINDOW)
    assert m.value == {"t": {"accepted": 1}} and m.n == 1
    assert m.detail == {"coverage": 1.0, "working_copy_outcomes": 1}


# --- M5: concurrent writes of the same blob -----------------------------------------------------------


def test_concurrent_puts_of_the_same_bytes_all_succeed(tmp_path: Path) -> None:
    store = BlobStore(tmp_path)
    data = b"x" * 200_000
    errors: list[BaseException] = []
    keys: list[str] = []
    start = threading.Barrier(16)

    def put() -> None:
        try:
            start.wait()
            keys.append(store.put(data))
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=put) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(set(keys)) == 1 and store.get(keys[0]) == data
    assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == [keys[0]]  # no temporary file left


# --- L4: a save or reopen holds the questionnaire lock that completion needs ----------------------------


def test_question_access_holds_the_questionnaire_row_for_share(admin_client: Any, database_url: str) -> None:
    import uuid

    import pytest
    from sqlalchemy import select
    from sqlalchemy.exc import OperationalError

    from sqp.db import make_engine, make_sessionmaker
    from sqp.models.questionnaires import Questionnaire
    from sqp.questionnaires.answers import _question
    from sqp.questionnaires.common import Ctx

    c = admin_client
    qn = _import(c, PREFILLED, "lock.csv")
    qid = uuid.UUID(questions(c, qn)[0]["id"])
    engine = make_engine(database_url)
    make = make_sessionmaker(engine)
    try:
        with make() as a, make() as b:
            _question(Ctx(a, None, None, None), qid)  # type: ignore[arg-type]
            completing = select(Questionnaire).where(Questionnaire.id == uuid.UUID(qn))
            with pytest.raises(OperationalError):  # completion (FOR UPDATE) must wait for the save
                b.execute(completing.with_for_update(nowait=True)).all()
            b.rollback()
            a.rollback()
            assert b.execute(completing.with_for_update(nowait=True)).all()
    finally:
        engine.dispose()
