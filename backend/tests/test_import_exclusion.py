"""Leaving a file out of an import: explicit, explained, reversible, and never at the cost of evidence."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.models import Document, Event, Questionnaire
from tests.m3_helpers import (
    add_file,
    csv_bytes,
    drain,
    new_batch,
    report,
    run_normalization,
)

PRICING = b"Item,Price,Currency\r\nSeat,12,USD\r\nSupport,400,USD\r\n"
ROWS = [
    ("Do you enforce MFA?", "Yes", "MFA is enforced for all employees."),
    ("Is data encrypted at rest?", "Yes", "Customer data is encrypted at rest using AES-256."),
]


@pytest.fixture
def c(curator_admin: Any) -> Any:
    return curator_admin


def _by_name(rep: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f["filename"]: f for f in rep["files"]}


def _import(c: Any, files: dict[str, bytes], label: str = "Import") -> tuple[str, dict[str, Any]]:
    batch = new_batch(c, label)
    for name, data in files.items():
        add_file(c, batch, data, name)
    drain(c)
    return batch, report(c, batch)


def _exclude(c: Any, ids: list[str], reason: str = "not_a_questionnaire", **extra: Any) -> Any:
    return c.post("/api/history/files/exclude", json={"ids": ids, "reason": reason, **extra})


def test_a_file_without_questions_can_be_left_out_and_brought_back(c: Any, db: Any) -> None:
    batch, rep = _import(c, {"pricing_sheet.csv": PRICING, "acme.csv": csv_bytes(ROWS)})
    f = _by_name(rep)["pricing_sheet.csv"]
    assert f["state"] == "awaiting_mapping" and f["waiting_for"] == "no_question_column"
    assert rep["batch"]["attention"] == 1 and not rep["ingestion_complete"]

    r = _exclude(c, [f["id"]], note="Prices, not questions")
    assert r.status_code == 200, r.text
    rep = report(c, batch)
    f = _by_name(rep)["pricing_sheet.csv"]
    assert f["state"] == "excluded" and f["waiting_for"] is None
    assert f["exclusion"]["reason"] == "not_a_questionnaire"
    assert f["exclusion"]["note"] == "Prices, not questions" and f["exclusion"]["from"] == "awaiting_mapping"
    assert "by" not in f["exclusion"]  # who did it is in the audit log, not in a raw id here
    # The import is finished, with no leftover issue and every file still accounted for.
    assert rep["ingestion_complete"] and rep["batch"]["status"] == "completed"
    assert rep["batch"]["attention"] == 0 and rep["checks"]["all_hold"]
    assert rep["summary"]["files"] == 2 and rep["summary"]["historical_answers"] == 2
    # The original is untouched.
    doc = db.get(Document, uuid.UUID(f["id"]))
    assert doc.blob_key and doc.sha256 == f["sha256"]
    # An excluded file is not waiting for anything and cannot be confirmed or excluded twice.
    assert c.post(f"/api/history/files/{f['id']}/retry").status_code == 409
    assert _exclude(c, [f["id"]]).status_code == 409

    r = c.post("/api/history/files/restore", json={"ids": [f["id"]]})
    assert r.status_code == 200 and r.json()["files"][0]["state"] == "queued"
    drain(c)
    rep = report(c, batch)
    f = _by_name(rep)["pricing_sheet.csv"]
    assert f["state"] == "awaiting_mapping" and f["exclusion"] is None and rep["batch"]["attention"] == 1

    db.expire_all()
    trail = db.scalars(
        select(Event).where(Event.subject_id == f["id"], Event.type.like("history.document_%"))
    ).all()
    kinds = [e.type for e in trail]
    assert kinds.count("history.document_excluded") == 1 and kinds.count("history.document_restored") == 1
    gone = next(e for e in trail if e.type == "history.document_excluded")
    assert gone.actor_id is not None and gone.payload["reason"] == "not_a_questionnaire"
    assert "note" not in gone.payload  # it can name a customer, and the log can't be changed


def test_only_files_that_gave_no_answers_can_be_left_out(c: Any) -> None:
    a = csv_bytes(ROWS)
    _, rep = _import(c, {"acme.csv": a, "again.csv": a, "old.pdf": b"%PDF-1.4 x", "pricing.csv": PRICING})
    files = _by_name(rep)
    assert _exclude(c, [files["acme.csv"]["id"]]).status_code == 409
    assert _exclude(c, [files["again.csv"]["id"]]).status_code == 409
    # All or nothing: one file that cannot be left out leaves the others alone.
    assert _exclude(c, [files["pricing.csv"]["id"], files["acme.csv"]["id"]]).status_code == 409
    assert _by_name(report(c, rep["batch"]["id"]))["pricing.csv"]["state"] == "awaiting_mapping"
    assert _exclude(c, [files["old.pdf"]["id"], files["pricing.csv"]["id"]], "not_needed").status_code == 200
    assert _exclude(c, ["01900000-0000-7000-8000-000000000000"]).status_code == 404


def test_other_needs_a_note(c: Any) -> None:
    _, rep = _import(c, {"pricing.csv": PRICING})
    fid = rep["files"][0]["id"]
    assert _exclude(c, [fid], "other").json()["error"]["code"] == "note_required"
    assert _exclude(c, [fid], "other", note="Internal draft").status_code == 200


def test_the_same_file_later_does_not_ask_again(c: Any) -> None:
    """A decision to leave a file out holds when the same archive is imported again."""
    _, rep = _import(c, {"pricing.csv": PRICING}, "First")
    _exclude(c, [rep["files"][0]["id"]])
    _, second = _import(c, {"pricing-copy.csv": PRICING}, "Second")
    f = second["files"][0]
    assert f["state"] == "duplicate" and second["batch"]["attention"] == 0
    assert f["original"]["state"] == "excluded" and f["original"]["name"] == "pricing.csv"
    assert f["original"]["import"]["label"] == "First" and second["checks"]["all_hold"]


def test_a_layout_confirmed_meanwhile_applies_on_restore(c: Any) -> None:
    odd = b"Topic,Reply\r\nAccess,We review access each quarter.\r\nBackups,Backups run nightly.\r\n"
    odd2 = b"Topic,Reply\r\nLogs,Logs are kept for a year.\r\nPatching,Patches ship weekly.\r\n"
    batch, rep = _import(c, {"one.csv": odd, "two.csv": odd2})
    files = _by_name(rep)
    assert files["one.csv"]["state"] == "awaiting_mapping"
    _exclude(c, [files["two.csv"]["id"]], "not_needed")
    url = f"/api/history/files/{files['one.csv']['id']}"
    proposed = c.get(url).json()["proposal"]["mapping"]
    r = c.post(f"{url}/confirm", json={"mapping": {**proposed, "roles": ["question_text", "explanation"]}})
    assert r.status_code == 200, r.text
    drain(c)
    assert _by_name(report(c, batch))["two.csv"]["state"] == "excluded"  # a new layout never undoes it
    c.post("/api/history/files/restore", json={"ids": [files["two.csv"]["id"]]})
    drain(c)
    assert _by_name(report(c, batch))["two.csv"]["state"] == "extracted"


def test_the_list_says_what_each_import_holds(c: Any) -> None:
    _import(c, {"acme.csv": csv_bytes(ROWS), "pricing.csv": PRICING, "x.pdf": b"%PDF-1.4 x"}, "2025")
    new_batch(c, "Empty")
    by_label = {b["label"]: b for b in c.get("/api/history/batches").json()}
    assert by_label["2025"]["answers"] == 2 and by_label["2025"]["questionnaires"] == 1
    assert by_label["2025"]["attention"] == 1  # a PDF is a limit of the product, not a task
    assert by_label["Empty"]["answers"] == 0 and by_label["Empty"]["attention"] == 0


def test_customers_can_be_named_after_import(c: Any, db: Any) -> None:
    batch, rep = _import(
        c, {"acme.csv": csv_bytes(ROWS), "globex.csv": csv_bytes(ROWS[:1]), "pricing.csv": PRICING}
    )
    ids = {name: f["id"] for name, f in _by_name(rep).items()}

    def name(**names: str | None) -> Any:
        body = [{"id": ids[f"{k}.csv"], "customer_name": v} for k, v in names.items()]
        return c.post("/api/history/files/customers", json={"files": body})

    assert name(acme=" Acme Health ", globex="Globex").status_code == 200
    after = _by_name(report(c, batch))
    assert after["acme.csv"]["metadata"]["customer_name"] == {"value": "Acme Health", "source": "operator"}
    qn = db.scalars(select(Questionnaire).where(Questionnaire.customer_name == "Acme Health")).one()
    assert qn.metadata_basis["customer_name"] == {"source": "operator"}
    assert name(acme=None).json()["files"][0]["metadata"] == {}
    # A file that gave no questionnaire has no customer, and a mixed request changes nothing.
    assert name(acme="Changed", pricing="X").status_code == 409
    assert _by_name(report(c, batch))["acme.csv"]["metadata"] == {}


def test_rename(c: Any, db: Session) -> None:
    batch = new_batch(c, "Untitled")
    r = c.patch(f"/api/history/batches/{batch}", json={"label": "  2024 questionnaires "})
    assert r.status_code == 200 and r.json()["label"] == "2024 questionnaires"
    assert c.patch(f"/api/history/batches/{batch}", json={"label": "   "}).status_code == 422
    # People write customers' names here, and the log can't be changed later.
    event = db.scalars(select(Event).where(Event.type == "history.batch_renamed")).one()
    assert "2024" not in str(event.payload) and "Untitled" not in str(event.payload)


def test_the_report_says_whether_the_analysis_covers_the_import(c: Any) -> None:
    batch, rep = _import(c, {"acme.csv": csv_bytes(ROWS)})
    assert rep["analysis"] == {"covered": False, "running": False}
    run_normalization(c)
    assert report(c, batch)["analysis"]["covered"] is True
    later, rep2 = _import(c, {"globex.csv": csv_bytes([("SSO?", "Yes", "SSO is supported.")])}, "Later")
    assert rep2["analysis"]["covered"] is False
    assert report(c, batch)["analysis"]["covered"] is True


def test_a_waiting_file_says_why(c: Any) -> None:
    legacy = "ID,Question,Response\r\nQ1,Do you enforce MFA?,Yes \u2013 for everyone\r\n".encode("cp1252")
    _, rep = _import(c, {"legacy.csv": legacy, "pricing.csv": PRICING})
    why = {name: f["waiting_for"] for name, f in _by_name(rep).items()}
    assert why == {"legacy.csv": "encoding", "pricing.csv": "no_question_column"}
