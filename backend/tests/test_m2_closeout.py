"""M2 closeout: destinations for approved content, acknowledgment boundaries, approved-version integrity."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from sqp.db import make_engine, make_sessionmaker
from sqp.models.questionnaires import Export, Question
from tests.conftest import create_login_person, login_ready, new_client
from tests.m2_helpers import approve_ok, export, export_bytes, questions, rows, save_ok, upload

FILE = (
    b"ID,Question,Response,Explanation\r\nQ1,Do you encrypt data at rest?,,\r\nQ2,Do you enforce MFA?,,\r\n"
)


def _import(c: Any, name: str, **mapping_edit: Any) -> str:
    up = upload(c, FILE, name)
    assert up.status_code == 201, up.text
    m = dict(up.json()["proposal"]["mapping"])
    m.update(mapping_edit)
    r = c.post(f"/api/imports/{up.json()['document']['id']}/confirm", json={"mapping": m})
    assert r.status_code == 201, r.text
    return str(r.json()["questionnaire_id"])


def _approver(app: Any, admin: Any, email: str = "closeout-approver@example.test") -> Any:
    create_login_person(admin, email, ["approver"], password="approver long pass 77")
    a = new_client(app)
    login_ready(a, email, "approver long pass 77")
    return a


def _plan(c: Any, qn: str, kind: str) -> dict[str, Any]:
    r = c.post(f"/api/questionnaires/{qn}/export-plan", json={"kind": kind})
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def _issues(plan: dict[str, Any], check: str) -> list[dict[str, Any]]:
    return [i for i in plan["issues"] if i["check"] == check]


# --- An approved value with no destination never silently disappears from a completed export ---------


def test_completed_export_needs_a_destination_or_a_recorded_exclusion(app: Any, admin_client: Any) -> None:
    c = admin_client
    qn = _import(c, "response-only.csv", write_authorized=[2])  # the Explanation column is not authorized
    q1, q2 = questions(c, qn)
    approve_ok(c, save_ok(c, q1, "AES-256 on all storage.", "Yes"))
    q2 = approve_ok(c, save_ok(c, q2, "", "Yes"))

    working = _issues(_plan(c, qn, "working"), "no_destination")
    assert [(i["severity"], i["slot"]) for i in working] == [
        ("warn", "text")
    ]  # a working copy may be partial
    completed = _issues(_plan(c, qn, "completed"), "no_destination")
    assert [(i["severity"], i["slot"]) for i in completed] == [("block", "text")]
    assert export(c, qn, "completed").status_code == 422

    # Editors can't decide it; an approver records the decision with a reason, bound to the version.
    ack = {"slot": "text", "kind": "not_exported", "reason": "Internal note; the customer only asked Yes/No"}
    assert (
        c.post(f"/api/questions/{q1['id']}/acknowledgments", json={**ack, "reason": " "}).status_code == 422
    )
    approver = _approver(app, c)
    assert approver.post(f"/api/questions/{q1['id']}/acknowledgments", json=ack).status_code == 201
    data, body = export_bytes(c, qn, "completed")
    info = _issues(body, "no_destination")
    assert info and info[0]["severity"] == "info" and info[0]["detail"]["excluded"] is True
    assert any(a["kind"] == "not_exported" for a in body["acknowledgments"])
    assert rows(data)[1] == ["Q1", "Do you encrypt data at rest?", "Yes", ""]

    # A new approved version voids the decision: it has to be made again for the new text.
    q1 = questions(c, qn)[0]
    q1 = c.post(f"/api/questions/{q1['id']}/reopen", json={"revision": q1["revision"]}).json()["question"]
    approve_ok(c, save_ok(c, q1, "AES-256 on all storage, keys in an HSM.", "Yes"))
    assert [i["severity"] for i in _issues(_plan(c, qn, "completed"), "no_destination")] == ["block"]


def test_follow_up_questions_also_need_an_exclusion_decision(app: Any, admin_client: Any) -> None:
    c = admin_client
    qn = _import(c, "follow-up.csv")
    for q in questions(c, qn):
        approve_ok(c, save_ok(c, q, "Answered.", "Yes"))
    r = c.post(
        f"/api/questionnaires/{qn}/questions",
        json={"text": "Can you share your SOC 2 report?", "is_follow_up": True},
    )
    assert r.status_code == 201, r.text
    fu = approve_ok(c, save_ok(c, r.json(), "Under NDA, on request."))
    blocks = _issues(_plan(c, qn, "completed"), "no_destination")
    assert [i["question"] for i in blocks] == [fu["display_id"]]
    ack = {"slot": "text", "kind": "not_exported", "reason": "Answered by e-mail; not part of the template"}
    assert _approver(app, c).post(f"/api/questions/{fu['id']}/acknowledgments", json=ack).status_code == 201
    assert export(c, qn, "completed").status_code == 201


# --- Acknowledgments cover one check, for one approved version, and nothing else -----------------------


def test_formula_acknowledgment_cannot_bypass_other_requirements(app: Any, admin_client: Any) -> None:
    c = admin_client
    approver = _approver(app, c)
    qn = _import(c, "ack-boundaries.csv")
    q1, q2 = questions(c, qn)
    formula = {"slot": "text", "kind": "formula", "reason": "Customer template expects this exact text"}

    # Not approved: nothing to acknowledge, so an acknowledgment can't pre-authorize a draft.
    q1 = save_ok(c, q1, "=1+1", "Yes")
    assert approver.post(f"/api/questions/{q1['id']}/acknowledgments", json=formula).status_code == 409
    assert b"=1+1" not in export_bytes(c, qn, "working")[0]  # drafts are never written, acknowledged or not

    # Approved and acknowledged: V7 clears for that slot only. Approval of every question (V2) is still
    # needed for a completed export, and an internal reference in the same text still blocks (V8).
    q1 = approve_ok(c, q1)
    assert approver.post(f"/api/questions/{q1['id']}/acknowledgments", json=formula).status_code == 201
    plan = _plan(c, qn, "completed")
    assert not [i for i in _issues(plan, "V7") if i["severity"] == "block"]
    assert [i["severity"] for i in _issues(plan, "V2")] == ["block"]
    q2 = approve_ok(c, save_ok(c, q2, "=SUM(A1:A2) see KN-0042", "Yes"))
    assert approver.post(f"/api/questions/{q2['id']}/acknowledgments", json=formula).status_code == 201
    plan = _plan(c, qn, "completed")
    assert [i["question"] for i in _issues(plan, "V8")] == [q2["display_id"]]
    assert export(c, qn, "completed").status_code == 422

    # The acknowledgment is bound to the version: reopening and approving the same text again needs a
    # new decision.
    q2 = c.post(f"/api/questions/{q2['id']}/reopen", json={"revision": q2["revision"]}).json()["question"]
    q2 = approve_ok(c, save_ok(c, q2, "=SUM(A1:A2)", "Yes"))
    assert [i["question"] for i in _issues(_plan(c, qn, "completed"), "V7") if i["severity"] == "block"] == [
        q2["display_id"]
    ]
    assert approver.post(f"/api/questions/{q2['id']}/acknowledgments", json=formula).status_code == 201
    assert export(c, qn, "completed").status_code == 201


def test_acknowledgment_kinds_are_not_interchangeable(app: Any, admin_client: Any) -> None:
    c = admin_client
    approver = _approver(app, c)
    qn = _import(c, "ack-kinds.csv")
    q1, q2 = questions(c, qn)
    approve_ok(c, save_ok(c, q2, "Answered.", "Yes"))
    q1 = approve_ok(c, save_ok(c, q1, "=1+1", "Yes"))
    for kind in ("internal_reference", "not_exported"):
        ack = {"slot": "text", "kind": kind, "reason": "Wrong kind on purpose"}
        assert approver.post(f"/api/questions/{q1['id']}/acknowledgments", json=ack).status_code == 201
    v7 = _issues(_plan(c, qn, "completed"), "V7")
    assert [i["severity"] for i in v7] == ["block"]  # only a formula acknowledgment clears V7
    # An exclusion decision for a slot that has a destination changes nothing: the value is written.
    assert not _issues(_plan(c, qn, "completed"), "no_destination")


# --- A completed export is written from exactly the approved versions --------------------------------


def test_export_records_the_approved_version_of_every_question(admin_client: Any, db: Any) -> None:
    c = admin_client
    qn = _import(c, "versions.csv")
    approved = [approve_ok(c, save_ok(c, q, f"Answer {i}", "Yes")) for i, q in enumerate(questions(c, qn))]
    _, body = export_bytes(c, qn, "completed")
    row = db.get(Export, uuid.UUID(body["export"]["id"]))
    assert row.validation_report["approved_versions"] == {
        q["display_id"]: q["approved_version_id"] for q in approved
    }


def test_a_version_other_than_the_approved_one_blocks_the_export(admin_client: Any, db: Any) -> None:
    """Defense in depth: the API can't produce this state (editing needs a reopen, which revokes the
    approval), so it is forced in the database. The export refuses instead of writing either version."""
    c = admin_client
    qn = _import(c, "forced.csv")
    q1, q2 = questions(c, qn)
    approve_ok(c, save_ok(c, q2, "Answered.", "Yes"))
    q1 = approve_ok(c, save_ok(c, q1, "Approved wording.", "Yes"))
    newer = save_ok(
        c,
        c.post(f"/api/questions/{q1['id']}/reopen", json={"revision": q1["revision"]}).json()["question"],
        "Unapproved wording.",
        "Yes",
    )
    db.execute(
        text("update questions set status = 'approved', approved_answer_version_id = :old where id = :id"),
        {"old": q1["approved_version_id"], "id": q1["id"]},
    )
    db.commit()
    assert newer["current"]["id"] != q1["approved_version_id"]
    r = export(c, qn, "completed")
    assert r.status_code == 422
    assert [i["question"] for i in r.json()["issues"] if i["check"] == "V1"] == [q1["display_id"]]


def test_generating_holds_the_questions_against_a_concurrent_reopen(
    admin_client: Any, database_url: str
) -> None:
    from sqp.questionnaires.common import Ctx
    from sqp.questionnaires.exports import build

    c = admin_client
    qn = _import(c, "lock.csv")
    for q in questions(c, qn):
        approve_ok(c, save_ok(c, q, "Answered.", "Yes"))
    qid = uuid.UUID(questions(c, qn)[0]["id"])
    engine = make_engine(database_url)
    make = make_sessionmaker(engine)
    settings = app_settings(c)
    try:
        with make() as a, make() as b:
            build(Ctx.build(a, None, settings), uuid.UUID(qn), "completed", {}, lock=True)  # type: ignore[arg-type]
            reopen = select(Question).where(Question.id == qid).with_for_update(nowait=True)
            with pytest.raises(OperationalError):  # a reopen (FOR UPDATE) waits for the export
                b.execute(reopen).all()
            b.rollback()
            a.rollback()
            assert b.execute(reopen).all()
    finally:
        engine.dispose()


def app_settings(client: Any) -> Any:
    return client.app.state.settings
