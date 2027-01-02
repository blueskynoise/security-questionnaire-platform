"""One AI setup (D30): a connection, purposes, standing permission, one readiness list, access by name."""

from __future__ import annotations

import random
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.ai.providers.anthropic import AnthropicProvider
from sqp.ai.providers.base import ProviderError
from sqp.ai.providers.recording import RecordingProvider
from sqp.models import AIDestination, Event, ProcessingPolicy, ProcessingRecordAuthorization, Workspace
from sqp.models._types import utcnow
from sqp.processing import admin
from sqp.processing.boundary import Ref, digest, filter_eligible
from sqp.processing.eligibility import Identifiers, Mode, Sensitivity, Workload
from tests.conftest import create_login_person, grant, login_ready, new_client
from tests.test_generation import ENCRYPTED, Env, citing_first
from tests.test_generation import settings as settings  # noqa: PLC0414 - fixture
from tests.test_knowledge import approve, external, mk, revise
from tests.test_processing_boundary import World
from tests.test_processing_boundary import w as w  # noqa: PLC0414 - fixture

G, N = Workload.GENERATION, Workload.NORMALIZATION
TEST = {"provider": "deterministic", "model": "deterministic-v1", "credential_ref": None}


def setup(c: Any, *, status: int = 200, **kw: Any) -> dict[str, Any]:
    body = {**TEST, "answers": True, "library": False, "confirm": True, **kw}
    r = c.put("/api/processing/setup", json=body)
    assert r.status_code == status, r.text
    return r.json()  # type: ignore[no-any-return]


def state(c: Any) -> dict[str, Any]:
    r = c.get("/api/processing/setup")
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def reasons(w: World, workload: Workload, kind: str, sid: Any) -> set[str]:
    with w.db() as db:
        dest = db.scalar(select(AIDestination.id))
        found = filter_eligible(
            db,
            w.app.state.settings,
            workload=workload,
            destination_id=dest,
            items=[Ref(kind, uuid.UUID(str(sid)))],
        )
        return {r.value for r in found[0][1].reasons}


def live(c: Any, title: str = "Synthetic vendor review") -> tuple[str, str]:
    qn = c.post("/api/questionnaires", json={"title": title}).json()["id"]
    q = c.post(f"/api/questionnaires/{qn}/questions", json={"text": "Is customer data encrypted at rest?"})
    assert q.status_code == 201, q.text
    return qn, c.get(f"/api/questionnaires/{qn}/questions").json()[0]["id"]


@pytest.fixture
def c(admin_client: Any) -> Any:
    grant(admin_client, curation=True, processing=True)
    return admin_client


# --- turning it on ---------------------------------------------------------------------------------------


def test_one_confirmed_step_makes_drafting_ready(w: World, c: Any, db: Session) -> None:
    external(c, ENCRYPTED)
    _, question = live(c)
    before = state(c)
    assert before["connection"] is None and before["purposes"] == {"answers": False, "library": False}
    assert [p["code"] for p in before["readiness"]["answers"]["problems"]] == ["no_connection"]

    refused = setup(c, status=409, confirm=False)
    assert refused["error"]["code"] == "expansion_requires_confirmation"
    summary = " ".join(refused["error"]["details"]["summary"])
    assert "every approved statement that answers may use" in summary and "add later too" in summary
    assert db.scalar(select(AIDestination)) is None, "an unconfirmed setup changes nothing at all"

    setup(c)
    after = state(c)
    assert after["purposes"] == {"answers": True, "library": False}
    assert after["readiness"]["answers"] == {**after["readiness"]["answers"], "ready": True, "problems": []}
    assert reasons(w, G, "question", question) == set()
    # Everything added later is covered without another approval.
    _, later = live(c, "A later questionnaire")
    assert reasons(w, G, "question", later) == set()
    policy = db.scalar(select(ProcessingPolicy).order_by(ProcessingPolicy.version.desc()))
    assert policy is not None and policy.standing == {
        "knowledge": ["generation"],
        "questionnaire": ["generation"],
        "import_batch": ["generation"],
    }
    assert "standing:knowledge:+generation" in policy.changes["expansions"]


def test_purposes_stay_separate(w: World, c: Any) -> None:
    s = w.source()
    setup(c, answers=False, library=True)
    assert reasons(w, N, "question", s["q"]) == set()
    assert reasons(w, G, "question", s["q"])  # building the library never authorizes drafting
    _, question = live(c)
    assert "source_unauthorized" in reasons(w, N, "question", question)
    setup(c, answers=True, library=False)
    assert reasons(w, N, "question", s["q"])
    assert state(c)["purposes"] == {"answers": True, "library": False}


def test_a_workspace_set_up_item_by_item_can_include_what_is_added_later(w: World, c: Any) -> None:
    """Before one setup existed, every source was allowed on its own. After an upgrade both purposes show as
    on, and nothing added since is covered."""
    dest = w.destination(provider="deterministic", model="deterministic-v1", cred=None)
    w.policy(Mode.AUTHORIZED_SOURCES, dest, workloads=["generation", "normalization"])
    _, question = live(c)
    st = state(c)
    assert st["purposes"] == {"answers": True, "library": True} == st["one_by_one"]
    assert reasons(w, G, "question", question)
    # Saving the same settings is not a no-op: it asks for what is missing, and only then grants it.
    refused = setup(c, library=True, status=409, confirm=False)
    assert refused["error"]["code"] == "expansion_requires_confirmation"
    setup(c, library=True)
    assert state(c)["one_by_one"] == {"answers": False, "library": False}
    assert reasons(w, G, "question", question) == set()


