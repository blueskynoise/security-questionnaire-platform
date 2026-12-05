"""M2 acceptance: the complete manual workflow through the real API on the fictional templates.

Import an original CSV, confirm or reuse the mapping, answer manually, approve, export into the
original template. Golden checks compare the export with the original cell by cell using the
standard-library CSV reader (independent of our tokenizer) and byte by byte.
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import text

from sqp.core.events import events_of_type
from tests.conftest import create_login_person, login_ready, new_client
from tests.m2_helpers import (
    MALFORMED,
    TEMPLATES,
    approve_ok,
    bulk_approve,
    confirm,
    export,
    export_bytes,
    import_with,
    questions,
    rows,
    save,
    save_ok,
    upload,
    upload_ok,
)

KESTREL = TEMPLATES / "kestrel-assurance.csv"
LARKSPUR = TEMPLATES / "larkspur-tprm.csv"
MERIDIAN = TEMPLATES / "meridian-vendor-review.csv"
QUILLON = TEMPLATES / "quillon-security-survey.csv"
TAMARACK = TEMPLATES / "tamarack-supplier-assessment.csv"


def _larkspur_fix(m: dict[str, Any]) -> None:
    m["roles"][1] = "vendor_metadata"  # "Control" is a short name; "Question" is the question


def _tamarack_fix(m: dict[str, Any]) -> None:
    # The first "Comments" column holds the customer's notes; the second is the vendor's explanation.
    m["roles"][3] = "vendor_metadata"
    m["roles"][5] = "explanation"
    m["write_authorized"] = [4, 5]


def _assert_only_authorized_cells_changed(
    original: bytes, exported: bytes, writable_cols: set[int], header_row: int
) -> int:
    before, after = rows(original), rows(exported)
    assert len(before) == len(after)
    changed = 0
    for i, (b, a) in enumerate(zip(before, after, strict=True)):
        assert len(b) == len(a), f"record {i} changed width"
        for j, (x, y) in enumerate(zip(b, a, strict=True)):
            if x != y:
                assert i > header_row and j in writable_cols, (i, j, x, y)
                changed += 1
    return changed


def test_kestrel_full_journey_import_answer_approve_export(admin_client: Any, db: Any) -> None:
    c = admin_client
    up = upload_ok(c, KESTREL)
    assert up["state"] == "new_template"
    assert up["proposal"]["header_row"] == 3  # found below the preamble
    res = import_with(c, KESTREL, title="Kestrel assurance 2026", customer_name="Fictional customer")
    qn = res["questionnaire_id"]
    qs = questions(c, qn)
    assert len(qs) == 320
    assert qs[0]["constraints"]["choice"]["allowed_values"] == ["Yes", "No", "N/A"]

    answered = []
    for i, q in enumerate(qs):
        choice = ["Yes", "No", "N/A"][i % 3]
        answered.append(
            save_ok(
                c, q, f"Answer for record {q['ordinal']}: reviewed annually.\nOwner: security team.", choice
            )
        )
    result = bulk_approve(c, qn, answered)
    assert len(result["approved"]) == 320 and result["skipped"] == []

    data, body = export_bytes(c, qn, "completed")
    assert body["filename"] == "kestrel-assurance.csv"
    original = KESTREL.read_bytes()
    assert data[:3] == original[:3] == b"\xef\xbb\xbf"  # BOM kept
    changed = _assert_only_authorized_cells_changed(original, data, {3, 4}, header_row=3)
    assert changed == 640
    out_rows = rows(data)
    by_text = {q["ordinal"]: q for q in answered}
    for ordinal, q in by_text.items():
        assert out_rows[ordinal][3] == q["current"]["choice"]
        assert (
            out_rows[ordinal][4] == q["current"]["text"].replace("\n", "\r\n")
            or out_rows[ordinal][4] == q["current"]["text"]
        )
    assert c.post(f"/api/questionnaires/{qn}/complete").status_code == 200
    assert events_of_type(db, "questionnaire.completed")[0].payload["first_completion"] is True


def test_second_import_of_recognized_template_needs_no_confirmation(admin_client: Any) -> None:
    c = admin_client
    import_with(c, KESTREL)
    up = upload_ok(c, KESTREL)
    assert up["state"] == "recognized" and up["needs_confirmation"] == []
    assert up["template"]["version"] == 1 and up["questions"] == 320
    res = confirm(c, up["document"]["id"])  # no mapping: the approved one is reused
    assert res["questions"] == 320


def test_header_change_forces_revalidation_with_suggestion(admin_client: Any, db: Any) -> None:
    c = admin_client
    import_with(c, KESTREL)
    changed = KESTREL.read_bytes().replace(b"Comments", b"Remarks", 1)
    r = upload(c, changed, "kestrel-renamed.csv")
    up = r.json()
    assert up["state"] == "revalidation_required" and up["reason"] == "material_change"
    assert up["header_diff"]["renamed"] == [{"position": 4, "from": "Comments", "to": "Remarks"}]
    assert up["suggestion"]["roles"][:4] == ["question_id", "section", "question_text", "response"]
    r = c.post(f"/api/imports/{up['document']['id']}/confirm", json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "mapping_required"
    mapping = {k: up["suggestion"][k] for k in ("header_row", "roles", "write_authorized", "constraints")}
    confirm(c, up["document"]["id"], mapping=mapping)
    confirmed = events_of_type(db, "mapping.confirmed")
    assert [e.payload["reason"] for e in confirmed] == ["new_template", "material_change"]
    assert events_of_type(db, "template.revalidation_required")[0].payload["renamed"] == 1


def test_windows_1252_needs_confirmation_once(admin_client: Any) -> None:
    c = admin_client
    up = upload_ok(c, LARKSPUR)
    assert "encoding_windows_1252" in up["needs_confirmation"]
    assert up["proposal"]["reasons"] == ["competing_question_text"]
    import_with(c, LARKSPUR, mapping_edit=_larkspur_fix)
    again = upload_ok(c, LARKSPUR)
    assert again["state"] == "recognized" and again["needs_confirmation"] == []


def test_cp1252_unrepresentable_character_blocks_export(admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, LARKSPUR, mapping_edit=_larkspur_fix)["questionnaire_id"]
    q = questions(c, qn)[0]
    q = approve_ok(c, save_ok(c, q, "Coverage ≥ 99% of endpoints", "Yes"))
    r = export(c, qn, "working")
    assert r.status_code == 422
    v6 = [i for i in r.json()["issues"] if i["check"] == "V6"]
    assert v6 and v6[0]["detail"]["characters"] == ["≥"] and v6[0]["question_uuid"] == q["id"]
    # Fix by editing; nothing is transliterated for the operator.
    c.post(f"/api/questions/{q['id']}/reopen", json={"revision": q["revision"]})
    q = questions(c, qn)[0]
    approve_ok(c, save_ok(c, q, "Coverage of at least 99% of endpoints (€ budgeted)", "Yes"))
    data, _ = export_bytes(c, qn, "working")
    assert "€".encode("cp1252") in data


def test_duplicate_ids_and_wording_map_to_their_own_records(admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, QUILLON)["questionnaire_id"]
    qs = questions(c, qn)
    ids = [q["vendor_question_id"] for q in qs]
    assert len(ids) != len(set(ids))  # duplicates present
    texts = [q["text"] for q in qs]
    assert len(texts) != len(set(texts))
    done = [save_ok(c, q, f"Unique answer for record {q['ordinal']}") for q in qs]
    bulk_approve(c, qn, done)
    data, _ = export_bytes(c, qn)
    out = rows(data)
    for q in done:
        assert out[q["ordinal"]][2] == f"Unique answer for record {q['ordinal']}"


def test_per_row_allowed_values_utf16(admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, MERIDIAN)["questionnaire_id"]
    qs = questions(c, qn)
    assert len(qs) == 1200
    q = qs[0]
    allowed = q["constraints"]["choice"]["allowed_values"]
    assert q["constraints"]["choice"]["source"] == "row"
    bad = save_ok(c, q, "x", "Definitely")
    r = c.post(f"/api/questions/{q['id']}/approve", json={"version_id": bad["current"]["id"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "answer_invalid"
    good = approve_ok(c, save_ok(c, bad, "Documented in the vendor policy.", allowed[0]))
    data, _ = export_bytes(c, qn, "working")
    assert data[:2] == b"\xff\xfe"
    out = rows(data)
    assert out[good["ordinal"]][4] == allowed[0]
    _assert_only_authorized_cells_changed(MERIDIAN.read_bytes(), data, {4, 5}, header_row=0)


def test_prefilled_answers_are_never_exported_unless_approved(admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, TAMARACK, mapping_edit=_tamarack_fix)["questionnaire_id"]
    qs = questions(c, qn)
    assert len(qs) == 2405
    prefilled = [q for q in qs if q["current"] and q["current"]["origin"] == "prefilled"]
    assert prefilled and all(q["status"] == "open" for q in prefilled)
    # Drafts on other questions, nothing approved: the working export is the original, byte for byte.
    plain = [q for q in qs if not q["current"]][:5]
    for q in plain:
        save_ok(c, q, "Draft that must not leave", "No")
    data, body = export_bytes(c, qn, "working")
    original = TAMARACK.read_bytes()
    assert data == original and body["export"]["byte_identical_to_original"] is True
    assert body["filename"] == "tamarack-supplier-assessment.WORKING-INCOMPLETE.csv"
    customer_formula = [i for i in body["issues"] if i["check"] == "customer_formula"]
    assert customer_formula and customer_formula[0]["severity"] == "info"
    # "Approve existing response" is an explicit approval of an identical copy: a no-op write.
    kept = approve_ok(c, prefilled[0])
    assert (
        kept["current"]["origin"] == "manual"
        and kept["current"]["parent_version_id"] == prefilled[0]["current"]["id"]
    )
    data, body = export_bytes(c, qn, "working")
    assert data == original and body["writes"] == 1


def test_completed_export_needs_every_question_resolved(admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, QUILLON)["questionnaire_id"]
    qs = questions(c, qn)
    r = export(c, qn, "completed")
    assert r.status_code == 422
    v2 = [i for i in r.json()["issues"] if i["check"] == "V2"][0]
    assert v2["severity"] == "block" and v2["detail"]["count"] == len(qs)
    # N/A and restricted resolve a question and write nothing.
    for i, q in enumerate(qs):
        status = "not_applicable" if i % 2 else "restricted"
        assert (
            c.post(
                f"/api/questions/{q['id']}/status", json={"status": status, "revision": q["revision"]}
            ).status_code
            == 200
        )
    data, body = export_bytes(c, qn, "completed")
    assert data == QUILLON.read_bytes() and body["writes"] == 0
    assert c.post(f"/api/questionnaires/{qn}/complete").status_code == 200


def test_completion_is_refused_while_questions_are_open(admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, QUILLON)["questionnaire_id"]
    r = c.post(f"/api/questionnaires/{qn}/complete")
    assert r.status_code == 409 and r.json()["error"]["code"] == "unresolved_questions"


def test_concurrent_edit_returns_409_with_current_version(app: Any, admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, KESTREL)["questionnaire_id"]
    q = questions(c, qn)[0]
    create_login_person(c, "m2c1@example.test", ["compliance"], password="compliance long pass 1")
    other = new_client(app)
    login_ready(other, "m2c1@example.test", "compliance long pass 1")
    first = save_ok(other, q, "Their version", "Yes")
    r = save(c, q, "My version", "No")  # based on the stale (empty) version
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "stale" and err["details"]["question"]["current"]["id"] == first["current"]["id"]
    assert err["details"]["question"]["current"]["text"] == "Their version"
    # Approving a version that is no longer current is also refused.
    newer = save_ok(c, first, "Merged version", "Yes")
    r = c.post(f"/api/questions/{q['id']}/approve", json={"version_id": first["current"]["id"]})
    assert r.status_code == 409
    approve_ok(c, newer)


def test_formula_like_answer_blocks_until_an_approver_acknowledges(
    app: Any, admin_client: Any, db: Any
) -> None:
    c = admin_client
    qn = import_with(c, KESTREL)["questionnaire_id"]
    q = approve_ok(c, save_ok(c, questions(c, qn)[0], '=HYPERLINK("http://x")', "Yes"))
    r = export(c, qn, "working")
    assert r.status_code == 422 and any(
        i["check"] == "V7" and i["severity"] == "block" for i in r.json()["issues"]
    )
    # Compliance cannot acknowledge (R1); an approver can, with a reason.
    create_login_person(c, "m2c2@example.test", ["compliance"], password="compliance long pass 2")
    comp = new_client(app)
    login_ready(comp, "m2c2@example.test", "compliance long pass 2")
    ack = {"slot": "text", "kind": "formula", "reason": "Customer asked for a live link"}
    assert comp.post(f"/api/questions/{q['id']}/acknowledgments", json=ack).status_code == 403
    create_login_person(c, "m2a1@example.test", ["approver"], password="approver long pass 3")
    appr = new_client(app)
    login_ready(appr, "m2a1@example.test", "approver long pass 3")
    assert appr.post(f"/api/questions/{q['id']}/acknowledgments", json=ack).status_code == 201
    data, body = export_bytes(c, qn, "working")
    assert b'"=HYPERLINK(""http://x"")"' in data  # written exactly as approved, never prefixed
    assert body["acknowledgments"][0]["kind"] == "formula"
    # The attempts are recorded for F6: one blocked by V7, one clean.
    validated = events_of_type(db, "export.validated")
    assert [e.payload["blocked"] for e in validated] == [True, False]
    assert validated[0].payload["failures_by_check"] == {"V7": 1}


def test_internal_reference_blocks_export(admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, KESTREL)["questionnaire_id"]
    approve_ok(c, save_ok(c, questions(c, qn)[0], "See KN-0042 for the policy [^1]", "Yes"))
    r = export(c, qn, "working")
    v8 = [i for i in r.json()["issues"] if i["check"] == "V8"]
    assert r.status_code == 422 and v8 and set(v8[0]["detail"]["matches"]) == {"KN-0042", "[^1]"}


def test_approval_with_default_persistence_creates_no_knowledge(admin_client: Any, db: Any) -> None:
    c = admin_client
    qn = import_with(c, QUILLON)["questionnaire_id"]
    q = save_ok(c, questions(c, qn)[0], "We encrypt data at rest with AES-256.")
    tables = [
        r[0]
        for r in db.execute(
            text(
                "select tablename from pg_tables "
                "where schemaname = 'public' and tablename <> 'alembic_version'"
            )
        )
    ]

    def counts() -> dict[str, int]:
        return {t: db.execute(text(f'select count(*) from "{t}"')).scalar_one() for t in tables}

    before = counts()
    approve_ok(c, q)
    db.rollback()
    after = counts()
    changed = {t for t in tables if before[t] != after[t]}
    assert changed == {"answer_approvals", "events"}, changed
    assert after["answer_approvals"] - before["answer_approvals"] == 1
    decided = events_of_type(db, "answer.persistence_decided")
    assert decided[0].payload == {
        "answer_version_id": q["current"]["id"],
        "decision": "archive_only",
        "default": True,
    }


def test_original_template_download_is_the_immutable_upload(admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, TAMARACK, mapping_edit=_tamarack_fix)["questionnaire_id"]
    r = c.get(f"/api/questionnaires/{qn}/original")
    assert r.status_code == 200 and r.content == TAMARACK.read_bytes()
    assert "tamarack-supplier-assessment.csv" in r.headers["content-disposition"]


def test_tampered_original_refuses_every_export(admin_client: Any, settings: Any) -> None:
    import os
    import stat
    from pathlib import Path

    c = admin_client
    qn = import_with(c, QUILLON)["questionnaire_id"]
    sha = hashlib.sha256(QUILLON.read_bytes()).hexdigest()
    path = Path(settings.blob_path) / sha[:2] / sha
    original = path.read_bytes()
    os.chmod(path, stat.S_IWUSR | stat.S_IRUSR)
    try:
        path.write_bytes(original + b"tampered")
        r = export(c, qn, "working")
        assert r.status_code == 409 and r.json()["error"]["details"]["check"] == "V4"
    finally:
        path.write_bytes(original)
        os.chmod(path, stat.S_IRUSR)


def test_unsupported_and_malformed_files_are_recorded_with_reasons(admin_client: Any, db: Any) -> None:
    c = admin_client
    r = upload(c, b"PK\x03\x04" + b"\x00" * 40 + b"xl/workbook.xml", "answers.xlsx")
    assert r.status_code == 201 and r.json()["state"] == "unsupported"
    assert r.json()["document"]["detected_type"] == "xlsx"
    r = upload(c, (MALFORMED / "unterminated-quote.csv").read_bytes(), "broken.csv")
    body = r.json()
    assert body["state"] == "failed" and body["document"]["parse_error"]["code"] == "unterminated_quote"
    assert "line" in body["document"]["parse_error"]
    assert events_of_type(db, "document.unsupported_format")[0].payload["detected_type"] == "xlsx"
    assert events_of_type(db, "document.failed")[0].payload["reason_code"] == "unterminated_quote"
    listed = c.get("/api/imports").json()
    assert {d["parse_status"] for d in listed} == {"unsupported_format", "failed"}


def test_viewer_reads_approver_approves_neither_edits(app: Any, admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, QUILLON)["questionnaire_id"]
    q = save_ok(c, questions(c, qn)[0], "Drafted by compliance")
    create_login_person(c, "m2v1@example.test", ["viewer"], password="viewer long pass 44")
    viewer = new_client(app)
    login_ready(viewer, "m2v1@example.test", "viewer long pass 44")
    assert viewer.get(f"/api/questionnaires/{qn}/questions").status_code == 200
    assert save(viewer, q, "nope").status_code == 403
    assert viewer.post(f"/api/questionnaires/{qn}/exports", json={"kind": "working"}).status_code == 403
    create_login_person(c, "m2a2@example.test", ["approver"], password="approver long pass 5")
    appr = new_client(app)
    login_ready(appr, "m2a2@example.test", "approver long pass 5")
    assert save(appr, q, "nope").status_code == 403
    approve_ok(appr, q)


def test_manual_questionnaire_without_template(admin_client: Any) -> None:
    c = admin_client
    r = c.post("/api/questionnaires", json={"title": "Portal questionnaire", "customer_name": "Fictional"})
    assert r.status_code == 201
    qn = r.json()["id"]
    q = c.post(f"/api/questionnaires/{qn}/questions", json={"text": "Do you have a SOC 2 report?"}).json()
    q = approve_ok(c, save_ok(c, q, "Yes, Type II, renewed annually."))
    r = export(c, qn, "working")
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_template"
    assert c.post(f"/api/questionnaires/{qn}/complete").status_code == 200


def test_edit_after_approval_requires_reopen(admin_client: Any) -> None:
    c = admin_client
    qn = import_with(c, QUILLON)["questionnaire_id"]
    q = approve_ok(c, save_ok(c, questions(c, qn)[0], "Approved text"))
    r = save(c, q, "Sneaky edit")
    assert r.status_code == 409 and r.json()["error"]["code"] == "question_resolved"
    r = c.post(f"/api/questions/{q['id']}/reopen", json={"revision": q["revision"]})
    assert r.status_code == 200 and r.json()["question"]["status"] == "drafted"
    q = r.json()["question"]
    save_ok(c, q, "Corrected text")
    versions = c.get(f"/api/questions/{q['id']}/versions").json()
    assert [v["version"] for v in versions] == [2, 1]
    assert [a["decision"] for a in versions[1]["approvals"]] == ["approved", "reopened"]


def test_answer_versions_are_append_only_in_the_database(admin_client: Any, db: Any) -> None:
    import pytest
    from sqlalchemy.exc import DBAPIError

    c = admin_client
    qn = import_with(c, QUILLON)["questionnaire_id"]
    save_ok(c, questions(c, qn)[0], "Original text")
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("update answer_versions set text = 'rewritten'"))
    db.rollback()
