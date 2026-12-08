"""M3 acceptance at realistic volume: generated SynthCo corpora through the real API and jobs.

The small profile always runs. Larger profiles run when SQP_M3_SCALE lists them, for example
`SQP_M3_SCALE=q50,q100,a50k pytest -s tests/test_m3_scale.py`. Each run writes its measurements to
docs/evidence/m3/scale-<profile>.json. Jobs are executed in-process by the same functions the worker
calls (tests/m3_helpers.drain), one at a time: the timings are a single-worker lower bound on throughput.
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from sqp.history.jobs import run_document_job
from sqp.models import AnswerVersion, Document, Proposal, Question, Questionnaire
from tests.m3_helpers import add_file, drain, new_batch, report, run_normalization

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "eval" / "synthco"))
import generator as G  # noqa: E402

EVIDENCE = ROOT / "docs" / "evidence" / "m3"
PROFILES = ["small"] + [p for p in os.environ.get("SQP_M3_SCALE", "").split(",") if p and p != "small"]
SEARCHES = [
    "mfa enforced",
    "backup retention",
    "encryption at rest",
    "penetration test",
    "log retention",
    "incident notification",
    "access review",
    "data residency eu",
    "vulnerability sla",
    "sso saml",
]


@pytest.fixture
def admin_client(curator_admin: Any) -> Any:
    """History needs the explicit curation grant (M3.1 completion); the setup admin gets it here."""
    return curator_admin


def _confirm_layouts(c: Any, batch: str) -> tuple[int, list[str], int]:
    """Confirm one waiting file at a time, as an operator would, re-reading the batch after each (a
    confirmation re-queues files that now match a known layout). Layouts with no question column stay."""
    confirmed, jobs, skipped = 0, 0, set()
    for _ in range(50):
        rep = report(c, batch)
        waiting = [f for f in rep["files"] if f["state"] == "awaiting_mapping" and f["id"] not in skipped]
        if not waiting:
            break
        f = waiting[0]
        w = c.get(f"/api/history/files/{f['id']}").json()
        mapping = w["proposal"]["mapping"]
        if "question_text" not in mapping["roles"]:
            skipped.add(f["id"])
            continue
        r = c.post(f"/api/history/files/{f['id']}/confirm", json={"mapping": mapping})
        assert r.status_code == 200, r.text
        confirmed += 1
        jobs += drain(c)
    rep = report(c, batch)
    left = sorted(f["filename"] or f["entry_name"] for f in rep["files"] if f["state"] == "awaiting_mapping")
    return confirmed, left, jobs


@pytest.mark.parametrize("profile", PROFILES)
def test_generated_corpus_end_to_end(admin_client: Any, db: Any, profile: str) -> None:
    c = admin_client
    corpus = G.generate(profile, seed=1, pool="dev")
    t: dict[str, float] = {}
    batch = new_batch(c, f"SynthCo {profile}")

    s = time.perf_counter()
    for f in corpus.files:
        params = {k: v for k, v in (("customer_name", f.customer_name), ("answered_on", f.answered_on)) if v}
        add_file(c, batch, f.data, f.name, **params)
    t["upload_all_files"] = time.perf_counter() - s

    s = time.perf_counter()
    jobs = drain(c)
    t["process_jobs_first_pass"] = time.perf_counter() - s
    s = time.perf_counter()
    confirmations, unmappable, more = _confirm_layouts(c, batch)
    jobs += more
    t["confirm_layouts_and_process"] = time.perf_counter() - s
    rep = report(c, batch)
    ingest_seconds = t["upload_all_files"] + t["process_jobs_first_pass"] + t["confirm_layouts_and_process"]

    # Reconciliation against the generator manifest.
    expected_qn = len(corpus.questionnaires)
    expected_answers = sum(1 for q in corpus.questionnaires for r in q.rows if r.choice or r.explanation)
    expected_rows = corpus.answer_rows
    qn = db.scalar(
        select(func.count()).select_from(Questionnaire).where(Questionnaire.origin == "historical")
    )
    questions = db.scalar(
        select(func.count())
        .select_from(Question)
        .join(Questionnaire)
        .where(Questionnaire.origin == "historical")
    )
    answers = db.scalar(
        select(func.count()).select_from(AnswerVersion).where(AnswerVersion.origin == "historical")
    )
    states = rep["summary"]["files_by_state"]
    assert qn == expected_qn, (qn, expected_qn, states)
    assert questions == expected_rows
    assert answers == expected_answers
    assert rep["checks"]["every_file_has_one_state"] and rep["checks"]["every_record_classified"]
    assert states.get("duplicate") == 1  # the byte-identical re-upload
    assert unmappable == ["pricing_sheet.csv"]
    assert rep["ingestion_complete"] is False  # an unresolved file keeps the batch honest
    # Every generated dialect has a recognizable layout: none needs an operator to confirm it.
    assert confirmations == 0

    # Copies and revisions: compare questionnaire families (who is grouped with whom) with the manifest.
    gen_of: dict[str, str] = {}
    for gf in corpus.files:
        if gf.kind == "questionnaire":
            gen_of[gf.name] = gf.questionnaire or ""
        for m in gf.archive_members:
            gen_of[m["name"]] = m["questionnaire"]
    gen_by_db: dict[str, str] = {}
    for f in rep["files"]:
        if f["questionnaire"] and f["state"] == "extracted":
            gen_by_db[f["questionnaire"]["id"]] = gen_of[Path(f["entry_name"] or f["filename"]).name]
    gold_family: dict[str, str] = {}
    for gq in corpus.questionnaires:
        gold_family[gq.id] = gold_family.get(gq.relation["of"], gq.relation["of"]) if gq.relation else gq.id
    found_family = {
        gen_by_db[str(qid)]: str(fid)
        for qid, fid in db.execute(
            select(Questionnaire.id, Questionnaire.family_id).where(Questionnaire.origin == "historical")
        )
        if str(qid) in gen_by_db
    }

    def same_pairs(fam: dict[str, str]) -> set[tuple[str, str]]:
        groups: dict[str, list[str]] = {}
        for q, f in fam.items():
            groups.setdefault(f, []).append(q)
        return {(a, b) for g in groups.values() for a in g for b in g if a < b}

    gold_pairs, found_pairs = same_pairs(gold_family), same_pairs(found_family)
    rel_tp = len(gold_pairs & found_pairs)

    # Retried jobs must not duplicate anything.
    s = time.perf_counter()
    make, settings = c.app.state.sessionmaker, c.app.state.settings
    docs = db.scalars(select(Document.id).where(Document.ingest_state == "extracted")).all()
    for d in docs:
        run_document_job(str(d), make, settings)
    t["reprocess_all_extracted_documents"] = time.perf_counter() - s
    db.expire_all()
    assert (
        db.scalar(select(func.count()).select_from(AnswerVersion).where(AnswerVersion.origin == "historical"))
        == answers
    )

    # Re-importing the same files in a new batch creates no questionnaires.
    batch2 = new_batch(c, f"SynthCo {profile} re-import")
    s = time.perf_counter()
    for f in corpus.files:
        add_file(c, batch2, f.data, f.name)
    drain(c)
    t["reimport_all_files"] = time.perf_counter() - s
    db.expire_all()
    assert (
        db.scalar(select(func.count()).select_from(Questionnaire).where(Questionnaire.origin == "historical"))
        == qn
    )

    # Normalization (default grouping), then a rerun that must not duplicate candidates.
    s = time.perf_counter()
    run = run_normalization(c)
    t["normalization_run"] = time.perf_counter() - s
    assert run["status"] == "completed", run
    open1 = c.get("/api/history/candidates?limit=1").json()["open_counts"]
    s = time.perf_counter()
    run2 = run_normalization(c)
    t["normalization_rerun"] = time.perf_counter() - s
    open2 = c.get("/api/history/candidates?limit=1").json()["open_counts"]
    assert open1 == open2
    db.expire_all()
    live_props = db.scalar(select(func.count()).select_from(Proposal).where(Proposal.run_id == run2["id"]))
    assert live_props == open2["proposals"] + open2["attention"]
    cov = c.get("/api/history/coverage").json()
    assert cov["reconciles"] is True

    # Search latency.
    lat = []
    for _ in range(3):
        for q in SEARCHES:
            s = time.perf_counter()
            r = c.get(f"/api/history/search?q={q}&limit=50")
            lat.append((time.perf_counter() - s) * 1000)
            assert r.status_code == 200
    q_s = time.perf_counter()
    c.get("/api/history/candidates?lane=proposals&status=open&sort=demand&limit=100")
    t["queue_first_page"] = time.perf_counter() - q_s

    out = {
        "profile": profile,
        "measured_on": "single in-process worker, local PostgreSQL 16 (development container)",
        "files_uploaded": len(corpus.files),
        "questionnaires": qn,
        "answer_rows": expected_rows,
        "historical_answers": answers,
        "jobs_run": jobs,
        "layout_confirmations": confirmations,
        "unmappable_files": unmappable,
        "files_by_state": states,
        "same_family_pairs_gold": len(gold_pairs),
        "same_family_pairs_found": len(found_pairs),
        "same_family_pairs_correct": rel_tp,
        "ingest_seconds": round(ingest_seconds, 2),
        "timings_seconds": {k: round(v, 3) for k, v in t.items()},
        "run_stats": {k: v for k, v in run["stats"].items() if isinstance(v, (int, float))},
        "open_counts": open2,
        "coverage": {
            k: cov.get(k)
            for k in (
                "answers",
                "answers_with_claims",
                "answers_excluded",
                "claims",
                "claims_by_state",
                "excluded_by_reason",
            )
        },
        "search_ms": {
            "n": len(lat),
            "median": round(statistics.median(lat), 1),
            "p95": round(sorted(lat)[int(len(lat) * 0.95) - 1], 1),
            "max": round(max(lat), 1),
        },
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / f"scale-{profile}.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