def test_turning_everything_off_needs_no_confirmation_and_stops_requests(w: World, c: Any) -> None:
    _, question = live(c)
    setup(c)
    setup(c, answers=False, confirm=False)
    st = state(c)
    assert st["purposes"] == {"answers": False, "library": False}
    assert [p["code"] for p in st["readiness"]["answers"]["problems"]][0] == "processing_disabled"
    assert "processing_disabled" in reasons(w, G, "question", question)


def test_changing_the_model_asks_again(w: World, c: Any) -> None:
    setup(c)
    body = {"provider": "anthropic", "model": "claude-sonnet-5-5", "credential_ref": "env:ANTHROPIC_API_KEY"}
    refused = setup(c, status=409, confirm=False, **body)
    assert any("claude-sonnet-5-5 at Anthropic" in line for line in refused["error"]["details"]["summary"])
    assert state(c)["connection"]["provider"] == "deterministic", "the old connection is untouched"
    setup(c, **body)
    assert state(c)["connection"]["model"] == "claude-sonnet-5-5"
    assert [p["code"] for p in state(c)["readiness"]["answers"]["problems"]] == [
        "credential_missing",
        "no_statements",
    ]


def test_only_an_administrator_changes_the_connection(w: World, c: Any, app: Any) -> None:
    setup(c)
    person = create_login_person(c, "lead@example.test", ["compliance"])
    grant(c, person, curation=True, processing=True)
    other = new_client(app)
    login_ready(other, "lead@example.test", "a fine long password 1")
    assert other.get("/api/processing/setup").json()["can"] == {
        "manage": True,
        "connection": False,
        "limits": False,
    }
    r = other.put(
        "/api/processing/setup",
        json={"provider": "anthropic", "model": "claude-haiku-5-5", "answers": True, "library": False},
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "connection_admin_only"


# --- standing permission never outranks a narrower decision ----------------------------------------------


def test_standing_permission_covers_only_approved_wording_in_force(w: World, c: Any) -> None:
    setup(c)
    shared = external(c, ENCRYPTED)
    internal = approve(
        c, mk(c, "Keys are kept in a hardware module.", applicability="general", disclosure="internal")
    )
    assert reasons(w, G, "knowledge_revision", shared["approved_revision_id"]) == set()
    assert reasons(w, G, "knowledge_revision", internal["approved_revision_id"]) == {"excluded_by_policy"}
    draft = mk(c, "Backups are encrypted.", applicability="general", disclosure="external")
    assert reasons(w, G, "knowledge_revision", draft["latest_revision_id"])
    # New wording is not covered until it is approved.
    r = revise(c, shared, statement="Customer data is encrypted at rest with AES-256-GCM.")
    assert r.status_code in (200, 201), r.text
    newest = c.get(f"/api/knowledge/{shared['id']}").json()["latest_revision_id"]
    assert newest != shared["approved_revision_id"]
    assert reasons(w, G, "knowledge_revision", newest)


NDA: dict[str, Any] = {"disclosure": "nda", "nda_authorization": "any_customer_with_nda"}


def test_sharing_with_customers_and_reading_by_ai_are_separate_decisions(w: World, c: Any) -> None:
    """Approving a statement for customers authorizes no AI by itself, and the other way round."""
    nda = approve(c, mk(c, "Penetration tests are run every year.", applicability="general", **NDA))
    rev = nda["approved_revision_id"]
    w.policy(
        Mode.AUTHORIZED_SOURCES, w.destination(provider="deterministic", model="deterministic-v1", cred=None)
    )
    assert reasons(w, G, "knowledge_revision", rev) >= {"record_unauthorized"}
    # The setting decides for every approved statement at once, and what it leaves out is part of it.
    setup(c, include_nda=False)
    assert state(c)["include_nda"] is False
    assert reasons(w, G, "knowledge_revision", rev) == {"excluded_by_policy"}
    one = c.get(f"/api/processing/access/knowledge_item/{nda['id']}").json()
    assert (one["state"], one["rule"]) == ("not_included", "nda")
    # Nothing about sharing changed: the statement is still approved for customers under NDA.
    assert c.get(f"/api/knowledge/{nda['id']}").json()["status"] == "approved"
    # Leaving the choice out keeps it, also when something else is changed.
    setup(c, library=True)
    assert reasons(w, G, "knowledge_revision", rev) == {"excluded_by_policy"}


def test_including_nda_statements_is_confirmed_and_leaving_them_out_is_not(w: World, c: Any) -> None:
    setup(c, include_nda=True)
    assert setup(c, include_nda=False, confirm=False)["status"] == "active"
    r = setup(c, include_nda=True, confirm=False, status=409)["error"]
    assert r["code"] == "expansion_requires_confirmation" and r["details"]["expansions"] == ["knowledge:+nda"]
    assert "also those under NDA" in r["details"]["summary"][0]
    out = setup(c, include_nda=False, library=True, confirm=False, status=409)["error"]["details"]
    assert "except those for customers under NDA" in out["summary"][0]
    bad = c.post(
        "/api/processing/policy",
        json={"mode": "authorized_sources", "knowledge_excluded": ["restricted"], "confirm_expansion": True},
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "knowledge_excluded"


def test_one_statement_can_be_an_exception_either_way(w: World, c: Any) -> None:
    setup(c, include_nda=False)
    nda = approve(c, mk(c, "Penetration tests are run every year.", applicability="general", **NDA))
    open_ = external(c, ENCRYPTED)
    rev = nda["approved_revision_id"]
    body = {"kind": "knowledge_item", "id": nda["id"], "confirm": True}
    assert c.post("/api/processing/access/allow", json=body).status_code == 200
    assert reasons(w, G, "knowledge_revision", rev) == set()
    assert c.get(f"/api/processing/access/knowledge_item/{nda['id']}").json()["rule"] == "allowed_itself"
    # The exception is for this wording. Another one is left out again until someone says so.
    changed = approve(c, revise(c, nda, statement="Penetration tests are run twice a year.", **NDA).json())
    assert reasons(w, G, "knowledge_revision", changed["approved_revision_id"]) == {"excluded_by_policy"}
    # A stop wins over the policy, and stays when the wording changes.
    c.post("/api/processing/access/stop", json={"kind": "knowledge_item", "id": open_["id"], "reason": "x"})
    newer = approve(
        c, revise(c, open_, statement="Customer data is encrypted at rest with AES-256-GCM.").json()
    )
    assert "held" in reasons(w, G, "knowledge_revision", newer["approved_revision_id"])


def test_an_older_permission_does_not_outlive_the_choice_to_leave_nda_out(w: World, c: Any) -> None:
    """Workspaces set up before had every statement allowed one by one. Leaving NDA out covers those too."""
    nda = approve(c, mk(c, "Penetration tests are run every year.", applicability="general", **NDA))
    rev, body = nda["approved_revision_id"], {"kind": "knowledge_item", "id": nda["id"], "confirm": True}
    with w.db() as db:
        admin.authorize_record(db, w.actor, "knowledge_revision", uuid.UUID(rev), confirm=True)
        db.commit()
    setup(c, include_nda=False)
    assert reasons(w, G, "knowledge_revision", rev) == {"excluded_by_policy"}
    assert c.get(f"/api/processing/access/knowledge_item/{nda['id']}").json()["rule"] == "nda"
    # Allowed since, it is an exception. Other settings don't end it; leaving NDA out anew does.
    assert c.post("/api/processing/access/allow", json=body).status_code == 200
    assert reasons(w, G, "knowledge_revision", rev) == set()
    setup(c, include_nda=False, library=True)
    assert reasons(w, G, "knowledge_revision", rev) == set()
    setup(c, include_nda=True, library=True)
    setup(c, include_nda=False, library=True)
    assert reasons(w, G, "knowledge_revision", rev) == {"excluded_by_policy"}


def advanced(c: Any, **kw: Any) -> dict[str, Any]:
    """A change made in Advanced: everything else stays as it is."""
    now = c.get("/api/processing/policy").json()["current"]
    body = {
        "mode": now["mode"],
        "sensitivity": now["sensitivity"],
        "identifiers": now["identifiers"],
        "dual_approval": now["dual_approval"],
        "destinations": {k: v["workloads"] for k, v in now["destinations"].items()},
        "confirm_expansion": True,
        **kw,
    }
    r = c.post("/api/processing/policy", json=body)
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def test_a_restricted_statement_cannot_be_allowed_in_any_way(w: World, c: Any) -> None:
    grant(c, curation=True, processing=True, restricted=True)
    setup(c)
    item = approve(c, mk(c, "A limited disclosure.", applicability="general", disclosure="restricted"))
    rev = item["approved_revision_id"]
    body = {"kind": "knowledge_item", "id": item["id"], "confirm": True}
    record = {"subject_kind": "knowledge_revision", "subject_id": rev, "confirm": True}
    for change in ({}, {"standing": {}}, {"mode": "explicit_records"}):
        if change:
            advanced(c, **change)
        for url, asked in (("/api/processing/access/allow", body), ("/api/processing/records", record)):
            r = c.post(url, json=asked)
            assert r.status_code == 409 and r.json()["error"]["code"] == "statement_never_sent"
        assert c.get(f"/api/processing/access/knowledge_item/{item['id']}").json()["rule"] == "restricted"
    # Nor does a permission from before that was refused.
    with w.db() as db:
        db.add(
            ProcessingRecordAuthorization(
                subject_kind="knowledge_revision",
                subject_id=uuid.UUID(rev),
                content_digest=digest("A limited disclosure."),
                status="authorized",
                created_by=w.actor,
                created_at=utcnow(),
            )
        )
        db.commit()
    assert reasons(w, G, "knowledge_revision", rev) == {"record_unauthorized"}


def test_deciding_one_by_one_works_and_says_what_is_allowed(w: World, c: Any) -> None:
    """Advanced, Permission: One by one. Everything is allowed by itself, and new things are not included."""
    from tests.test_generation import Env, citing_first

    env = Env(w, c, RecordingProvider(respond=citing_first()), ("Is customer data encrypted at rest?",))
    item = external(c, ENCRYPTED)
    setup(c)
    advanced(c, standing={})
    url = f"/api/generation/status/{env.qn}"
    assert not c.get(url).json()["readiness"]["ready"]
    for kind, sid in (("questionnaire", env.qn), ("knowledge_item", item["id"])):
        one = f"/api/processing/access/{kind}/{sid}"
        assert c.get(one).json()["state"] == "not_included"
        r = c.post("/api/processing/access/allow", json={"kind": kind, "id": sid, "confirm": True})
        assert r.status_code == 200 and c.get(one).json()["state"] == "allowed"
    assert c.get(url).json()["readiness"]["ready"]
    _, results = env.run()
    assert [r["outcome"] for r in results.values()] == ["drafted"]


def test_single_records_only_never_says_that_a_questionnaire_is_allowed(w: World, c: Any) -> None:
    setup(c)
    external(c, ENCRYPTED)
    advanced(c, mode="explicit_records")
    qn, q = live(c)
    body = {"kind": "questionnaire", "id": qn, "confirm": True}
    r = c.post("/api/processing/access/allow", json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "single_records_only"
    assert c.get(f"/api/processing/access/questionnaire/{qn}").json()["state"] == "not_included"
    codes = [p["code"] for p in c.get(f"/api/generation/status/{qn}").json()["readiness"]["problems"]]
    assert "questionnaire_not_allowed" in codes
    with w.db() as db:
        admin.authorize_record(db, w.actor, "question", uuid.UUID(q), confirm=True)
        db.commit()
    codes = [p["code"] for p in c.get(f"/api/generation/status/{qn}").json()["readiness"]["problems"]]
    assert "questionnaire_not_allowed" not in codes
    # A stop can still be taken back.
    c.post("/api/processing/access/stop", json={"kind": "questionnaire", "id": qn, "reason": "x"})
    assert c.post("/api/processing/access/allow", json=body).status_code == 200


def test_a_purpose_that_is_off_is_off_on_every_connection(w: World, c: Any) -> None:
    first = w.destination(provider="deterministic", model="deterministic-v1", cred=None)
    second = w.destination(provider="anthropic", model="claude-haiku-5-5", cred="env:ANTHROPIC_API_KEY")
    answers, library = ["generation"], ["normalization"]
    both = {"knowledge": answers, "questionnaire": answers, "import_batch": [*answers, *library]}
    body = {
        "mode": "authorized_sources",
        "destinations": {first: ["normalization"], second: ["generation"]},
        "standing": both,
        "confirm_expansion": True,
    }
    assert c.post("/api/processing/policy", json=body).status_code == 201
    assert state(c)["purposes"] == {"answers": True, "library": True}
    # What stays on keeps the connection it has.
    setup(c, answers=True, library=False, confirm=False)
    grants = c.get("/api/processing/policy").json()["current"]["destinations"]
    assert {k: v["workloads"] for k, v in grants.items()} == {second: ["generation"]}
    setup(c, answers=False, library=False, confirm=False)
    assert c.get("/api/processing/policy").json()["current"]["mode"] == "disabled"


def test_confirming_counts_only_for_what_was_shown(w: World, c: Any) -> None:
    setup(c)
    asked = setup(c, library=True, confirm=False, status=409)["error"]["details"]
    assert any("Names of customers are replaced" in x for x in asked["summary"]) and not asked["changed"]
    advanced(c, identifiers="original")  # somebody else, meanwhile
    again = setup(c, library=True, shown=asked["shown"], status=409)["error"]["details"]
    assert any("sent as they are" in x for x in again["summary"]) and again["changed"]
    assert not state(c)["purposes"]["library"]
    setup(c, library=True, shown=again["shown"])
    assert state(c)["purposes"]["library"]


def test_a_second_person_sees_what_they_approve(w: World, c: Any) -> None:
    setup(c)
    advanced(c, dual_approval=True)
    asked = setup(c, library=True, confirm=False, status=409)["error"]["details"]["summary"]
    assert setup(c, library=True)["status"] == "pending"
    assert state(c)["pending"]["summary"] == asked
    assert any("build the answer library" in x for x in asked)


def test_ai_access_hides_what_the_library_hides(w: World, c: Any, app: Any) -> None:
    grant(c, curation=True, processing=True, restricted=True)
    item = external(c, ENCRYPTED)
    setup(c)
    assert revise(c, item, disclosure="restricted", statement=ENCRYPTED).status_code in (200, 201)
    c.post("/api/processing/access/stop", json={"kind": "knowledge_item", "id": item["id"], "reason": "x"})
    person = create_login_person(c, "ops@example.test", ["compliance"])
    grant(c, person, curation=True, processing=True)
    other = new_client(app)
    login_ready(other, "ops@example.test", "a fine long password 1")
    assert other.get(f"/api/knowledge/{item['id']}").status_code == 404
    assert ENCRYPTED not in str(other.get("/api/processing/access").json())


def test_the_confirmation_describes_the_policy_that_will_apply(w: World, c: Any) -> None:
    dest = w.destination(provider="deterministic", model="deterministic-v1", cred=None)
    w.policy(
        Mode.AUTHORIZED_SOURCES,
        dest,
        workloads=["generation"],
        identifiers=Identifiers.ORIGINAL,
        sensitivity=Sensitivity.NOT_APPLIED,
    )
    asked = setup(c, library=True, confirm=False, status=409)["error"]["details"]["summary"]
    text = " ".join(asked)
    assert "Names of customers are sent as they are" in text
    assert "only flagged as sensitive are sent" in text and "answers flagged as sensitive, and" not in text


def test_revocations_holds_and_narrower_authorizations_win(w: World, c: Any) -> None:
    item = external(c, ENCRYPTED)
    s = w.source()
    setup(c, answers=True, library=True)
    assert reasons(w, N, "question", s["q"]) == set()

    w.authorize_source("questionnaire", s["qn"], ["generation"])  # narrower at the questionnaire level
    assert reasons(w, N, "question", s["q"]) == {"source_workload"}
    w.authorize_source("questionnaire", s["qn"])
    assert reasons(w, N, "question", s["q"]) == set()

    w.revoke_source("import_batch", s["batch"])
    assert reasons(w, N, "question", s["q"]) == {"source_revoked"}
    w.authorize_source("import_batch", s["batch"])
    w.hold("question", s["q"])
    assert "held" in reasons(w, N, "question", s["q"])

    w.hold("knowledge_item", uuid.UUID(item["id"]))
    assert "held" in reasons(w, G, "knowledge_revision", item["approved_revision_id"])


def test_flagged_answers_stay_withheld_under_standing_permission(w: World, c: Any) -> None:
    batch = w.batch()
    q = w.question(w.questionnaire(batch))
    flagged = w.answer(q, "Yes, under our agreement with the other customer.", flags=["possible_gap"])
    setup(c, answers=False, library=True)
    assert reasons(w, N, "answer_version", flagged)


def test_standing_permission_is_ignored_when_records_are_approved_one_by_one(w: World, c: Any) -> None:
    _, question = live(c)
    dest = w.destination(provider="deterministic", model="deterministic-v1", cred=None)
    w.policy(
        Mode.EXPLICIT_RECORDS, dest, workloads=["generation"], standing={"questionnaire": ["generation"]}
    )
    assert reasons(w, G, "question", question)


# --- what stands in the way ------------------------------------------------------------------------------


def test_everything_missing_is_listed_at_once(w: World, c: Any, monkeypatch: Any) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with w.db() as db:
        d = admin.save_destination(
            db,
            w.actor,
            destination_id=None,
            name="Anthropic",
            provider="anthropic",
            model="claude-sonnet-5-5",
            region=None,
            retention_terms=None,
            credential_ref="env:ANTHROPIC_API_KEY",
            status="enabled",
        )
        db.commit()
        dest = str(d.id)
    qn, _ = live(c)
    r = c.get(f"/api/generation/status/{qn}").json()["readiness"]
    assert r["ready"] is False and r["destination_id"] == dest
    assert [p["code"] for p in r["problems"]] == [
        "credential_missing",
        "processing_disabled",
        "no_statements",
    ]
    assert all(p["message"] and p["fix"]["kind"] for p in r["problems"])
    assert "ANTHROPIC_API_KEY" in r["problems"][0]["message"]


def test_a_stopped_questionnaire_says_so_before_anything_is_tried(w: World, c: Any) -> None:
    external(c, ENCRYPTED)
    qn, _ = live(c)
    setup(c)
    stop = c.post(
        "/api/processing/access/stop", json={"kind": "questionnaire", "id": qn, "reason": "Contract terms"}
    )
    assert stop.status_code == 200, stop.text
    problems = c.get(f"/api/generation/status/{qn}").json()["readiness"]["problems"]
    assert [p["code"] for p in problems] == ["questionnaire_stopped"]
    assert problems[0]["fix"] == {"kind": "allow", "subject_kind": "questionnaire", "subject_id": qn}
    allow = {"kind": "questionnaire", "id": qn}
    assert c.post("/api/processing/access/allow", json=allow).status_code == 409  # confirms first
    assert c.post("/api/processing/access/allow", json={**allow, "confirm": True}).status_code == 200
    assert c.get(f"/api/generation/status/{qn}").json()["readiness"]["ready"] is True


def test_access_is_listed_by_name_and_restricted_text_is_hidden(w: World, c: Any) -> None:
    w.source()
    qn, _ = live(c, "Northwind review")
    item = external(c, ENCRYPTED)
    setup(c, answers=True, library=True)
    a = c.get("/api/processing/access").json()
    assert a["imports"][0]["title"] == "Synthetic batch"
    assert a["imports"][0]["reads"] == {"answers": True, "library": True}
    assert [(q["title"], q["state"]) for q in a["questionnaires"]] == [("Northwind review", "allowed")]
    assert a["statements"] == {"approved": 1, "usable": 1, "stopped": []}

    c.post(
        "/api/processing/access/stop", json={"kind": "knowledge_item", "id": item["id"], "reason": "Legal"}
    )
    a = c.get("/api/processing/access").json()
    assert a["statements"]["usable"] == 0
    stopped = a["statements"]["stopped"][0]
    assert (stopped["title"], stopped["reason"], stopped["state"]) == (ENCRYPTED, "Legal", "stopped")
    assert stopped["changed_by"]
    one = c.get(f"/api/processing/access/knowledge_item/{item['id']}").json()
    assert one["state"] == "stopped" and one["can_allow"] is True and one["ai_on"] is True
    assert qn  # named, never shown as an id in the interface


# --- limits ----------------------------------------------------------------------------------------------


def test_no_limit_needs_setting_and_a_higher_one_is_refused(w: World, c: Any) -> None:
    ceiling = w.app.state.settings.ai_spend_ceiling_usd
    usage = state(c)["usage"]
    assert usage["workspace_limit_usd"] is None and usage["monthly_limit_usd"] == ceiling
    r = c.patch("/api/settings", json={"settings": {"ai": {"monthly_limit_usd": ceiling + 10}}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "above_deployment_limit"
    assert f"${ceiling:,.2f}" in r.json()["error"]["message"]
    assert state(c)["usage"]["monthly_limit_usd"] == ceiling
    assert (
        c.patch("/api/settings", json={"settings": {"ai": {"monthly_limit_usd": ceiling / 2}}}).status_code
        == 200
    )
    assert state(c)["usage"]["monthly_limit_usd"] == ceiling / 2
    assert c.patch("/api/settings", json={"settings": {"ai": {"monthly_limit_usd": None}}}).status_code == 200
    assert state(c)["usage"]["monthly_limit_usd"] == ceiling
    assert c.get("/api/settings").json()["settings"]["ai"]["monthly_limit_usd"] is None
    # Not written as null, which the release before this one can't read after a rollback.
    with w.app.state.sessionmaker() as db:
        assert "monthly_limit_usd" not in db.get(Workspace, 1).settings["ai"]


# --- testing the connection ------------------------------------------------------------------------------


def test_the_connection_test_sends_nothing_from_the_workspace(w: World, c: Any, db: Session) -> None:
    setup(c)
    r = c.post("/api/processing/setup/test")
    assert r.status_code == 200 and r.json()["ok"] is True, r.text
    assert state(c)["connection"]["last_check"]["ok"] is True
    e = db.scalar(select(Event).where(Event.type == "processing.connection_tested"))
    assert e is not None and set(e.payload) == {"provider", "model", "config_digest", "code"}


def test_the_provider_check_reports_codes_only(monkeypatch: Any) -> None:
    import anthropic
    import httpx

    asked: list[str] = []
    request = httpx.Request("GET", "https://api.anthropic.com/v1/models/x")

    def client(error: Exception | None) -> Any:
        def retrieve(model: str) -> None:
            asked.append(model)
            if error:
                raise error

        return SimpleNamespace(models=SimpleNamespace(retrieve=retrieve))

    def check(error: Exception | None) -> str | None:
        try:
            AnthropicProvider(30, client_factory=lambda key, timeout: client(error)).check(
                "claude-sonnet-5-5", "env:SQP_AI_KEY_TEST"
            )
        except ProviderError as exc:
            return exc.code
        return None

    monkeypatch.delenv("SQP_AI_KEY_TEST", raising=False)
    assert check(None) == "credential_missing" and asked == []
    monkeypatch.setenv("SQP_AI_KEY_TEST", "sk-synthetic")
    assert check(None) is None and asked == ["claude-sonnet-5-5"]
    denied = anthropic.PermissionDeniedError(
        "secret detail", response=httpx.Response(403, request=request), body=None
    )
    missing = anthropic.NotFoundError("x", response=httpx.Response(404, request=request), body=None)
    assert check(denied) == "permission_denied"
    assert check(missing) == "model_not_found"


# --- what the last independent review found ---------------------------------------------------------------


def _old_nda(w: World, c: Any) -> str:
    nda = approve(c, mk(c, "Penetration tests are run every year.", applicability="general", **NDA))
    rev = nda["approved_revision_id"]
    with w.db() as db:
        admin.authorize_record(db, w.actor, "knowledge_revision", uuid.UUID(rev), confirm=True)
        db.commit()
    setup(c, include_nda=False)
    assert reasons(w, G, "knowledge_revision", rev) == {"excluded_by_policy"}
    return rev


def test_one_by_one_does_not_bring_back_a_class_left_out(w: World, c: Any) -> None:
    """Switching to the stricter 'One by one' asks nothing, so it must not let more be sent."""
    rev = _old_nda(w, c)
    advanced(c, standing={}, confirm_expansion=False)
    assert state(c)["include_nda"] is False
    assert reasons(w, G, "knowledge_revision", rev) != set()


def test_single_records_does_not_bring_back_a_class_left_out(w: World, c: Any) -> None:
    rev = _old_nda(w, c)
    advanced(c, mode="explicit_records")
    assert state(c)["include_nda"] is False
    assert reasons(w, G, "knowledge_revision", rev) != set()


def test_second_person_is_told_that_the_two_person_rule_ends(w: World, c: Any) -> None:
    setup(c)
    advanced(c, dual_approval=True)
    advanced(c, dual_approval=False)
    text = " ".join(state(c)["pending"]["summary"]).lower()
    assert "second person" in text or "two-person" in text or "approve" in text.replace("approved", "")


def test_second_person_sees_what_is_general(w: World, c: Any) -> None:
    """Answers general, library item by item: the summary must not say statements are allowed one by one."""
    setup(c)
    advanced(c, dual_approval=True)
    now = c.get("/api/processing/policy").json()["current"]
    dests = {k: [*v["workloads"], "normalization"] for k, v in now["destinations"].items()}
    advanced(c, destinations=dests)
    text = " ".join(state(c)["pending"]["summary"])
    assert "every approved statement" in text, text


def test_turning_one_purpose_off_works_at_once_with_two_people_one_by_one(w: World, c: Any) -> None:
    setup(c, library=True)
    advanced(c, standing={}, dual_approval=True)
    setup(c, answers=True, library=False, confirm=False)
    assert state(c)["purposes"] == {"answers": True, "library": False} and state(c)["pending"] is None


def test_confirming_counts_only_for_the_connection_shown(w: World, c: Any) -> None:
    first = w.destination(provider="deterministic", model="deterministic-v1", cred=None)
    second = w.destination(provider="anthropic", model="claude-haiku-5-5", cred="env:ANTHROPIC_API_KEY")
    answers, library = ["generation"], ["normalization"]
    body = {
        "mode": "authorized_sources",
        "destinations": {first: answers, second: library},
        "standing": {"knowledge": answers, "questionnaire": answers, "import_batch": [*answers, *library]},
        "knowledge_excluded": ["internal", "nda"],
        "confirm_expansion": True,
    }
    assert c.post("/api/processing/policy", json=body).status_code == 201
    asked = setup(c, library=True, include_nda=True, confirm=False, status=409)["error"]["details"]
    assert any("To build the answer library, claude-haiku-5-5 at Anthropic" in x for x in asked["summary"])
    # Somebody else changes the second connection meanwhile.
    r = c.put(
        f"/api/processing/destinations/{second}",
        json={
            "name": "second",
            "provider": "anthropic",
            "model": "claude-sonnet-5-6",
            "credential_ref": "env:ANTHROPIC_API_KEY",
            "status": "enabled",
        },
    )
    assert r.status_code == 200, r.text
    again = setup(c, library=True, include_nda=True, shown=asked["shown"], status=409)["error"]["details"]
    # A connection that changed is no longer the one that was allowed, so the main one takes over.
    assert again["changed"] and "claude-haiku-5-5" not in str(again["summary"])
    assert not state(c)["include_nda"]
    setup(c, library=True, include_nda=True, shown=again["shown"])
    assert state(c)["include_nda"]


def test_a_hold_can_be_taken_back_in_single_records_mode(w: World, c: Any) -> None:
    setup(c)
    advanced(c, mode="explicit_records")
    qn, _ = live(c)
    with w.db() as db:
        admin.set_hold(db, w.actor, "questionnaire", uuid.UUID(qn), True, "x")
        db.commit()
    assert c.get(f"/api/processing/access/questionnaire/{qn}").json()["state"] == "stopped"
    r = c.post("/api/processing/access/allow", json={"kind": "questionnaire", "id": qn, "confirm": True})
    assert r.status_code == 200, r.text


def test_nda_text_stays_here_after_choosing_one_by_one(w: World, c: Any) -> None:
    """End to end, with what the provider received."""

    said = "Customer data is encrypted at rest with keys held in our Alder Root vault."
    rec = RecordingProvider(respond=citing_first())
    env = Env(w, c, rec, ("Is customer data encrypted at rest?",))
    item = approve(c, mk(c, said, applicability="general", **NDA))
    env.authorize_knowledge()  # how the release before did it: every approved statement, one by one
    env.authorize_questionnaire()
    assert c.patch(f"/api/questionnaires/{env.qn}", json={"nda_in_place": "yes"}).status_code == 200
    setup(c, include_nda=False)
    env.run()
    assert said not in str([i.text for q in rec.requests for i in q.items])
    advanced(c, standing={}, confirm_expansion=False)  # Advanced, Permission: One by one
    assert state(c)["include_nda"] is False and item["id"]
    env.run()
    assert said not in str([i.text for q in rec.requests for i in q.items])


# --- and what it found in the answer to that

GENERAL = {"knowledge": ["generation"], "questionnaire": ["generation"], "import_batch": ["generation"]}


def _nda(c: Any) -> tuple[str, str]:
    nda = approve(c, mk(c, "Penetration tests are run every year.", applicability="general", **NDA))
    return nda["id"], nda["approved_revision_id"]


def _allow(c: Any, item: str) -> None:
    r = c.post("/api/processing/access/allow", json={"kind": "knowledge_item", "id": item, "confirm": True})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("seed", range(6))
def test_a_kind_left_out_needs_an_exception_made_since_whatever_the_sequence(
    w: World, c: Any, seed: int
) -> None:
    rnd = random.Random(seed)
    item, rev = _nda(c)
    setup(c)
    left_out, excepted, allowed = False, False, False
    did: list[str] = []
    for _ in range(22):
        op = rnd.choice(
            [
                "nda_off",
                "nda_off",
                "nda_on",
                "allow",
                "allow",
                "one",
                "general",
                "single",
                "off",
                "suspend",
                "record",
            ]
        )
        did.append(op)
        pol = c.get("/api/processing/policy").json()["current"]
        if op in ("nda_off", "nda_on"):
            setup(c, include_nda=op == "nda_on")
            if op == "nda_on":
                left_out = excepted = False
            elif not left_out:
                left_out, excepted = True, False
        elif op == "allow":
            covered = pol["mode"] == "authorized_sources" and "generation" in pol["standing"].get(
                "knowledge", []
            )
            _allow(c, item)
            allowed = (
                allowed or left_out or not covered
            )  # where the policy covers it, there is nothing to add
            excepted = excepted or left_out
        elif op == "record":
            with w.db() as db:
                admin.authorize_record(db, w.actor, "knowledge_revision", uuid.UUID(rev), confirm=True)
                db.commit()
            allowed = True
            excepted = excepted or left_out
        elif op == "one" and pol["mode"] != "disabled":
            advanced(c, mode="authorized_sources", standing={})
        elif op == "general" and pol["mode"] != "disabled":
            advanced(c, mode="authorized_sources", standing=GENERAL)
        elif op == "single" and pol["mode"] != "disabled":
            advanced(c, mode="explicit_records")
        elif op == "off":
            setup(c, answers=False, library=False, confirm=False)
        elif op == "suspend":
            with w.db() as db:
                admin.suspend(db, w.actor, None)
                db.commit()
        now = c.get("/api/processing/policy").json()["current"]
        got = reasons(w, G, "knowledge_revision", rev)
        assert ("nda" in now["knowledge_excluded"]) is left_out, did
        on = now["mode"] != "disabled"
        general = now["mode"] == "authorized_sources" and "generation" in now["standing"].get("knowledge", [])
        want = on and (excepted if left_out else (general or allowed))
        assert (got == set()) is want, (did, got, now["mode"], now["standing"])


@pytest.mark.parametrize("mode", ["general", "one", "single"])
def test_an_exception_works_in_each_mode(w: World, c: Any, mode: str) -> None:
    item, rev = _nda(c)
    setup(c, include_nda=False)
    if mode != "general":
        advanced(c, **({"standing": {}} if mode == "one" else {"mode": "explicit_records"}))
    assert reasons(w, G, "knowledge_revision", rev) == {"excluded_by_policy"}
    _allow(c, item)
    assert reasons(w, G, "knowledge_revision", rev) == set()
    got = c.get(f"/api/processing/access/knowledge_item/{item}").json()
    assert (got["state"], got["rule"]) == ("allowed", "allowed_itself"), got


def test_leaving_nda_out_while_one_by_one_grants_nothing_else(w: World, c: Any) -> None:
    """Only the NDA box is cleared. That restricts, so it should ask for nothing and work at once."""
    item, rev = _nda(c)
    setup(c)
    advanced(c, standing={}, dual_approval=True)
    _allow(c, item)
    assert reasons(w, G, "knowledge_revision", rev) == set()
    setup(c, include_nda=False, confirm=False)
    assert state(c)["pending"] is None and state(c)["one_by_one"]["answers"]
    assert reasons(w, G, "knowledge_revision", rev) == {"excluded_by_policy"}
    # Asking for what is added later is a choice of its own, which has to be confirmed.
    setup(c, include_nda=False, confirm=False, status=409)


@pytest.mark.parametrize("mode", ["general", "one", "single"])
@pytest.mark.parametrize("off", ["answers", "library"])
def test_turning_one_off_only_removes(w: World, c: Any, mode: str, off: str) -> None:
    setup(c, library=True)
    if mode != "general":
        advanced(c, **({"standing": {}} if mode == "one" else {"mode": "explicit_records"}))
    advanced(c, dual_approval=True)
    before = c.get("/api/processing/policy").json()["current"]
    setup(c, answers=off != "answers", library=off != "library", confirm=False)
    after = c.get("/api/processing/policy").json()["current"]
    assert state(c)["pending"] is None and after["mode"] == before["mode"]
    for kind, v in after["standing"].items():
        assert set(v) <= set(before["standing"].get(kind, [])), (kind, v)
    for d, g in after["destinations"].items():
        assert set(g["workloads"]) <= set(before["destinations"][d]["workloads"])
    gone = {"answers": "generation", "library": "normalization"}[off]
    assert gone not in str(after["destinations"]) and gone not in str(after["standing"])


def test_a_token_for_other_choices_does_not_pass(w: World, c: Any) -> None:
    setup(c, include_nda=False)
    asked = setup(c, include_nda=False, library=True, confirm=False, status=409)["error"]["details"]
    setup(c, include_nda=True, library=True, shown=asked["shown"], status=409)
    setup(c, include_nda=False, library=True, model="other-model", shown=asked["shown"], status=409)
