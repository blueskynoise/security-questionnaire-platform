"""Regression fixtures from the M3.1 analysis of missed contradictions (docs/evidence/M3.1.md §5).

Each fixture is a pair of synthetic statements that a careful reviewer would treat as conflicting, and
that the M3 engine did not relate as a conflict. They are strict xfails: when an engine change starts
detecting one, the test XPASSes and fails, so the fixture must be promoted to a plain assertion
deliberately. Pairs whose gold assertions differ only in period must never be called a contradiction.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from sqp.normalization import engine

FIX = json.loads((Path(__file__).parent / "fixtures" / "contradiction_misses.json").read_text())["fixtures"]
CONFLICT = {"contradiction", "value_conflict", "exception"}


def _relations(a: str, b: str) -> set[str]:
    """Engine relation kinds; an overstatement against a negative exception is reported as 'exception'."""
    recs = [
        engine.Record(id="q1#1", questionnaire="q1", question="Q", answer=a, answered_on=date(2025, 1, 1)),
        engine.Record(id="q2#1", questionnaire="q2", question="Q", answer=b, answered_on=date(2025, 6, 1)),
    ]
    res = engine.run(recs, engine.Config(mode="exact", self_names=("SynthCo",)))
    return {
        "exception"
        if x.kind == "overstatement" and x.detail.startswith("A universal statement and an exception")
        else x.kind
        for x in res.conflicts
    }


@pytest.mark.parametrize("fx", [f for f in FIX if not f["period_difference"]], ids=lambda f: f["id"])
def test_missed_contradiction_is_related(fx: dict) -> None:
    kinds = _relations(fx["a"], fx["b"])
    if not kinds & CONFLICT:
        pytest.xfail(f"known miss ({fx['cause']}): engine relations {sorted(kinds) or 'none'}")
    # Detected now: promote this fixture (remove it from the xfail list) so it stays detected.
    pytest.fail(f"fixture now detected as {sorted(kinds & CONFLICT)}: promote it to a plain regression test")


@pytest.mark.parametrize("fx", [f for f in FIX if f["period_difference"]], ids=lambda f: f["id"])
def test_period_difference_is_not_called_a_contradiction(fx: dict) -> None:
    assert not _relations(fx["a"], fx["b"]) & CONFLICT


def test_fixture_inventory() -> None:
    causes = {f["cause"] for f in FIX}
    assert causes <= {
        "candidate_discovery",
        "threshold",
        "lexical_normalization",
        "interpretation",
        "missing_scope",
        "misclassification",
        "other",
    }
    assert len(FIX) >= 49
