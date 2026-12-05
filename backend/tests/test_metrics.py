"""Deterministic metric fixtures (07 §7) and reconstruction from the events a real workflow emits.

Each fixture is a hand-built event sequence with expected values. Metrics are pure functions, so the
same events in any order give the same result.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

from sqp.analytics.metrics import (
    Ev,
    Window,
    compute_all,
    f1_import_outcomes,
    f2_recognition_rate,
    f3_template_reuse,
    f4_manual_mapping,
    f6_export_validation,
    f9_format_demand,
    q1_questions_completed,
    q4_resolution_mix,
    q5_revisions_and_reopens,
    q6_turnaround,
)

T0 = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
WINDOW = Window(T0, T0 + timedelta(days=30))


class Seq:
    """Builds events with increasing timestamps and unique ids."""

    def __init__(self) -> None:
        self.events: list[Ev] = []
        self.t = T0

    def add(
        self,
        type: str,
        subject: str,
        *,
        origin: str = "live",
        key: str | None = None,
        after: timedelta = timedelta(minutes=5),
        actor: str | None = "u1",
        **payload: Any,
    ) -> Ev:
        self.t += after
        e = Ev(
            id=f"{len(self.events):06d}",
            type=type,
            origin=origin,
            recorded_at=self.t,
            subject_id=subject,
            idempotency_key=key or f"{type}:{subject}:{len(self.events)}",
            actor_id=actor,
            payload=payload,
        )
        self.events.append(e)
        return e

    def questionnaire(self, qn: str, **kw: Any) -> None:
        self.add("questionnaire.created", qn, origin=kw.pop("origin", "live"), source="import", **kw)

    def approve(self, q: str, *, origin: str = "live", bulk: bool = False, **kw: Any) -> Ev:
        return self.add("answer.approved", q, origin=origin, bulk=bulk, citations=0, **kw)

    def version(
        self, q: str, *, origin: str = "live", after: timedelta = timedelta(minutes=5), actor: str = "u1"
    ) -> Ev:
        return self.add(
            "answer.version_created", q, origin=origin, after=after, actor=actor, payload_origin="manual"
        )


def test_dup_events_count_once() -> None:
    s = Seq()
    s.questionnaire("QN1")
    for _ in range(3):  # the same event delivered three times
        s.add("answer.version_created", "q1", key="answer.version_created:v1", after=timedelta(minutes=5))
        s.add("answer.approved", "q1", key="answer.approved:v1:a1", citations=0)
        s.add(
            "export.validated",
            "QN1",
            key="export.validated:x1",
            kind="working",
            blocked=True,
            failures_by_check={"V1": 1},
        )
    assert q1_questions_completed(s.events, WINDOW).value == 1
    assert q5_revisions_and_reopens(s.events, WINDOW).value["median_versions"] == 1.0
    f6 = f6_export_validation(s.events, WINDOW)
    assert f6.n == 1 and f6.detail["by_check"] == {"V1": 1}


def test_reopened_counts_once_with_one_reopen() -> None:
    s = Seq()
    s.questionnaire("QN1")
    s.version("q1")
    s.approve("q1")
    s.add("answer.reopened", "q1", from_status="approved")
    s.version("q1", after=timedelta(minutes=10))
    s.approve("q1")
    assert q1_questions_completed(s.events, WINDOW).value == 1
    q5 = q5_revisions_and_reopens(s.events, WINDOW)
    assert q5.value == {"median_versions": 2.0, "reopen_rate": 1.0}


def test_currently_reopened_question_is_not_completed() -> None:
    s = Seq()
    s.questionnaire("QN1")
    s.approve("q1")
    s.add("answer.reopened", "q1", from_status="approved")
    assert q1_questions_completed(s.events, WINDOW).value == 0


def test_autosave_versions_within_60s_by_one_author_coalesce() -> None:
    s = Seq()
    s.questionnaire("QN1")
    s.version("q1")
    s.version("q1", after=timedelta(seconds=20))
    s.version("q1", after=timedelta(seconds=20))  # still within 60 s of the previous
    s.version("q1", after=timedelta(seconds=20), actor="u2")  # another author
    s.version("q1", after=timedelta(minutes=5))
    s.approve("q1")
    assert q5_revisions_and_reopens(s.events, WINDOW).value["median_versions"] == 3.0


def test_incomplete_questionnaire_excluded_from_turnaround_but_counts_in_q1() -> None:
    s = Seq()
    s.questionnaire("QN1")
    s.approve("q1", after=timedelta(hours=1))
    s.questionnaire("QN2")
    s.approve("q2")
    s.add("questionnaire.completed", "QN2", after=timedelta(hours=47, minutes=55), first_completion=True)
    assert q1_questions_completed(s.events, WINDOW).value == 2
    q6 = q6_turnaround(s.events, WINDOW)
    assert q6.n == 1 and q6.value["median"] == 48.0 and q6.detail["basis"] == {"created_at": 1}


def test_turnaround_uses_received_at_when_provided_and_first_completion_only() -> None:
    s = Seq()
    s.add("questionnaire.created", "QN1", received_at=(T0 - timedelta(hours=24)).isoformat())
    s.add("questionnaire.completed", "QN1", after=timedelta(hours=24), first_completion=True)
    s.add("questionnaire.reopened", "QN1")
    s.add("questionnaire.completed", "QN1", after=timedelta(hours=10), first_completion=False)
    q6 = q6_turnaround(s.events, WINDOW)
    assert q6.n == 1 and q6.detail["basis"] == {"received_at": 1}
    assert q6.value["median"] == 48.0 + 5 / 60


def test_historical_mixed_is_excluded_from_live_metrics() -> None:
    s = Seq()
    s.questionnaire("QN1")
    s.approve("q1")
    for i in range(10):
        s.questionnaire(f"H{i}", origin="historical_import")
        s.approve(f"h{i}", origin="historical_import")
    assert q1_questions_completed(s.events, WINDOW).value == 1
    assert q4_resolution_mix(s.events, WINDOW).n == 1


def test_concurrent_approvals_latest_wins_no_double_count() -> None:
    s = Seq()
    s.questionnaire("QN1")
    s.add("answer.approved", "q1", actor="u1", citations=0, answer_version_id="v2")
    s.add(
        "answer.approved", "q1", actor="u2", citations=0, answer_version_id="v1", after=timedelta(seconds=1)
    )
    assert q1_questions_completed(s.events, WINDOW).value == 1


def test_resolution_mix_and_manual_rate() -> None:
    s = Seq()
    s.questionnaire("QN1")
    for q in ("q1", "q2", "q3"):
        s.approve(q)
    s.add("question.marked_na", "q4")
    s.add("question.marked_restricted", "q5")
    q4 = q4_resolution_mix(s.events, WINDOW)
    assert q4.value == {"answered_manually": 3, "not_applicable": 1, "restricted": 1}
    assert q4.detail["manual_resolution_rate"] == 3 / 5


def test_missing_data_is_null_with_reason_never_zero() -> None:
    assert q1_questions_completed([], WINDOW).unavailable_reason == "no_live_questionnaires"
    assert q4_resolution_mix([], WINDOW).value is None
    assert q6_turnaround([], WINDOW).unavailable_reason == "no_completions"
    assert f6_export_validation([], WINDOW).unavailable_reason == "no_export_attempts"
    f2 = f2_recognition_rate([], WINDOW).value
    assert f2["live"] == {"value": None, "n": 0, "unavailable_reason": "no_parsed_documents"}


def _doc(
    s: Seq,
    doc: str,
    *,
    origin: str,
    adapter: str | None = "csv",
    recognized: bool = False,
    reason: str | None = None,
    unsupported: str | None = None,
    duplicate_of: str | None = None,
) -> None:
    s.add("document.uploaded", doc, origin=origin, sha256="x", size_bytes=1, duplicate_of=duplicate_of)
    if unsupported:
        s.add(
            "document.unsupported_format", doc, origin=origin, detected_type=unsupported, origin_label=origin
        )
        return
    s.add("format.detected", doc, origin=origin, adapter=adapter, confidence=1.0)
    if recognized:
        s.add("template.recognized", doc, origin=origin, template_id="T1", mapping_version=1)
        s.add("mapping.applied", doc, origin=origin, template_id="T1", mapping_version=1, reused=True)
    else:
        s.add("template.unrecognized", doc, origin=origin, reason=reason)
        s.add("mapping.applied", doc, origin=origin, template_id=f"T-{doc}", mapping_version=1, reused=False)
    s.add(
        "document.parsed",
        doc,
        origin=origin,
        adapter=adapter,
        confirmation=None if recognized else reason,
        records_by_kind={"question": 10},
        records_by_status={"extracted": 10},
        duration_ms=10,
    )


def test_format_mix_split_by_origin() -> None:
    """5 live CSVs (3 one template, 2 new), 40 historical CSVs, 3 XLSX and 1 PDF unsupported, 1 duplicate."""
    s = Seq()
    s.questionnaire("QN1")
    for i in range(3):
        _doc(s, f"L{i}", origin="live", recognized=True)
    for i in range(2):
        _doc(s, f"N{i}", origin="live", reason="new_template")
    for i in range(40):
        _doc(s, f"H{i}", origin="historical_import", recognized=i % 2 == 0, reason="new_template")
    for i in range(3):
        _doc(s, f"X{i}", origin="historical_import", unsupported="xlsx")
    _doc(s, "P0", origin="live", unsupported="pdf")
    _doc(s, "D0", origin="live", recognized=True, duplicate_of="L0")

    f1 = f1_import_outcomes(s.events, WINDOW).value
    assert f1["live"] == {"csv:duplicate": 1, "csv:parsed": 5, "none:unsupported_format": 1}
    assert f1["historical_import"] == {"csv:parsed": 40, "none:unsupported_format": 3}
    f2 = f2_recognition_rate(s.events, WINDOW).value
    assert f2["live"]["value"] == 4 / 6 and f2["historical_import"]["value"] == 0.5
    f4 = f4_manual_mapping(s.events, WINDOW).value
    assert f4["live"]["by_reason"] == {"new_template": 2} and f4["live"]["value"] == 2 / 6
    assert f9_format_demand(s.events, WINDOW).value == {
        "live": {"csv": 6, "pdf": 1},
        "historical_import": {"csv": 40, "xlsx": 3},
    }
    # Live questionnaire metrics are unaffected by the historical files.
    assert q1_questions_completed(s.events, WINDOW).value == 0


def test_template_change_is_material_and_creates_a_version() -> None:
    s = Seq()
    s.add(
        "mapping.confirmed",
        "M1",
        template_id="T1",
        version=1,
        roles_total=5,
        roles_corrected=1,
        reason="new_template",
    )
    _doc(s, "D1", origin="live", reason="material_change")
    s.add(
        "mapping.confirmed",
        "M2",
        template_id="T1",
        version=2,
        roles_total=5,
        roles_corrected=0,
        reason="material_change",
    )
    f4 = f4_manual_mapping(s.events, WINDOW).value["live"]
    assert f4["by_reason"] == {"material_change": 1} and f4["corrected_role_share"] == 0.1
    assert f3_template_reuse(s.events, WINDOW).value["live"]["T1"]["versions_created"] == 2


def test_export_validation_distribution() -> None:
    s = Seq()
    s.add("export.validated", "QN1", kind="working", blocked=True, failures_by_check={"V1": 1})
    s.add("export.validated", "QN1", kind="working", blocked=True, failures_by_check={"V7": 2})
    s.add("export.validated", "QN1", kind="completed", blocked=False, failures_by_check={})
    f6 = f6_export_validation(s.events, WINDOW)
    assert f6.value == 2 / 3 and f6.n == 3
    assert f6.detail["by_check"] == {"V1": 1, "V7": 1}
    assert f6.detail["by_kind"] == {
        "completed": {"attempts": 1, "blocked": 0},
        "working": {"attempts": 2, "blocked": 2},
    }
    assert f6.detail["defects"] == {}


def test_window_membership_uses_the_anchor_event() -> None:
    s = Seq()
    s.questionnaire("QN1")
    s.approve("q1", after=timedelta(days=40))  # after the window
    assert q1_questions_completed(s.events, WINDOW).value == 0


def test_same_events_in_any_order_give_the_same_metrics() -> None:
    s = Seq()
    s.questionnaire("QN1")
    for i in range(20):
        s.version(f"q{i}")
        s.approve(f"q{i}", bulk=True)
    _doc(s, "L0", origin="live", recognized=True)
    s.add("export.validated", "QN1", kind="working", blocked=False, failures_by_check={})
    s.add("questionnaire.completed", "QN1", first_completion=True)
    baseline = {k: (m.value, m.n, m.detail) for k, m in compute_all(s.events, WINDOW).items()}
    rng = random.Random(7)
    for _ in range(5):
        shuffled = list(s.events) + s.events[:3]  # with replays
        rng.shuffle(shuffled)
        again = {k: (m.value, m.n, m.detail) for k, m in compute_all(shuffled, WINDOW).items()}
        assert again == baseline


def test_metrics_reconstructed_from_a_real_workflow(admin_client: Any, db: Any) -> None:
    """Run the real API, then compute metrics from the stored events only."""
    from sqp.core.events import load_events
    from tests.m2_helpers import TEMPLATES, approve_ok, export, import_with, questions, save_ok, upload

    c = admin_client
    qn = import_with(c, TEMPLATES / "quillon-security-survey.csv")["questionnaire_id"]
    qs = questions(c, qn)
    for q in qs[:10]:
        approve_ok(c, save_ok(c, q, "Documented and reviewed every year."))
    for q in qs[10:12]:
        c.post(
            f"/api/questions/{q['id']}/status", json={"status": "not_applicable", "revision": q["revision"]}
        )
    export(c, qn, "completed")  # blocked: questions remain open (V2)
    export(c, qn, "working")  # clean
    import_with(c, TEMPLATES / "quillon-security-survey.csv")  # recognized, reused
    upload(c, b"%PDF-1.7 fictional", "policy.pdf")

    events = [Ev.from_row(r) for r in load_events(db)]
    now = datetime.now(UTC)
    window = Window(now - timedelta(days=1), now + timedelta(minutes=1))
    m = compute_all(events, window)
    assert m["Q1"].value == 12
    assert m["Q4"].value == {"answered_manually": 10, "not_applicable": 2}
    assert m["F1"].value["live"] == {"csv:duplicate": 1, "csv:parsed": 1, "none:unsupported_format": 1}
    assert m["F2"].value["live"]["value"] == 0.5
    assert m["F4"].value["live"]["by_reason"] == {"new_template": 1}
    assert m["F6"].value == 0.5 and m["F6"].detail["by_check"] == {"V2": 1}
    assert m["F9"].value["live"] == {"csv": 2, "pdf": 1}
    assert m["F7"].detail == {"imports": 2, "exports": 1}
    assert m["F1"].value["historical_import"] == {}
    # Drill-down returns exactly the questions behind Q1.
    assert sorted(m["Q1"].drill) == sorted(q["id"] for q in qs[:12])
