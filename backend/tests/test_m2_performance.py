"""Wall-clock timings for the largest fictional template (2,405 questions) through the real API.

The bounds are deliberately loose (a slow CI runner must not fail them); the measured values are
printed and recorded in docs/evidence/M2.md. Run with `pytest -s tests/test_m2_performance.py`.
"""

from __future__ import annotations

import time
from typing import Any

from tests.m2_helpers import TEMPLATES, bulk_approve, export, questions, save_ok, upload_ok
from tests.test_m2_workflow import _tamarack_fix


def test_tamarack_2405_questions_timings(admin_client: Any) -> None:
    c = admin_client
    path = TEMPLATES / "tamarack-supplier-assessment.csv"
    t: dict[str, float] = {}

    s = time.perf_counter()
    up = upload_ok(c, path)
    t["upload_and_detect"] = time.perf_counter() - s
    keys = ("header_row", "roles", "write_authorized", "constraints")
    mapping = {k: up["proposal"]["mapping"][k] for k in keys}
    _tamarack_fix(mapping)

    s = time.perf_counter()
    r = c.post(f"/api/imports/{up['document']['id']}/preview", json={"mapping": mapping})
    t["preview_with_counts"] = time.perf_counter() - s
    assert r.json()["questions"] == 2405

    s = time.perf_counter()
    res = c.post(f"/api/imports/{up['document']['id']}/confirm", json={"mapping": mapping}).json()
    t["confirm_and_create"] = time.perf_counter() - s
    qn = res["questionnaire_id"]

    s = time.perf_counter()
    qs = questions(c, qn)
    t["list_questions"] = time.perf_counter() - s
    assert len(qs) == 2405

    full = [q for q in qs if q["slots"] == ["choice", "text"]][:500]
    s = time.perf_counter()
    saved = [save_ok(c, q, "Approved explanation for the performance check.", "Yes") for q in full]
    t["save_500_answers"] = time.perf_counter() - s

    s = time.perf_counter()
    body = bulk_approve(c, qn, saved)
    t["bulk_approve_500"] = time.perf_counter() - s
    assert len(body["approved"]) == 500

    s = time.perf_counter()
    r = c.post(f"/api/questionnaires/{qn}/export-plan", json={"kind": "working"})
    t["export_plan_1000_fields"] = time.perf_counter() - s
    assert r.json()["writes"] == 1000

    s = time.perf_counter()
    r = export(c, qn, "working", confirm_structural_extensions=True)
    t["export_generate_and_verify"] = time.perf_counter() - s
    assert r.status_code == 201, r.text

    print("\nTamarack (2,405 questions, 221 KB) timings, seconds:")
    for k, v in t.items():
        print(f"  {k:30s} {v:6.2f}")
    assert t["confirm_and_create"] < 30 and t["export_generate_and_verify"] < 30
