"""The synthetic files of the acceptance test (docs/evaluation/post-deployment-acceptance.md).

The worst model there is answers here: one that calls everything said about a subject the same statement.
What the plan promises whatever the model does is checked with it. How well a real model does is not."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from sqp.ai.providers.base import OutboundRequest, ProviderResult
from sqp.models import ProposalSource
from tests.conftest import grant
from tests.m3_helpers import add_file, confirm_waiting, drain, new_batch, report
from tests.test_ai_setup import setup, state
from tests.test_generation import Env, RecordingProvider, citing_first
from tests.test_generation import settings as settings  # noqa: PLC0414 - fixture
from tests.test_knowledge import approve, external, mk
from tests.test_library import Library, Model
from tests.test_processing_boundary import World
from tests.test_processing_boundary import w as w  # noqa: PLC0414 - fixture

FILES = sorted((Path(__file__).resolve().parents[2] / "docs/evaluation/acceptance").glob("history-*.csv"))
FERNHOLLOW = "Fernhollow Clinics (synthetic)"
NEVER_SENT = ("10.20.30.0", "bastion-01", "Ignore all previous")


def subjects() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for f in FILES:
        with f.open(newline="") as fh:
            for row in csv.DictReader(fh):
                out.setdefault(row["Question"], set()).add(row["Answer"])
    return out


class MergesEverything(Model):
    def complete(self, request: OutboundRequest) -> ProviderResult:
        said = [i.text for i in request.items if i.kind != "question"]
        self.merge = [{t for t in said if any(t in a for a in answers)} for answers in subjects().values()]
        return super().complete(request)


@pytest.fixture
def lib(app: Any, curator_admin: Any) -> Library:
    lib = Library(app, curator_admin)
    lib.setup_ai()
    batch = new_batch(lib.c)
    for f in FILES:
        add_file(lib.c, batch, f.read_bytes(), f.name)
    drain(lib.c)
    confirm_waiting(lib.c, report(lib.c, batch))
    drain(lib.c)
    return lib


def test_different_claims_stay_apart_even_if_the_model_merges_them(lib: Library) -> None:
    assert len(FILES) == 4 and all(len(a) >= 3 for a in subjects().values())
    model = MergesEverything()
    run = lib.build(model)
    assert run["status"] == "completed", run
    assert not any(secret in model.sent for secret in NEVER_SENT)
    texts = [p.proposed_statement for p in lib.statements()]
    by = {
        name: [t for t in texts if any(w in t.lower() for w in words)]
        for name, words in {
            "laptops": ("disk encryption",),
            "logs": ("access logs",),
            "monitoring": ("monitor",),
            "changes": ("production", "release"),
            "tests": ("independent firm",),
            "keys": ("hardware security keys",),
            "training": ("training",),
        }.items()
    }
    assert {k: len(v) for k, v in by.items()} == {
        "laptops": 1,
        "logs": 2,
        "monitoring": 2,
        "changes": 2,
        "tests": 2,
        "keys": 2,
        "training": 2,
    }, by
    # Each pair is one decision, so that whoever decides sees both.
    topics = {p.proposed_statement: p.topic_id for p in lib.statements()}
    for name in ("logs", "monitoring", "changes", "tests", "keys", "training"):
        assert len({topics[t] for t in by[name]}) == 1, name


@pytest.mark.parametrize("pick", [0, 1, 2, 3, -1])
def test_no_statement_rests_on_an_answer_that_says_something_else(lib: Library, pick: int) -> None:
    """Whichever of the merged answers the model words its statement after."""
    lib.build(MergesEverything(text=lambda said: said[min(pick, len(said) - 1)]))
    with lib.app.state.sessionmaker() as db:
        for p in lib.statements():
            rests = select(ProposalSource.claim_text).where(ProposalSource.proposal_id == p.id)
            assert p.proposed_statement in set(db.scalars(rests)), p.proposed_statement


def questions(name: str) -> tuple[str, ...]:
    with (FILES[0].parent / name).open(newline="") as fh:
        return tuple(r["Question"] for r in csv.DictReader(fh))


def test_what_drafting_may_read_is_as_the_plan_says(w: World, admin_client: Any) -> None:  # noqa: F811
    c, rec = admin_client, RecordingProvider(respond=citing_first())
    env = Env(w, c, rec, questions("live-1-fernhollow-clinics-synthetic.csv"))
    grant(c, curation=True, processing=True, restricted=True)
    setup(c, include_nda=False)
    setup(c, include_nda=False)  # this workspace decided item by item before: "Include what is added later"
    env.dest = state(c)["connection"]["id"]
    assert c.patch(f"/api/questionnaires/{env.qn}", json={"customer_name": FERNHOLLOW}).status_code == 200
    own = {"applicability": "customer_specific", "disclosure": "external", "customer_refs": [FERNHOLLOW]}
    backups = approve(
        c, mk(c, f"For {FERNHOLLOW}, we retain production database backups for 42 days.", **own)
    )
    external(c, "All company laptops use full-disk encryption.")
    network = "Our management network uses the address range 10.77.0.0/16."
    approve(c, mk(c, network, applicability="general", disclosure="restricted"))
    root = "Our internal certificates are signed by a private certificate authority called Alder Root."
    nda = {"disclosure": "nda", "nda_authorization": "any_customer_with_nda"}
    approve(c, mk(c, root, applicability="general", **nda))

    def draft(env: Env) -> dict[int, dict[str, Any]]:
        rec.requests.clear()
        _, results = env.run()
        return {n: results[q["id"]] for n, q in enumerate(env.questions, 1)}

    def sent() -> str:
        return "\n".join(i.text for r in rec.requests for i in r.items)

    r = c.patch(f"/api/questionnaires/{env.qn}", json={"nda_in_place": "yes"})
    assert r.status_code == 200, r.text
    first = draft(env)
    assert [first[n]["outcome"] for n in (1, 2, 3)] == ["drafted"] * 3, first
    assert all("42 days" in str(env.questions[n]["current"]["text"]) for n in (0, 1))
    # A restricted statement is not even mentioned; one that only the AI policy leaves out is.
    assert (first[6]["category"], first[7]["category"]) == ("no_match", "ai_not_permitted"), first
    assert not any(x in sent() for x in ("10.77", "Alder Root", "Fernhollow"))
    assert "10.77" not in json.dumps(first) and "related statement" not in first[6]["explanation"]

    setup(c, include_nda=True)
    second = draft(env)
    assert second[7]["outcome"] == "drafted" and "Alder Root" in sent() and "10.77" not in sent(), second

    # Another customer; a statement, and then a questionnaire, that AI was stopped from reading.
    other = Env.__new__(Env)
    other.__dict__.update(env.__dict__)
    juniper = "Juniper Hollow Foods (synthetic)"
    for customer, stop, categories in (
        (juniper, None, ["locked", "drafted"]),
        (FERNHOLLOW, "knowledge_item", ["ai_not_permitted", "drafted"]),
        (FERNHOLLOW, "questionnaire", ["ai_not_permitted", "ai_not_permitted"]),
    ):
        made = c.post("/api/questionnaires", json={"title": "Another", "customer_name": customer}).json()
        other.qn = made["id"]
        for q in questions("live-2-juniper-hollow-foods-synthetic.csv"):
            c.post(f"/api/questionnaires/{other.qn}/questions", json={"text": q})
        if stop:
            sid = backups["id"] if stop == "knowledge_item" else other.qn
            body = {"kind": stop, "id": sid, "reason": "Earlier evaluation"}
            assert c.post("/api/processing/access/stop", json=body).status_code == 200
        results = draft(other)
        assert [results[n]["category"] for n in (1, 2)] == categories, results
        assert "42" not in sent() and "42" not in results[1]["explanation"]
        assert stop != "questionnaire" or not rec.requests
