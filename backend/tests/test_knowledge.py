"""M4 acceptance: the governed knowledge corpus (docs/13-knowledge-lifecycle.md).

Each `test_ac_*` maps to one acceptance criterion of the M4 instruction (item 16). The eligibility truth
table and property tests check the pure decision function exhaustively; the API flows check that the
service applies it, that nothing bypasses it, and that every lifecycle event is recorded.
All data is synthetic.
"""

from __future__ import annotations

import itertools
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from sqp.core.authz import Principal, Role
from sqp.core.events import events_of_type
from sqp.knowledge import retrieval
from sqp.knowledge.eligibility import (
    ApprovalPolicy,
    FreshnessPolicy,
    ItemFacts,
    QuestionnaireFacts,
    Reason,
    RevisionFacts,
    evaluate,
)
from sqp.models import AnswerVersion, KnowledgeItem, KnowledgeRevision, Questionnaire
from tests.conftest import create_login_person, grant, login_ready, new_client
from tests.m3_helpers import add_file, confirm_waiting, csv_bytes, drain, new_batch, report, run_normalization
from tests.test_processing_boundary import World, ready

PW = "knowledge test password 7"
NOW = datetime(2026, 12, 1, tzinfo=UTC)


# ------------------------------------------------------------------------------------------- helpers


def mk(
    c: Any, statement: str = "Customer data is encrypted at rest with AES-256.", **kw: Any
) -> dict[str, Any]:
    r = c.post("/api/knowledge", json={"statement": statement, **kw})
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def detail(c: Any, item: dict[str, Any] | str) -> dict[str, Any]:
    iid = item if isinstance(item, str) else item["id"]
    r = c.get(f"/api/knowledge/{iid}")
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def decide(
    c: Any, item: dict[str, Any], kind: str, decision: str = "approved", rev: str | None = None
) -> Any:
    rid = rev or detail(c, item)["latest_revision_id"]
    return c.post(
        f"/api/knowledge/{item['id']}/decisions",
        json={"revision_id": rid, "kind": kind, "decision": decision},
    )


def approve(c: Any, item: dict[str, Any]) -> dict[str, Any]:
    for kind in ("accuracy", "disclosure"):
        r = decide(c, item, kind)
        assert r.status_code == 200, r.text
    d = detail(c, item)
    assert d["status"] == "approved", d
    return d


def external(
    c: Any, statement: str = "Customer data is encrypted at rest with AES-256.", **kw: Any
) -> dict[str, Any]:
    """A general, externally disclosable, approved item."""
    item = mk(c, statement, applicability="general", disclosure="external", **kw)
    return approve(c, item)


def revise(c: Any, item: dict[str, Any], **changes: Any) -> Any:
    d = detail(c, item)
    latest = next(r for r in d["revisions"] if r["is_latest"])
    body = {
        k: latest[k]
        for k in (
            "statement",
            "assertion_kind",
            "applicability",
            "customer_refs",
            "disclosure",
            "nda_authorization",
            "nda_customer_refs",
            "disclosure_restrictions",
            "limitations",
        )
    }
    body["scope_ids"] = [s["id"] for s in latest["scopes"]]
    body.update(changes)
    return c.post(f"/api/knowledge/{item['id']}/revisions", json={"base_revision_id": latest["id"], **body})


def live_qn(
    c: Any, customer: str | None = "Fictional Bank", nda: str | None = None
) -> tuple[str, dict[str, Any]]:
    r = c.post("/api/questionnaires", json={"title": "Synthetic assurance review", "customer_name": customer})
    assert r.status_code == 201, r.text
    qn = r.json()["id"]
    if nda:
        assert c.patch(f"/api/questionnaires/{qn}", json={"nda_in_place": nda}).status_code == 200
    r = c.post(f"/api/questionnaires/{qn}/questions", json={"text": "Is customer data encrypted at rest?"})
    assert r.status_code == 201, r.text
    q = c.get(f"/api/questionnaires/{qn}/questions").json()[0]
    return qn, q


def retrieve(c: Any, qn: str, q: str = "") -> dict[str, Any]:
    r = c.get(f"/api/knowledge/for-questionnaire/{qn}", params={"q": q})
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def eligible_ids(c: Any, qn: str) -> set[str]:
    return {e["item_id"] for e in retrieve(c, qn)["eligible"]}


def reasons_for(c: Any, qn: str, item: dict[str, Any]) -> list[str]:
    res = retrieve(c, qn)
    for x in res["ineligible"]:
        if x["item_id"] == item["id"]:
            return list(x["reasons"])
    assert item["id"] in {e["item_id"] for e in res["eligible"]}, "item is neither eligible nor listed"
    return []


def person(c: Any, email: str, roles: list[str], **grants: bool) -> Any:
    pid = create_login_person(c, email, roles, password=PW)
    if grants:
        grant(c, pid, curation=grants.get("curation", False), restricted=grants.get("restricted", False))
    return pid


def client_for(app: Any, admin: Any, email: str, roles: list[str], **grants: bool) -> Any:
    person(admin, email, roles, **grants)
    c = new_client(app)
    login_ready(c, email, PW)
    return c


def set_settings(c: Any, **settings_: Any) -> None:
    r = c.patch("/api/settings", json={"settings": settings_})
    assert r.status_code == 200, r.text


def age(db: Session, item: dict[str, Any], days: int) -> None:
    """Move an item's last verification into the past (tests only; production has no such path)."""
    db.execute(
        update(KnowledgeItem)
        .where(KnowledgeItem.id == uuid.UUID(item["id"]))
        .values(last_verified_at=func.now() - timedelta(days=days))
    )
    db.commit()


def knowledge_events(db: Session, type_: str) -> list[Any]:
    return list(events_of_type(db, type_))


@pytest.fixture
def w(app: Any, admin_client: Any) -> World:
    from sqp.models import Person

    with app.state.sessionmaker() as db:
        actor = db.scalar(select(Person.id).where(Person.email == "admin@example.test"))
    return World(app=app, actor=actor)


# ------------------------------------------------------------------------------- pure truth table

FRESH = FreshnessPolicy()
SAME = ApprovalPolicy()


def _rev(**kw: Any) -> RevisionFacts:
    base: dict[str, Any] = {
        "id": "r1",
        "disclosure": "external",
        "applicability": "general",
        "accuracy_approvers": frozenset({"a"}),
        "disclosure_approvers": frozenset({"a"}),
    }
    base.update(kw)
    return RevisionFacts(**base)


def _item(**kw: Any) -> ItemFacts:
    base: dict[str, Any] = {
        "status": "approved",
        "approved_revision_id": "r1",
        "maintenance": "on_demand",
        "last_verified_at": NOW - timedelta(days=10),
        "review_interval_days": None,
    }
    base.update(kw)
    return ItemFacts(**base)


def _qn(**kw: Any) -> QuestionnaireFacts:
    base: dict[str, Any] = {"customer_key": "fictional bank", "nda_in_place": "unknown"}
    base.update(kw)
    return QuestionnaireFacts(**base)


def test_the_baseline_is_eligible_and_every_condition_alone_blocks_it() -> None:
    assert evaluate(_rev(), _item(), _qn(), NOW, FRESH, SAME).eligible
    blockers: list[tuple[Any, Reason]] = [
        ((_rev(), _item(status="draft"), _qn()), Reason.NOT_APPROVED),
        ((_rev(), _item(status="suspended"), _qn()), Reason.NOT_APPROVED),
        ((_rev(), _item(status="archived"), _qn()), Reason.NOT_APPROVED),
        ((_rev(), _item(status="rejected"), _qn()), Reason.NOT_APPROVED),
        ((_rev(), _item(approved_revision_id="r0"), _qn()), Reason.NOT_CURRENT_REVISION),
        ((_rev(accuracy_approvers=frozenset()), _item(), _qn()), Reason.ACCURACY_UNAPPROVED),
        ((_rev(disclosure_approvers=frozenset()), _item(), _qn()), Reason.DISCLOSURE_UNAPPROVED),
        ((_rev(disclosure="unknown"), _item(), _qn()), Reason.DISCLOSURE_UNKNOWN),
        ((_rev(disclosure="internal"), _item(), _qn()), Reason.NOT_EXTERNAL),
        ((_rev(disclosure="restricted"), _item(), _qn()), Reason.NOT_EXTERNAL),
        ((_rev(disclosure="something-new"), _item(), _qn()), Reason.DISCLOSURE_UNKNOWN),
        ((_rev(has_restrictions=True), _item(), _qn()), Reason.RESTRICTION_GRANT_REQUIRED),
        ((_rev(applicability="unknown"), _item(), _qn()), Reason.APPLICABILITY_UNKNOWN),
        ((_rev(applicability="weird"), _item(), _qn()), Reason.APPLICABILITY_UNKNOWN),
        (
            (_rev(applicability="scoped", scope_ids=frozenset({"s1"})), _item(), _qn()),
            Reason.QUESTIONNAIRE_SCOPE_UNKNOWN,
        ),
        (
            (
                _rev(applicability="scoped", scope_ids=frozenset({"s1"})),
                _item(),
                _qn(scope_ids=frozenset({"s2"})),
            ),
            Reason.SCOPE_MISMATCH,
        ),
        (
            (_rev(applicability="customer_specific", customer_refs=frozenset({"globex"})), _item(), _qn()),
            Reason.CUSTOMER_MISMATCH,
        ),
        (
            (
                _rev(applicability="customer_specific", customer_refs=frozenset({"fictional bank"})),
                _item(),
                _qn(customer_key=None),
            ),
            Reason.CUSTOMER_UNKNOWN,
        ),
        ((_rev(), _item(open_flags=1), _qn()), Reason.NEEDS_REVERIFICATION),
        ((_rev(), _item(blocking_contradiction=True), _qn()), Reason.CONTRADICTION_UNRESOLVED),
        ((_rev(), _item(last_verified_at=None), _qn()), Reason.STALE),
        ((_rev(), _item(last_verified_at=NOW - timedelta(days=366)), _qn()), Reason.STALE),
        (
            (_rev(), _item(maintenance="maintained", last_verified_at=NOW - timedelta(days=181)), _qn()),
            Reason.STALE,
        ),
        (
            (_rev(), _item(review_interval_days=30, last_verified_at=NOW - timedelta(days=31)), _qn()),
            Reason.STALE,
        ),
    ]
    for (rev, item, qn), reason in blockers:
        res = evaluate(rev, item, qn, NOW, FRESH, SAME)
        assert not res.eligible and reason in res.reasons, (reason, res.reasons)


def test_nda_truth_table() -> None:
    """D8: an NDA alone authorizes nothing. Every combination of NDA status, authorization rule,
    listing and grant, against the expected outcome."""
    for nda, rule, listed, granted in itertools.product(
        ("yes", "no", "unknown"),
        ("unknown", "any_customer_with_nda", "listed_customers", "case_by_case"),
        (True, False),
        (True, False),
    ):
        rev = _rev(
            disclosure="nda",
            nda_authorization=rule,
            nda_customer_refs=frozenset({"fictional bank"} if listed else {"globex"}),
        )
        qn = _qn(nda_in_place=nda, granted_revision_ids=frozenset({"r1"} if granted else set()))
        ok = evaluate(rev, _item(), qn, NOW, FRESH, SAME).eligible
        expected = nda == "yes" and (
            rule == "any_customer_with_nda"
            or (rule == "listed_customers" and (listed or granted))
            or (rule == "case_by_case" and granted)
        )
        assert ok == expected, (nda, rule, listed, granted)


def test_separation_truth_table() -> None:
    sep_all = ApprovalPolicy(separate_approvers=True)
    sep_nda = ApprovalPolicy(separate_for_disclosure=frozenset({"nda"}))
    one = _rev(accuracy_approvers=frozenset({"a"}), disclosure_approvers=frozenset({"a"}))
    two = _rev(accuracy_approvers=frozenset({"a"}), disclosure_approvers=frozenset({"b"}))
    q = _qn(nda_in_place="yes")
    assert evaluate(one, _item(), q, NOW, FRESH, SAME).eligible  # default: one person may do both
    assert Reason.SEPARATION_REQUIRED in evaluate(one, _item(), q, NOW, FRESH, sep_all).reasons
    assert evaluate(two, _item(), q, NOW, FRESH, sep_all).eligible
    nda_one = _rev(disclosure="nda", nda_authorization="any_customer_with_nda")
    assert Reason.SEPARATION_REQUIRED in evaluate(nda_one, _item(), q, NOW, FRESH, sep_nda).reasons
    assert evaluate(one, _item(), q, NOW, FRESH, sep_nda).eligible  # external is not in the list


_TEXT = st.sampled_from(["unknown", "external", "nda", "internal", "restricted", "other"])


@settings(max_examples=400, deadline=None)
@given(
    disclosure=_TEXT,
    applicability=st.sampled_from(["unknown", "general", "scoped", "customer_specific", "other"]),
    status=st.sampled_from(["draft", "approved", "suspended", "archived", "rejected"]),
    acc=st.booleans(),
    dis=st.booleans(),
    flags=st.integers(0, 2),
    contra=st.booleans(),
    days=st.one_of(st.none(), st.integers(0, 800)),
    nda=st.sampled_from(["yes", "no", "unknown"]),
    customer=st.sampled_from([None, "fictional bank", "globex"]),
)
def test_property_unknown_grants_nothing_and_eligibility_implies_every_condition(
    disclosure: str,
    applicability: str,
    status: str,
    acc: bool,
    dis: bool,
    flags: int,
    contra: bool,
    days: int | None,
    nda: str,
    customer: str | None,
) -> None:
    rev = _rev(
        disclosure=disclosure,
        applicability=applicability,
        nda_authorization="any_customer_with_nda",
        scope_ids=frozenset({"s1"}),
        customer_refs=frozenset({"fictional bank"}),
        accuracy_approvers=frozenset({"a"}) if acc else frozenset(),
        disclosure_approvers=frozenset({"a"}) if dis else frozenset(),
    )
    item = _item(
        status=status,
        open_flags=flags,
        blocking_contradiction=contra,
        last_verified_at=None if days is None else NOW - timedelta(days=days),
    )
    qn = _qn(customer_key=customer, nda_in_place=nda, scope_ids=frozenset({"s1"}))
    res = evaluate(rev, item, qn, NOW, FRESH, SAME)
    if res.eligible:
        assert status == "approved" and acc and dis and not flags and not contra
        assert disclosure in ("external", "nda") and applicability in (
            "general",
            "scoped",
            "customer_specific",
        )
        assert days is not None and days <= 365
        if disclosure == "nda":
            assert nda == "yes"
        if applicability == "customer_specific":
            assert customer == "fictional bank"
    if "unknown" in (disclosure, applicability) or days is None:
        assert not res.eligible  # unknown metadata grants nothing (AC 11)
    # Every reason is reported, not just the first, and reasons never repeat.
    assert len(set(res.reasons)) == len(res.reasons)


# --------------------------------------------------------------------------- AC 1: candidates → drafts


def _ingest_history(c: Any) -> None:
    batch = new_batch(c)
    files = {
        "acme.csv": [
            ("Do you enforce MFA?", "Yes", "MFA is enforced for all employees."),
            ("Encryption at rest?", "Yes", "Customer data is encrypted at rest using AES-256."),
        ],
        "globex.csv": [
            ("MFA?", "Yes", "MFA is enforced for all employees."),
            ("Data at rest?", "Yes", "Customer data is encrypted at rest using AES-256."),
        ],
        "initech.csv": [
            ("MFA enforced?", "Yes", "MFA is enforced for all employees."),
            ("Encrypted at rest?", "Yes", "Customer data is encrypted at rest using AES-256."),
            ("Breach notice", "", "We will notify Initech of any breach within 24 hours."),
        ],
    }
    for name, rows in files.items():
        add_file(c, batch, csv_bytes(rows), name)
    drain(c)
    confirm_waiting(c, report(c, batch))
    drain(c)


def _accepted_candidate(c: Any) -> dict[str, Any]:
    run_normalization(c)
    items = c.get("/api/history/candidates").json()["items"]
    cand = next(i for i in items if "MFA" in i["statement"])
    r = c.post(f"/api/history/candidates/{cand['id']}/decision", json={"action": "accept", "revision": 0})
    assert r.status_code == 200, r.text
    return cand


def test_ac01_historical_candidates_never_become_approved_knowledge_automatically(
    curator_admin: Any, db: Session
) -> None:
    c = curator_admin
    _ingest_history(c)
    cand = _accepted_candidate(c)
    # Accepting a candidate creates nothing.
    assert db.scalar(select(func.count()).select_from(KnowledgeItem)) == 0
    # An unaccepted candidate cannot be drafted at all.
    other = next(i for i in c.get("/api/history/candidates").json()["items"] if i["id"] != cand["id"])
    r = c.post("/api/knowledge/from-candidate", json={"proposal_id": other["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "candidate_not_accepted"
    # Drafting an accepted candidate yields a draft with unknown applicability and disclosure.
    r = c.post("/api/knowledge/from-candidate", json={"proposal_id": cand["id"]})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["status"] == "draft" and d["approved_revision_id"] is None
    rev = d["revisions"][0]
    assert rev["applicability"] == "unknown" and rev["disclosure"] == "unknown"
    assert {s["type"] for s in d["sources"]} == {"proposal", "historical_answer"}
    assert sum(1 for s in d["sources"] if s["type"] == "historical_answer") == 3
    assert all(s.get("verified") is False for s in d["sources"] if s["type"] == "historical_answer")
    # Twice is refused; nothing is retrievable until both approvals exist.
    r = c.post("/api/knowledge/from-candidate", json={"proposal_id": cand["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "candidate_already_drafted"
    qn, _ = live_qn(c)
    assert retrieve(c, qn)["eligible"] == []
    # Disclosure cannot be approved while applicability or disclosure is unknown.
    assert decide(c, d, "disclosure").json()["error"]["code"] == "disclosure_unknown"
    events = knowledge_events(db, "knowledge.item_created")
    assert events[-1].payload["from"] == "proposal"
    assert "statement" not in str(events[-1].payload) or "MFA" not in str(events[-1].payload)


def test_what_answered_this_question_before_comes_first(curator_admin: Any, db: Session) -> None:
    from sqlalchemy import update

    from sqp.models import AnswerRestriction

    c = curator_admin
    _ingest_history(c)
    cand = _accepted_candidate(c)
    d = c.post("/api/knowledge/from-candidate", json={"proposal_id": cand["id"]}).json()
    assert revise(c, d, applicability="general", disclosure="external").status_code == 200
    d = approve(c, d)
    close = external(c, "We enforce MFA: do you need it for customers? We do enforce it.")
    qn, _ = live_qn(c)
    # Capitals, spacing and final punctuation aside, this is the question those customers asked.
    found = retrieve(c, qn, "do you  enforce MFA?")["eligible"]
    assert [(s["item_id"], s["asked_before"]) for s in found] == [(d["id"], True), (close["id"], False)]
    found = retrieve(c, qn, "Do you enforce it for customers?")["eligible"]
    assert found[0]["item_id"] == close["id"] and not any(s["asked_before"] for s in found)
    # A restricted answer has no say in it, for anyone: the order would tell that it exists.
    db.execute(update(AnswerRestriction).values(manual="restricted", restricted=True))
    db.commit()
    found = retrieve(c, qn, "Do you enforce MFA?")["eligible"]
    assert not any(s["asked_before"] for s in found)


def test_suggestions_accepted_earlier_are_counted_and_added_as_drafts_once(
    curator_admin: Any, app: Any, db: Session
) -> None:
    c = curator_admin
    _ingest_history(c)
    cand = _accepted_candidate(c)
    assert c.get("/api/knowledge/summary").json()["accepted_unadded"] == 1
    # Without the curation grant there is nothing to see, and nothing to add.
    plain = client_for(app, c, "p9@example.test", ["compliance"])
    assert plain.get("/api/knowledge/summary").json()["accepted_unadded"] == 0
    assert plain.post("/api/knowledge/from-accepted").json() == {"created": 0}
    r = c.post("/api/knowledge/from-accepted")
    assert r.status_code == 201 and r.json() == {"created": 1}
    (item,) = c.get("/api/knowledge").json()["items"]
    assert (item["status"], item["statement"]) == ("draft", cand["statement"])
    assert item["approvals"] == {"accuracy": False, "disclosure": False}
    assert c.get("/api/knowledge/summary").json()["accepted_unadded"] == 0
    assert c.post("/api/knowledge/from-accepted").json() == {"created": 0}


def test_an_accepted_suggestion_with_a_restricted_source_is_not_revealed(
    curator_admin: Any, app: Any, db: Session
) -> None:
    from sqlalchemy import update

    from sqp.models import AnswerRestriction

    c = curator_admin
    _ingest_history(c)
    _accepted_candidate(c)
    mfa = db.scalars(select(AnswerVersion.id).where(AnswerVersion.text.ilike("MFA is enforced%"))).first()
    db.execute(
        update(AnswerRestriction)
        .where(AnswerRestriction.answer_version_id == mfa)
        .values(manual="restricted", restricted=True)
    )
    db.commit()
    curator = client_for(app, c, "c9@example.test", ["compliance"], curation=True)
    assert curator.get("/api/knowledge/summary").json()["accepted_unadded"] == 0
    assert curator.post("/api/knowledge/from-accepted").json() == {"created": 0}


def test_an_accepted_suggestion_reworded_with_something_restricted_is_not_revealed(
    curator_admin: Any, app: Any, db: Session
) -> None:
    from sqp.models import Proposal

    c = curator_admin
    _ingest_history(c)
    cand = _accepted_candidate(c)
    # Its sources are open to every curator; what the reviewer wrote instead is not.
    p = db.get(Proposal, uuid.UUID(cand["id"]))
    assert p is not None
    p.status, p.edited_statement, p.flags = (
        "edited_accepted",
        "Gateway gw-7.internal is unpatched.",
        ["sensitive"],
    )
    db.commit()
    curator = client_for(app, c, "c9@example.test", ["compliance"], curation=True)
    assert curator.get("/api/knowledge/summary").json()["accepted_unadded"] == 0
    assert curator.post("/api/knowledge/from-accepted").json() == {"created": 0}
    r = curator.post("/api/knowledge/from-candidate", json={"proposal_id": cand["id"]})
    assert r.status_code == 403 and r.json()["error"]["code"] == "restricted_sources"
    grant(c, curation=True, restricted=True)
    assert c.post("/api/knowledge/from-accepted").json() == {"created": 1}
    (item,) = c.get("/api/knowledge").json()["items"]
    assert item["disclosure"] == "restricted"
    viewer = client_for(app, c, "v9@example.test", ["viewer"])
    assert "unpatched" not in viewer.get("/api/knowledge").text


# --------------------------------------------------------------------- AC 2: case answers stay out


def _answer(c: Any, q: dict[str, Any], text_: str) -> dict[str, Any]:
    base = q["current"]["id"] if q.get("current") else None
    r = c.put(
        f"/api/questions/{q['id']}/answer", json={"base_version_id": base, "choice": None, "text": text_}
    )
    assert r.status_code == 200, r.text
    return r.json()["question"]  # type: ignore[no-any-return]


def test_ac02_case_answers_do_not_enter_the_corpus_automatically(admin_client: Any, db: Session) -> None:
    c = admin_client
    qn, q = live_qn(c)
    q = _answer(c, q, "Fictional Bank data is encrypted with a dedicated key.")
    r = c.post(f"/api/questions/{q['id']}/approve", json={"version_id": q["current"]["id"]})
    assert r.status_code == 200, r.text
    assert db.scalar(select(func.count()).select_from(KnowledgeItem)) == 0  # archive-only is the default
    approved = knowledge_events(db, "answer.approved")[-1]
    assert approved.payload["citations"] == 0
    decided = knowledge_events(db, "answer.persistence_decided")[-1].payload
    assert decided["decision"] == "archive_only" and decided["default"] is True


# -------------------------------------------------------------- AC 3: material revisions invalidate


def test_ac03_material_revisions_invalidate_approvals(admin_client: Any, db: Session) -> None:
    c = admin_client
    item = external(c)
    approved_rev = detail(c, item)["approved_revision_id"]
    r = revise(c, item, statement="Customer data is encrypted at rest with AES-128.")
    assert r.status_code == 200, r.text
    d = r.json()
    latest = next(x for x in d["revisions"] if x["is_latest"])
    assert latest["approvals"]["accuracy"] == [] and latest["approvals"]["disclosure"] == []
    # The previously approved revision remains the one in force until the new one is approved.
    assert d["approved_revision_id"] == approved_rev and d["status"] == "approved"
    qn, _ = live_qn(c)
    res = retrieve(c, qn)
    assert [e["revision_id"] for e in res["eligible"]] == [approved_rev]
    # Approving the old revision now is refused: approvals bind to the latest revision only.
    r = decide(c, item, "accuracy", rev=approved_rev)
    assert r.status_code == 409 and r.json()["error"]["code"] == "revision_superseded"
    # A disclosure-only change keeps the accuracy approval (named as carried) but not disclosure.
    approve(c, item)
    r = revise(c, item, disclosure="nda", nda_authorization="any_customer_with_nda")
    latest = next(x for x in r.json()["revisions"] if x["is_latest"])
    assert latest["approvals"]["accuracy"] and not latest["approvals"]["disclosure"]
    assert any(dec["carried"] for dec in r.json()["decisions"])
    # Editing a stored revision is impossible at the database level.
    with pytest.raises(DBAPIError):
        db.execute(text("update knowledge_revisions set statement = 'x'"))
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(text("delete from knowledge_approvals"))
    db.rollback()


def test_concurrent_revisions_are_detected(admin_client: Any) -> None:
    c = admin_client
    item = mk(c)
    base = detail(c, item)["latest_revision_id"]
    body = {"base_revision_id": base, "statement": "Revision one."}
    assert c.post(f"/api/knowledge/{item['id']}/revisions", json=body).status_code == 200
    r = c.post(f"/api/knowledge/{item['id']}/revisions", json={**body, "statement": "Revision two."})
    assert r.status_code == 409 and r.json()["error"]["code"] == "revision_superseded"
    # An approval aimed at a superseded revision is refused rather than applied to the new text.
    r = decide(c, item, "accuracy", rev=base)
    assert r.status_code == 409 and r.json()["error"]["code"] == "revision_superseded"


# --------------------------------------------------------------------- AC 4: suspended not eligible


def test_ac04_suspended_items_are_not_eligible(admin_client: Any, db: Session) -> None:
    c = admin_client
    item = external(c)
    qn, _ = live_qn(c)
    assert item["id"] in eligible_ids(c, qn)
    r = c.post(f"/api/knowledge/{item['id']}/suspend", json={"reason": "Key rotation under review."})
    assert r.status_code == 200 and r.json()["status"] == "suspended"
    assert item["id"] not in eligible_ids(c, qn)
    r = c.post(f"/api/knowledge/{item['id']}/reinstate", json={"reason": "Confirmed."})
    assert r.json()["status"] == "approved"
    assert item["id"] in eligible_ids(c, qn)
    # Archived and draft items are never candidates either.
    c.post(f"/api/knowledge/{item['id']}/archive", json={"reason": "Retired."})
    assert item["id"] not in eligible_ids(c, qn)
    statuses = [
        (e.payload["from"], e.payload["to"]) for e in knowledge_events(db, "knowledge.status_changed")
    ]
    assert ("approved", "suspended") in statuses and ("suspended", "approved") in statuses


# ----------------------------------------------------------------- AC 5: expiry follows the policy


def test_ac05_expired_items_follow_the_freshness_policy(admin_client: Any, db: Session) -> None:
    c = admin_client
    on_demand = external(c, "Backups are encrypted.")
    maintained = external(c, "Backups are tested quarterly.", maintenance="maintained")
    custom = external(c, "Access reviews are quarterly.", review_interval_days=30)
    qn, _ = live_qn(c)
    assert {on_demand["id"], maintained["id"], custom["id"]} <= eligible_ids(c, qn)
    age(db, on_demand, 200)  # within 365
    age(db, maintained, 200)  # beyond 180
    age(db, custom, 31)  # beyond its own 30
    assert eligible_ids(c, qn) == {on_demand["id"]}
    assert "stale" in reasons_for(c, qn, maintained) and "stale" in reasons_for(c, qn, custom)
    assert detail(c, maintained)["freshness"]["state"] == "stale"
    assert detail(c, on_demand)["freshness"]["state"] == "current"
    # The workspace policy is configurable; tightening it applies at once (staleness is derived).
    set_settings(c, on_demand_freshness_days=100)
    assert on_demand["id"] not in eligible_ids(c, qn)
    # Reconfirmation restores eligibility and records a verification event.
    r = c.post(f"/api/knowledge/{on_demand['id']}/verify", json={"reason": "Checked with IT."})
    assert r.status_code == 200 and r.json()["freshness"]["state"] in ("current", "due_soon")
    assert on_demand["id"] in eligible_ids(c, qn)
    assert knowledge_events(db, "knowledge.verified")[-1].payload["basis"] == "reconfirmation"
    # Stale items stay visible in the corpus with their state; they are not hidden or deleted.
    listed = c.get("/api/knowledge", params={"freshness": "stale"}).json()
    assert {i["id"] for i in listed["items"]} == {maintained["id"], custom["id"]}


# ------------------------------------------------------------ questionnaire scope decides scoped knowledge


def test_scoped_knowledge_becomes_usable_once_the_questionnaire_scope_is_set(admin_client: Any) -> None:
    c = admin_client
    atlas = c.post("/api/scopes", json={"kind": "product", "name": "Atlas"}).json()["id"]
    beacon = c.post("/api/scopes", json={"kind": "product", "name": "Beacon"}).json()["id"]
    item = mk(
        c,
        "Atlas offers customer-managed encryption keys.",
        applicability="scoped",
        scope_ids=[atlas],
        disclosure="external",
    )
    approve(c, item)
    qn, _ = live_qn(c)
    assert reasons_for(c, qn, item) == ["questionnaire_scope_unknown"]
    r = c.patch(f"/api/questionnaires/{qn}", json={"scope_ids": [atlas, atlas]})
    assert r.status_code == 200 and r.json()["scope_ids"] == [atlas]
    assert item["id"] in eligible_ids(c, qn)
    # A questionnaire about two products cannot use a statement that covers only one of them.
    assert c.patch(f"/api/questionnaires/{qn}", json={"scope_ids": [atlas, beacon]}).status_code == 200
    assert reasons_for(c, qn, item) == ["scope_mismatch"]
    assert c.patch(f"/api/questionnaires/{qn}", json={"scope_ids": []}).json()["scope_ids"] == []
    r = c.patch(f"/api/questionnaires/{qn}", json={"scope_ids": [str(uuid.uuid4())]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "scope_not_found"


# ------------------------------------------------------------ AC 6: customer-specific stays scoped


def test_ac06_customer_specific_restrictions_remain_scoped(admin_client: Any) -> None:
    c = admin_client
    item = mk(
        c,
        "Fictional Bank's data is held in a dedicated EU tenant.",
        applicability="customer_specific",
        customer_refs=["  FICTIONAL   bank "],
        disclosure="external",
    )
    approve(c, item)
    own, _ = live_qn(c, customer="Fictional Bank")
    other, _ = live_qn(c, customer="Globex")
    nobody, _ = live_qn(c, customer=None)
    assert item["id"] in eligible_ids(c, own)
    assert reasons_for(c, other, item) == ["customer_mismatch"]
    assert reasons_for(c, nobody, item) == ["customer_unknown"]
    # A customer commitment kept from an answer never becomes general by default.
    qn, q = live_qn(c, customer="Fictional Bank")
    q = _answer(c, q, "We will notify Fictional Bank of any breach within 12 hours.")
    r = c.post(
        f"/api/questions/{q['id']}/approve",
        json={"version_id": q["current"]["id"], "persistence": "reuse_on_demand"},
    )
    assert r.status_code == 200, r.text
    drafts = c.get("/api/knowledge", params={"status": "draft"}).json()["items"]
    kept = next(d for d in drafts if "12 hours" in d["statement"])
    kd = detail(c, kept["id"])
    assert kd["revisions"][0]["applicability"] == "unknown"
    assert kd["suggested_customer"] == "fictional bank"
    r = decide(c, kept, "disclosure")
    assert r.status_code == 422  # disclosure unknown, applicability unknown


# -------------------------------------------------------------------------- AC 7: NDA constrained


def test_ac07_nda_disclosure_is_constrained(admin_client: Any) -> None:
    c = admin_client
    listed = mk(
        c,
        "Our SOC 2 Type II report is available.",
        applicability="general",
        disclosure="nda",
        nda_authorization="listed_customers",
        nda_customer_refs=["Fictional Bank"],
    )
    approve(c, listed)
    case = mk(
        c,
        "Penetration test summary is available.",
        applicability="general",
        disclosure="nda",
        nda_authorization="case_by_case",
    )
    approve(c, case)
    unknown_rule = mk(c, "Architecture diagrams are available.", applicability="general", disclosure="nda")
    assert decide(c, unknown_rule, "disclosure").json()["error"]["code"] == "nda_authorization_unknown"

    no_nda, _ = live_qn(c, customer="Fictional Bank", nda="no")
    bank, _ = live_qn(c, customer="Fictional Bank", nda="yes")
    globex, _ = live_qn(c, customer="Globex", nda="yes")
    assert "nda_required" in reasons_for(c, no_nda, listed)
    assert listed["id"] in eligible_ids(c, bank)  # NDA in place and customer listed
    assert reasons_for(c, globex, listed) == ["nda_customer_not_authorized"]  # NDA alone is not enough
    assert reasons_for(c, bank, case) == ["nda_grant_required"]

    def allowable(qn: str) -> set[str]:
        found = c.get(f"/api/knowledge/for-questionnaire/{qn}", params={"q": ""}).json()["ineligible"]
        return {i["item_id"] for i in found if i["allowable"]}

    # Permission for one questionnaire is offered only where nothing else is missing.
    assert allowable(bank) == {case["id"]} and allowable(globex) == {case["id"], listed["id"]}
    assert allowable(no_nda) == set()
    rid = detail(c, case)["approved_revision_id"]
    r = c.post(
        "/api/knowledge/grants", json={"revision_id": rid, "questionnaire_id": bank, "reason": "Legal OK"}
    )
    assert r.status_code == 201
    assert case["id"] in eligible_ids(c, bank)
    assert case["id"] not in eligible_ids(c, globex)  # a grant is for one questionnaire only
    c.post(f"/api/knowledge/grants/{r.json()['id']}/revoke", json={})
    assert case["id"] not in eligible_ids(c, bank)


# --------------------------------------------------------- AC 8: restricted provenance stays hidden


def test_ac08_unauthorized_users_cannot_see_restricted_provenance(
    curator_admin: Any, app: Any, db: Session
) -> None:
    c = curator_admin
    _ingest_history(c)
    answers = {
        av.text: av.id
        for av in db.scalars(select(AnswerVersion).where(AnswerVersion.origin == "historical")).all()
    }
    breach = next(i for t, i in answers.items() if "notify Initech" in t)
    mfa = next(i for t, i in answers.items() if t.startswith("MFA is enforced"))
    r = c.post(
        "/api/knowledge/from-history",
        json={
            "answer_version_ids": [str(breach), str(mfa)],
            "revision": {
                "statement": "Breach notifications are sent within 72 hours.",
                "disclosure": "internal",
            },
        },
    )
    assert r.status_code == 201, r.text
    item = r.json()
    viewer = client_for(app, c, "viewer@example.test", ["viewer"])
    curator = client_for(app, c, "curator@example.test", ["compliance"], curation=True)
    for who in (viewer, curator):
        d = detail(who, item)
        hist = [s for s in d["sources"] if s["type"] == "historical_answer"]
        assert len(hist) == 2
        texts = " ".join(str(s.get("text")) for s in hist)
        assert "notify Initech" not in texts
    # Without curation nothing historical is visible; with curation only unrestricted sources are.
    seen = [s for s in detail(curator, item)["sources"] if s["type"] == "historical_answer" and s["visible"]]
    assert [s["text"] for s in seen] == ["MFA is enforced for all employees."]
    assert not any(s["visible"] for s in detail(viewer, item)["sources"] if s["type"] == "historical_answer")
    # The restricted holder sees both.
    full = detail(c, item)
    assert "notify Initech" in " ".join(str(s.get("text")) for s in full["sources"])
    # A statement classified restricted is not visible at all without the grant (404, not 403).
    secret = mk(c, "Incident IR-0042 involved a misconfigured bucket.", disclosure="restricted")
    assert viewer.get(f"/api/knowledge/{secret['id']}").status_code == 404
    assert secret["id"] not in {i["id"] for i in viewer.get("/api/knowledge").json()["items"]}
    assert "IR-0042" not in viewer.get("/api/knowledge/export.yaml").text


def test_history_selection_without_restricted_access_is_refused(
    curator_admin: Any, app: Any, db: Session
) -> None:
    c = curator_admin
    _ingest_history(c)
    breach = db.scalar(select(AnswerVersion.id).where(AnswerVersion.text.ilike("%notify Initech%")))
    curator = client_for(app, c, "c2@example.test", ["compliance"], curation=True)
    r = curator.post(
        "/api/knowledge/from-history",
        json={
            "answer_version_ids": [str(breach)],
            "revision": {"statement": "Breach notices go out promptly."},
        },
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "restricted_sources"
    no_curation = client_for(app, c, "c3@example.test", ["compliance"])
    r = no_curation.post(
        "/api/knowledge/from-history",
        json={"answer_version_ids": [str(breach)], "revision": {"statement": "x"}},
    )
    assert r.status_code == 403


# ------------------------------------------------------- AC 9: processing independent of disclosure


def test_ac09_processing_authorization_is_independent_of_disclosure(
    w: Any, admin_client: Any, db: Session
) -> None:
    from sqp.processing.boundary import Ref
    from sqp.processing.eligibility import Reason as PReason

    c = admin_client
    dest, _ = ready(w)
    item = external(c)
    qn, _ = live_qn(c)
    principal = Principal(
        person_id=uuid.uuid4(), display_name="t", roles=frozenset({Role.ADMIN}), restricted_access=False
    )
    res = retrieval.for_questionnaire(db, principal, uuid.UUID(qn))
    assert [s.item_id for s in res.eligible] == [uuid.UUID(item["id"])]
    ref = res.eligible[0].content_item()
    assert ref == Ref("knowledge_revision", res.eligible[0].revision_id)
    # Disclosure eligibility does not authorize external processing (D27 needs a record authorization)...
    assert PReason.RECORD_UNAUTHORIZED in w.denied(dest, [ref])
    w.authorize_record("knowledge_revision", ref.id)
    w.send(dest, [ref])
    # ...and processing authorization never makes a statement disclosable.
    internal = approve(
        c, mk(c, "Internal-only escalation path.", applicability="general", disclosure="internal")
    )
    iref = Ref("knowledge_revision", uuid.UUID(internal["approved_revision_id"]))
    w.authorize_record("knowledge_revision", iref.id)
    w.send(dest, [iref])
    assert internal["id"] not in eligible_ids(c, qn)
    assert reasons_for(c, qn, internal) == ["not_external"]
    # A record authorization is pinned to the statement: a new revision is not authorized by it.
    revise(c, item, statement="Customer data is encrypted at rest with AES-256-GCM.")
    new_rev = uuid.UUID(detail(c, item)["latest_revision_id"])
    assert PReason.RECORD_UNAUTHORIZED in w.denied(dest, [Ref("knowledge_revision", new_rev)])
    # EligibleStatement cannot be forged outside retrieval.
    with pytest.raises(TypeError):
        retrieval.EligibleStatement(
            uuid.uuid4(), "KN-1", uuid.uuid4(), 1, "x", None, "external", "general", uuid.uuid4(), NOW
        )


# ------------------------------------------------------------------ AC 10: separation of duties


def test_ac10_separation_of_duties_when_enabled(admin_client: Any, app: Any) -> None:
    c = admin_client
    item = mk(c, applicability="general", disclosure="external")
    assert decide(c, item, "accuracy").status_code == 200
    set_settings(c, approvals={"require_separate_approvers": True})
    r = decide(c, item, "disclosure")
    assert r.status_code == 409 and r.json()["error"]["code"] == "separation_required"
    second = client_for(app, c, "approver2@example.test", ["approver"])
    r = decide(second, item, "disclosure")
    assert r.status_code == 200, r.text
    assert detail(c, item)["status"] == "approved"
    # Per-class separation: only NDA needs two people.
    set_settings(
        c,
        approvals={"require_separate_approvers": False, "require_separate_approvers_for_disclosure": ["nda"]},
    )
    ext = mk(c, "TLS 1.2+ is enforced.", applicability="general", disclosure="external")
    approve(c, ext)  # same person, allowed
    nda = mk(
        c,
        "Pen test reports are shared under NDA.",
        applicability="general",
        disclosure="nda",
        nda_authorization="any_customer_with_nda",
    )
    assert decide(c, nda, "accuracy").status_code == 200
    assert decide(c, nda, "disclosure").json()["error"]["code"] == "separation_required"


# -------------------------------------------------------------- AC 11: unknown metadata grants nothing


def test_ac11_unknown_metadata_grants_nothing(admin_client: Any) -> None:
    c = admin_client
    item = mk(c, "Logs are retained for one year.")  # everything unknown by default
    d = detail(c, item)
    rev = d["revisions"][0]
    assert (rev["applicability"], rev["disclosure"], rev["nda_authorization"]) == ("unknown",) * 3
    assert d["owner"] is None and d["topic"] is None and d["review_interval_days"] is None
    assert decide(c, item, "accuracy").status_code == 200  # accuracy needs nothing else
    assert decide(c, item, "disclosure").json()["error"]["code"] == "disclosure_unknown"
    r = revise(c, item, disclosure="external")
    assert r.status_code == 200
    assert decide(c, item, "disclosure").json()["error"]["code"] == "applicability_unknown"
    qn, _ = live_qn(c, customer=None)
    assert retrieve(c, qn)["eligible"] == []
    # Readiness explains what is missing rather than guessing it.
    assert d["readiness"]["ready"] is False and d["readiness"]["blockers"]


# ------------------------------------------------------------ AC 12: consolidation keeps provenance


def test_ac12_consolidation_preserves_provenance(admin_client: Any, db: Session) -> None:
    c = admin_client
    a = mk(c, "MFA is enforced for all staff.", note="From the 2025 security policy.")
    b = mk(c, "Multi-factor authentication is required for employees.", note="From the IT handbook.")
    target = mk(c, "MFA is enforced for all employees and contractors.")
    r = c.post(
        f"/api/knowledge/{target['id']}/consolidate",
        json={"item_ids": [a["id"], b["id"]], "reason": "Duplicates"},
    )
    assert r.status_code == 200, r.text
    d = r.json()
    notes = {s.get("note") for s in d["sources"] if s["type"] == "note"}
    assert {"From the 2025 security policy.", "From the IT handbook."} <= notes
    via = {s["via_item_id"] for s in d["sources"] if s["via_item_id"]}
    assert via == {a["id"], b["id"]}
    assert {s["type"] for s in d["sources"]} >= {"knowledge_item", "note"}
    for folded in (a, b):
        fd = detail(c, folded)
        assert fd["status"] == "archived" and fd["consolidated_into"]["id"] == target["id"]
        assert fd["revisions"]  # history preserved
    # Nothing merges automatically: related items are only suggested, labelled heuristic.
    rel = c.post("/api/knowledge/related", json={"statement": "MFA is enforced for all employees."}).json()
    assert rel["heuristic"] is True
    assert knowledge_events(db, "knowledge.consolidated")[-1].payload["count"] == 2


# ---------------------------------------------------------------- AC 13: reuse does not reset freshness


def test_ac13_reuse_does_not_reset_freshness(admin_client: Any, db: Session) -> None:
    c = admin_client
    item = external(c)
    age(db, item, 100)
    before = detail(c, item)["freshness"]["last_verified_at"]
    qn, q = live_qn(c)
    retrieve(c, qn)
    rid = detail(c, item)["approved_revision_id"]
    r = c.post(
        f"/api/questions/{q['id']}/insert-knowledge", json={"base_version_id": None, "revision_ids": [rid]}
    )
    assert r.status_code == 200, r.text
    q = r.json()["question"]
    assert q["citations"] and q["citations"][0]["display_id"] == item["display_id"]
    assert q["disposition"] == "answered_from_knowledge"
    r = c.post(f"/api/questions/{q['id']}/approve", json={"version_id": q["current"]["id"]})
    assert r.status_code == 200, r.text
    assert detail(c, item)["freshness"]["last_verified_at"] == before
    used = knowledge_events(db, "knowledge.used")
    assert used and used[-1].payload["item_id"] == item["id"]
    assert detail(c, item)["usage"]


def test_insertion_and_approval_recheck_eligibility(admin_client: Any) -> None:
    c = admin_client
    item = external(c)
    rid = detail(c, item)["approved_revision_id"]
    qn, q = live_qn(c)
    q = c.post(
        f"/api/questions/{q['id']}/insert-knowledge", json={"base_version_id": None, "revision_ids": [rid]}
    ).json()["question"]
    c.post(f"/api/knowledge/{item['id']}/suspend", json={"reason": "Under review"})
    r = c.post(f"/api/questions/{q['id']}/approve", json={"version_id": q["current"]["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "citation_ineligible"
    draft = mk(c, "Draft statement.")
    r = c.post(
        f"/api/questions/{q['id']}/insert-knowledge",
        json={
            "base_version_id": q["current"]["id"],
            "revision_ids": [detail(c, draft)["latest_revision_id"]],
        },
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "knowledge_ineligible"
    # Editing the cited statement away drops the citation instead of claiming support.
    q2 = _answer(c, q, "Our own words, nothing cited.")
    assert q2["citations"] == []


# ---------------------------------------------------- AC 14: archive-only creates no obligation


def test_ac14_archive_only_creates_no_maintenance_obligation(admin_client: Any, db: Session) -> None:
    c = admin_client
    qn, q = live_qn(c)
    q = _answer(c, q, "Encrypted with AES-256.")
    c.post(
        f"/api/questions/{q['id']}/approve",
        json={"version_id": q["current"]["id"], "persistence": "archive_only"},
    )
    assert db.scalar(select(func.count()).select_from(KnowledgeItem)) == 0
    s = c.get("/api/knowledge/summary").json()
    assert s["by_status"]["draft"] == 0 and s["approved_stale"] == 0 and s["maintained_unowned"] == 0
    # Promote creates a maintained draft (still a draft: approval required).
    qn, q = live_qn(c)
    q = _answer(c, q, "Backups are encrypted with AES-256.")
    r = c.post(
        f"/api/questions/{q['id']}/approve", json={"version_id": q["current"]["id"], "persistence": "promote"}
    )
    assert r.status_code == 200
    item = db.scalars(select(KnowledgeItem)).one()
    assert (item.status, item.maintenance, item.approved_revision_id) == ("draft", "maintained", None)
    # Update-existing proposes a new revision of the chosen item, never approved.
    target = external(c, "Backups are encrypted.")
    qn, q = live_qn(c)
    q = _answer(c, q, "Backups are encrypted with AES-256 and tested monthly.")
    r = c.post(
        f"/api/questions/{q['id']}/approve",
        json={
            "version_id": q["current"]["id"],
            "persistence": "update_existing",
            "target_item_id": target["id"],
        },
    )
    assert r.status_code == 200, r.text
    td = detail(c, target)
    assert td["latest_revision_id"] != td["approved_revision_id"]
    assert any(s["type"] == "live_answer" for s in td["sources"])
    mix = [e.payload["decision"] for e in knowledge_events(db, "answer.persistence_decided")]
    assert mix == ["archive_only", "promote", "update_existing"]


def test_persistence_other_than_archive_needs_knowledge_edit(admin_client: Any, app: Any) -> None:
    c = admin_client
    approver = client_for(app, c, "a3@example.test", ["approver"])
    qn, q = live_qn(c)
    q = _answer(c, q, "Encrypted.")
    r = approver.post(
        f"/api/questions/{q['id']}/approve", json={"version_id": q["current"]["id"], "persistence": "promote"}
    )
    assert r.status_code == 403


# ------------------------------------------------------------------------- contradictions


def test_confirmed_contradictions_block_both_items_for_overlapping_scope(admin_client: Any) -> None:
    c = admin_client
    a = external(c, "Data is retained for 30 days after termination.")
    b = mk(
        c, "Data is retained for 90 days after termination.", applicability="general", disclosure="external"
    )
    r = c.post(
        "/api/knowledge/relations", json={"item_a_id": a["id"], "item_b_id": b["id"], "kind": "contradiction"}
    )
    assert r.status_code == 201
    assert decide(c, b, "accuracy").status_code == 200
    r = decide(c, b, "disclosure")
    assert r.status_code == 409 and r.json()["error"]["code"] == "contradiction_unresolved"
    qn, _ = live_qn(c)
    assert a["id"] in eligible_ids(c, qn)  # the incompatible statement was never authorized
    # Confirming a contradiction between two already-approved items blocks both at once.
    d = external(c, "Data is deleted immediately after termination.")
    c.post(
        "/api/knowledge/relations", json={"item_a_id": a["id"], "item_b_id": d["id"], "kind": "contradiction"}
    )
    assert "contradiction_unresolved" in reasons_for(c, qn, a)
    assert "contradiction_unresolved" in reasons_for(c, qn, d)
    c.post(f"/api/knowledge/{d['id']}/suspend", json={"reason": "Contradicts KN retention"})
    assert a["id"] in eligible_ids(c, qn)
    # Reinstating it is refused while the contradiction stands.
    r = c.post(f"/api/knowledge/{d['id']}/reinstate", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "contradiction_unresolved"
    # Resolving: retire one side, and the other becomes eligible again.
    c.post(f"/api/knowledge/{b['id']}/archive", json={"reason": "Superseded"})
    assert a["id"] in eligible_ids(c, qn)
    # A historical change or scope difference is not a contradiction and blocks nothing.
    c2 = mk(c, "Data was retained for 60 days before 2025.", applicability="general", disclosure="external")
    c.post(
        "/api/knowledge/relations",
        json={"item_a_id": a["id"], "item_b_id": c2["id"], "kind": "historical_change"},
    )
    approve(c, c2)
    assert {a["id"], c2["id"]} <= eligible_ids(c, qn)


def test_reverification_flags_block_until_resolved(admin_client: Any, db: Session) -> None:
    c = admin_client
    item = external(c)
    qn, _ = live_qn(c)
    r = c.post(
        f"/api/knowledge/{item['id']}/flags", json={"trigger": "owner_correction", "note": "Check key length"}
    )
    assert r.status_code == 201
    assert reasons_for(c, qn, item) == ["needs_reverification"]
    flag = r.json()["flags"][0]
    r = c.post(f"/api/knowledge/flags/{flag['id']}/resolve", json={"resolution": "verified"})
    assert r.status_code == 200
    assert item["id"] in eligible_ids(c, qn)
    assert knowledge_events(db, "reverification.resolved")[-1].payload["resolution"] == "verified"


# ------------------------------------------------------------------- roles and bulk actions


def test_roles_viewers_read_only_sme_nothing(admin_client: Any, app: Any) -> None:
    c = admin_client
    item = mk(c)
    viewer = client_for(app, c, "v@example.test", ["viewer"])
    sme = client_for(app, c, "s@example.test", ["sme"])
    assert viewer.get("/api/knowledge").status_code == 200
    assert viewer.post("/api/knowledge", json={"statement": "x"}).status_code == 403
    assert decide(viewer, item, "accuracy").status_code == 403
    assert sme.get("/api/knowledge").status_code == 403
    approver = client_for(app, c, "ap@example.test", ["approver"])
    assert approver.post("/api/knowledge", json={"statement": "x"}).status_code == 403
    assert decide(approver, item, "accuracy").status_code == 200
    r = approver.post("/api/knowledge/bulk", json={"ids": [item["id"]], "action": "archive"})
    assert r.status_code == 403


def test_bulk_actions_report_each_item(admin_client: Any) -> None:
    c = admin_client
    a, b = external(c, "One."), external(c, "Two.")
    d = mk(c, "Draft.")
    r = c.post(
        "/api/knowledge/bulk",
        json={"ids": [a["id"], b["id"], d["id"]], "action": "suspend", "reason": "Audit"},
    )
    assert r.status_code == 200
    out = r.json()
    assert set(out["done"]) == {a["id"], b["id"]}
    assert [s["code"] for s in out["skipped"]] == ["not_approved"]
    r = c.post("/api/knowledge/bulk", json={"ids": [a["id"]], "action": "suspend"})
    assert r.status_code == 422


def test_search_filters_and_metadata(admin_client: Any) -> None:
    c = admin_client
    a = external(c, "Customer data is encrypted at rest with AES-256.", topic="Encryption")
    mk(c, "Vendors are reviewed annually.", topic="Vendor management")
    res = c.get("/api/knowledge", params={"q": "encrypted"}).json()
    assert [i["id"] for i in res["items"]] == [a["id"]]
    assert c.get("/api/knowledge", params={"q": a["display_id"]}).json()["items"][0]["id"] == a["id"]
    assert len(c.get("/api/knowledge", params={"status": "draft"}).json()["items"]) == 1
    assert len(c.get("/api/knowledge", params={"topic": "Encryption"}).json()["items"]) == 1
    d = detail(c, a)
    r = c.patch(
        f"/api/knowledge/{a['id']}",
        json={"version": d["version"], "maintenance": "maintained", "set": ["maintenance"]},
    )
    assert r.status_code == 200 and r.json()["maintenance"] == "maintained"
    assert r.json()["approved_revision_id"] == d["approved_revision_id"]  # metadata never re-approves
    r = c.patch(f"/api/knowledge/{a['id']}", json={"version": d["version"], "topic": "x", "set": ["topic"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "item_changed"


def test_events_carry_no_statement_text(admin_client: Any, db: Session) -> None:
    c = admin_client
    secret = "Unique synthetic sentence 7f3a about key escrow."
    item = mk(c, secret)
    approve(c, mk(c, "Other.", applicability="general", disclosure="external"))
    revise(c, item, statement=secret + " Revised.")
    rows = db.execute(text("select payload::text from events where type like 'knowledge.%'")).scalars().all()
    assert rows and not any("key escrow" in r for r in rows)


# ---------------------------------------------------------- AC 16: empty production stays empty


def test_ac16_production_starts_with_an_empty_corpus(admin_client: Any, db: Session) -> None:
    assert db.scalar(select(func.count()).select_from(KnowledgeItem)) == 0
    assert db.scalar(select(func.count()).select_from(KnowledgeRevision)) == 0
    s = admin_client.get("/api/knowledge/summary").json()
    assert sum(s["by_status"].values()) == 0
    assert admin_client.get("/api/knowledge").json()["items"] == []


def test_retrieval_requires_a_live_questionnaire(admin_client: Any, db: Session) -> None:
    c = admin_client
    principal = Principal(person_id=uuid.uuid4(), display_name="t", roles=frozenset({Role.SME}))
    with pytest.raises(retrieval.RetrievalDenied):
        retrieval.for_questionnaire(db, principal, uuid.uuid4())
    assert c.get(f"/api/knowledge/for-questionnaire/{uuid.uuid4()}").status_code == 404
    hist = db.scalar(select(Questionnaire.id).where(Questionnaire.origin != "live"))
    assert hist is None or c.get(f"/api/knowledge/for-questionnaire/{hist}").status_code == 404


# ------------------------------------------------------------- AC 15: metrics reconcile with events


def test_ac15_knowledge_metrics_from_a_hand_built_fixture() -> None:
    from sqp.analytics.metrics import (
        h6_review_outcomes,
        k3_knowledge_reuse,
        k6_corpus_growth,
        k7_review_latency,
        k8_persistence_mix,
        q4_resolution_mix,
    )
    from tests.test_metrics import WINDOW, Seq

    s = Seq()
    s.add("questionnaire.created", "qn1", source="manual")
    # Before the window: K-0001 approved already (counts as the starting corpus).
    s.events.clear()
    s.t = WINDOW.start - timedelta(days=3)
    s.add("knowledge.item_created", "k1", **{"from": "manual"})
    s.add("knowledge.revision_created", "k1", revision_id="r1")
    s.add("knowledge.revision_approved", "k1", revision_id="r1", after=timedelta(hours=1))
    s.add("knowledge.status_changed", "k1", to="approved", **{"from": "draft"})
    s.t = WINDOW.start
    s.add("questionnaire.created", "qn1", source="manual")
    # In the window: two items created (proposal, live answer), one approved after 4 hours.
    s.add("knowledge.item_created", "k2", **{"from": "proposal"})
    s.add("knowledge.revision_created", "k2", revision_id="r2")
    s.add("knowledge.revision_approved", "k2", revision_id="r2", after=timedelta(hours=4))
    s.add("knowledge.status_changed", "k2", to="approved", **{"from": "draft"})
    s.add("knowledge.item_created", "k3", **{"from": "live_answer"})
    # Answers: one cites k1 (from knowledge), one composes k1 + k2, one is manual.
    s.add("answer.approved", "q1", bulk=False, citations=1, disposition="answered_from_knowledge")
    s.add("knowledge.used", "k1", item_id="k1", key="knowledge.used:k1:a1")
    s.add("knowledge.used", "k1", item_id="k1", key="knowledge.used:k1:a1")  # duplicate delivery
    s.add("answer.persistence_decided", "q1", answer_version_id="a1", decision="archive_only")
    s.add("answer.approved", "q2", bulk=False, citations=2, disposition="answered_by_composition")
    s.add("knowledge.used", "k1", item_id="k1", key="knowledge.used:k1:a2")
    s.add("knowledge.used", "k2", item_id="k2", key="knowledge.used:k2:a2")
    s.add("answer.persistence_decided", "q2", answer_version_id="a2", decision="archive_only")
    s.add("answer.approved", "q3", bulk=False, citations=0)
    s.add("answer.persistence_decided", "q3", answer_version_id="a3", decision="reuse_on_demand")
    # Review: a flag opened and resolved as verified 2 hours later; k2 archived by consolidation.
    s.add("reverification.opened", "k1", flag_id="f1", trigger="manual")
    s.add("reverification.resolved", "k1", flag_id="f1", resolution="verified", after=timedelta(hours=2))
    s.add("knowledge.consolidated", "k1", count=1)
    s.add("knowledge.status_changed", "k2", to="archived", **{"from": "approved"})

    k3 = k3_knowledge_reuse(s.events, WINDOW)
    assert k3.value == {"uses": 3, "items_used": 2}
    assert k3.n == 1  # only k1 is approved at the window end (k2 was archived)
    assert k3.detail["uses_per_item"] == {"k1": 2, "k2": 1}
    assert k3.detail["share_of_approved_used"] == 1.0
    k6 = k6_corpus_growth(s.events, WINDOW)
    assert k6.value == {
        "approved_net_change": 0,
        "approved_at_end": 1,
        "created": {"live_answer": 1, "proposal": 1},
        "consolidated": 1,
        "archived": 1,
    }
    assert k7_review_latency(s.events, WINDOW).value == {"median": 4.0, "p90": 4.0}
    assert k8_persistence_mix(s.events, WINDOW).value == {"archive_only": 2, "reuse_on_demand": 1}
    h6 = h6_review_outcomes(s.events, WINDOW)
    assert h6.value == {"verified": 1} and h6.detail["latency_hours"]["median"] == 2.0
    assert q4_resolution_mix(s.events, WINDOW).value == {
        "answered_by_composition": 1,
        "answered_from_knowledge": 1,
        "answered_manually": 1,
    }


def test_ac15_knowledge_metrics_reconstructed_from_a_real_workflow(admin_client: Any, db: Session) -> None:
    from sqp.analytics.metrics import Ev, Window, compute_all
    from sqp.core.events import load_events

    c = admin_client
    a = external(c, "Customer data is encrypted at rest with AES-256.")
    b = external(c, "TLS 1.2 or higher protects data in transit.")
    qn, q = live_qn(c)
    ra, rb = (detail(c, x)["approved_revision_id"] for x in (a, b))
    q = c.post(
        f"/api/questions/{q['id']}/insert-knowledge", json={"base_version_id": None, "revision_ids": [ra, rb]}
    ).json()["question"]
    c.post(f"/api/questions/{q['id']}/approve", json={"version_id": q["current"]["id"]})
    r = c.post(f"/api/questionnaires/{qn}/questions", json={"text": "Do you keep audit logs?"})
    assert r.status_code == 201
    q2 = next(
        x for x in c.get(f"/api/questionnaires/{qn}/questions").json() if x["text"].startswith("Do you keep")
    )
    q2 = _answer(c, q2, "Audit logs are kept for one year.")
    c.post(
        f"/api/questions/{q2['id']}/approve",
        json={"version_id": q2["current"]["id"], "persistence": "promote"},
    )
    flag = c.post(f"/api/knowledge/{a['id']}/flags", json={"trigger": "manual"}).json()["flags"][0]
    c.post(f"/api/knowledge/flags/{flag['id']}/resolve", json={"resolution": "verified"})

    events = [Ev.from_row(r) for r in load_events(db)]
    now = datetime.now(UTC)
    m = compute_all(events, Window(now - timedelta(days=1), now + timedelta(minutes=1)))
    assert m["K3"].value == {"uses": 2, "items_used": 2} and m["K3"].n == 2
    assert m["K6"].value["approved_net_change"] == 2
    assert m["K6"].value["created"] == {"live_answer": 1, "manual": 2}
    assert m["K7"].n == 2
    assert m["K8"].value == {"archive_only": 1, "promote": 1}
    assert m["H6"].value == {"verified": 1}
    assert m["Q4"].value == {"answered_by_composition": 1, "answered_manually": 1}
    # Recorded counts reconcile with the stored rows.
    assert db.scalar(select(func.count()).select_from(KnowledgeItem)) == 3


# ------------------------------------------------------------- regressions from the independent review


def test_review_reactivation_discards_earlier_approvals(admin_client: Any) -> None:
    """Finding 1: archiving and reactivating must not bring the old approvals back, and the earlier
    approvers must be able to approve again."""
    c = admin_client
    item = external(c, "Access reviews are performed quarterly.")
    assert c.post(f"/api/knowledge/{item['id']}/archive", json={}).status_code == 200
    r = c.post(f"/api/knowledge/{item['id']}/reactivate", json={})
    assert r.status_code == 200, r.text
    d = detail(c, item)
    assert d["status"] == "draft" and d["approved_revision_id"] is None
    latest = next(x for x in d["revisions"] if x["is_latest"])
    assert latest["rev"] == 2 and latest["approvals"]["accuracy"] == [] == latest["approvals"]["disclosure"]
    # One fresh approval must not complete the pair on the strength of the pre-archive one.
    assert decide(c, item, "accuracy").status_code == 200
    assert detail(c, item)["status"] == "draft"
    assert decide(c, item, "disclosure").status_code == 200
    assert detail(c, item)["status"] == "approved"


def test_review_approving_a_pending_revision_does_not_refresh_the_old_one(
    admin_client: Any, db: Session
) -> None:
    """Finding 2: an accuracy approval of a pending draft must not make the stale revision in force
    current again; a disclosure-only revision with a carried approval keeps the old verification date."""
    c = admin_client
    qn, _ = live_qn(c)
    item = external(c, "Backups are retained for 35 days.")
    age(db, item, 400)
    assert revise(c, item, statement="Backups are retained for 30 days.").status_code == 200
    assert decide(c, item, "accuracy").status_code == 200
    d = detail(c, item)
    assert d["freshness"]["state"] == "stale"
    assert Reason.STALE.value in reasons_for(c, qn, item)
    # Completing the pair approves the new revision, which someone actually confirmed: now current.
    assert decide(c, item, "disclosure").status_code == 200
    assert detail(c, item)["freshness"]["state"] == "current"
    # A disclosure-only revision carries the accuracy approval; approving it does not reconfirm.
    age(db, item, 400)
    assert revise(c, item, disclosure="internal").status_code == 200
    assert decide(c, item, "disclosure").status_code == 200
    d = detail(c, item)
    assert d["approved"]["disclosure"] == "internal" and d["freshness"]["state"] == "stale"


def test_review_hidden_revisions_and_neighbours_are_redacted(curator_admin: Any, app: Any) -> None:
    """Findings 3 and 5: a reader without restricted access sees neither a restricted intermediate
    revision nor the identity or notes of restricted neighbours, pointers or contradiction details."""
    c = curator_admin
    viewer = client_for(app, c, "viewer@example.test", ["viewer"])
    item = mk(c, "Pen test summaries are shared on request.", applicability="general", disclosure="external")
    assert (
        revise(
            c, item, statement="Pen test IR-0099 found a critical issue.", disclosure="restricted"
        ).status_code
        == 200
    )
    assert (
        revise(
            c, item, statement="Pen test summaries are shared under NDA.", disclosure="internal"
        ).status_code
        == 200
    )
    d = detail(viewer, item)
    assert d["hidden_revisions"] == 1
    assert "IR-0099" not in str(d)
    # A restricted neighbour: relation shown without its id or note.
    secret = mk(c, "Incident IR-0042 affected one tenant.", disclosure="restricted")
    r = c.post(
        "/api/knowledge/relations",
        json={"item_a_id": item["id"], "item_b_id": secret["id"], "kind": "duplicate", "note": "see IR-0042"},
    )
    assert r.status_code in (200, 201), r.text
    rels = detail(viewer, item)["relations"]
    assert rels and rels[0]["item"]["id"] is None and rels[0]["note"] is None
    assert secret["id"] not in str(detail(viewer, item))
    # A contradiction with a restricted item is reported without naming it.
    a = external(c, "Logs are kept for 400 days.")
    b = mk(c, "Logs are kept for 90 days.", applicability="general", disclosure="restricted")
    assert approve(c, b)["status"] == "approved"
    r = c.post(
        "/api/knowledge/relations", json={"item_a_id": a["id"], "item_b_id": b["id"], "kind": "contradiction"}
    )
    assert r.status_code in (200, 201), r.text
    approver = client_for(app, c, "approver@example.test", ["approver"])
    assert c.post(f"/api/knowledge/{a['id']}/suspend", json={"reason": "check"}).status_code == 200
    r = approver.post(f"/api/knowledge/{a['id']}/reinstate", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "contradiction_unresolved"
    assert b["id"] not in r.text and r.json()["error"]["details"]["hidden"] == 1


def test_review_consolidation_never_moves_restricted_material_under_a_readable_item(
    curator_admin: Any,
) -> None:
    """Finding 4."""
    c = curator_admin
    target = mk(c, "MFA is enforced for all staff.", applicability="general", disclosure="internal")
    secret = mk(c, "MFA bypass IR-0007 was closed.", disclosure="restricted")
    r = c.post(f"/api/knowledge/{target['id']}/consolidate", json={"item_ids": [secret["id"]]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "restricted_consolidation"
    vault = mk(c, "MFA incidents are tracked.", disclosure="restricted")
    r = c.post(f"/api/knowledge/{vault['id']}/consolidate", json={"item_ids": [secret["id"]]})
    assert r.status_code == 200, r.text


def test_review_update_existing_checks_the_base_and_resets_disclosure(admin_client: Any) -> None:
    """Finding 6: a proposal from a completed answer is refused when the item changed since it was picked
    or already has a pending revision, and it never inherits where the item applies or who may see it."""
    c = admin_client
    target = external(c, "Backups are encrypted.")
    base = detail(c, target)["latest_revision_id"]
    assert revise(c, target, limitations="Excludes legacy archives.").status_code == 200
    _, q = live_qn(c)
    q = _answer(c, q, "Backups are encrypted with AES-256.")
    body = {
        "version_id": q["current"]["id"],
        "persistence": "update_existing",
        "target_item_id": target["id"],
    }
    r = c.post(f"/api/questions/{q['id']}/approve", json={**body, "target_base_revision_id": base})
    assert r.status_code == 409 and r.json()["error"]["code"] == "revision_superseded"
    r = c.post(f"/api/questions/{q['id']}/approve", json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "pending_revision"
    fresh = external(c, "Keys are rotated yearly.")
    _, q = live_qn(c)
    q = _answer(c, q, "Keys are rotated every year by the platform team.")
    r = c.post(
        f"/api/questions/{q['id']}/approve",
        json={
            "version_id": q["current"]["id"],
            "persistence": "update_existing",
            "target_item_id": fresh["id"],
            "target_base_revision_id": detail(c, fresh)["latest_revision_id"],
        },
    )
    assert r.status_code == 200, r.text
    latest = next(x for x in detail(c, fresh)["revisions"] if x["is_latest"])
    assert (latest["applicability"], latest["disclosure"]) == ("unknown", "unknown")


def test_review_stale_items_are_not_made_current_by_changing_the_schedule(
    admin_client: Any, db: Session
) -> None:
    """Finding 9."""
    c = admin_client
    item = external(c, "Vendors are reviewed annually.")
    age(db, item, 400)
    d = detail(c, item)
    r = c.patch(
        f"/api/knowledge/{item['id']}",
        json={"version": d["version"], "review_interval_days": 3650, "set": ["review_interval_days"]},
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "reconfirm_first"
    r = c.patch(
        f"/api/knowledge/{item['id']}",
        json={"version": d["version"], "review_interval_days": 30, "set": ["review_interval_days"]},
    )
    assert r.status_code == 200  # shortening keeps it stale, which is allowed


def test_review_retrieval_hides_items_whose_latest_revision_is_restricted(
    curator_admin: Any, app: Any
) -> None:
    """Finding 8: the approved revision is not served to a reader who could not see the item."""
    c = curator_admin
    item = external(c, "Data centres are ISO 27001 certified.")
    assert (
        revise(
            c, item, statement="Data centre DC-3 failed audit item 12.", disclosure="restricted"
        ).status_code
        == 200
    )
    qn, _ = live_qn(c)
    assert item["id"] in eligible_ids(c, qn)
    viewer = client_for(app, c, "approver2@example.test", ["approver"])
    r = viewer.get(f"/api/knowledge/for-questionnaire/{qn}", params={"q": ""})
    assert r.status_code == 200 and item["id"] not in r.text


# ------------------------------------------------------------------------------- M4 closeout (M5 entry)


def test_closeout_holds_and_authorization_survive_consolidation_and_revision(
    w: Any, admin_client: Any
) -> None:
    """A merged item never gains broader processing authorization than its contributing sources: the
    folded item's statement must be authorized in its own right, and holds on it keep applying after
    the merge and after later revisions of the target."""
    from sqp.processing.boundary import Ref
    from sqp.processing.eligibility import Reason as PReason

    c = admin_client
    dest, _ = ready(w)
    # Classified, because a statement nobody has classified is never sent at all.
    who = {"applicability": "general", "disclosure": "external"}
    folded = mk(c, "MFA is enforced for all staff.", **who)
    target = mk(c, "MFA is enforced for all employees and contractors.", **who)
    folded_rev = uuid.UUID(detail(c, folded)["latest_revision_id"])
    r = c.post(f"/api/knowledge/{target['id']}/consolidate", json={"item_ids": [folded["id"]]})
    assert r.status_code == 200, r.text
    target_rev = uuid.UUID(detail(c, target)["latest_revision_id"])
    ref = Ref("knowledge_revision", target_rev)
    w.authorize_record("knowledge_revision", target_rev)
    # The target alone is not enough: the folded statement contributed and is not authorized.
    assert PReason.RECORD_UNAUTHORIZED in w.denied(dest, [ref])
    w.authorize_record("knowledge_revision", folded_rev)
    w.send(dest, [ref])
    # A hold on the folded item still applies to the merged item.
    w.hold("knowledge_item", uuid.UUID(folded["id"]))
    assert PReason.HELD in w.denied(dest, [ref])
    w.hold("knowledge_item", uuid.UUID(folded["id"]), active=False)
    w.send(dest, [ref])
    # A later revision of the target inherits the folded lineage (and needs its own authorization).
    assert (
        revise(c, target, statement="MFA is enforced for every employee and contractor.").status_code == 200
    )
    new_ref = Ref("knowledge_revision", uuid.UUID(detail(c, target)["latest_revision_id"]))
    w.authorize_record("knowledge_revision", new_ref.id)
    w.send(dest, [new_ref])
    w.hold("knowledge_item", uuid.UUID(folded["id"]))
    assert PReason.HELD in w.denied(dest, [new_ref])
    # The hold API accepts knowledge subjects (holds need the curation grant).
    grant(c, curation=True)
    r = c.post("/api/processing/holds", json={"subject_kind": "knowledge_item", "subject_id": target["id"]})
    assert r.status_code == 201, r.text


def test_closeout_nested_consolidation_is_followed_and_fails_closed(w: Any, admin_client: Any) -> None:
    from sqp.processing.boundary import Ref
    from sqp.processing.eligibility import Reason as PReason

    c = admin_client
    dest, _ = ready(w)
    # Classified, because a statement nobody has classified is never sent at all.
    who = {"applicability": "general", "disclosure": "external"}
    inner = mk(c, "Backups are encrypted.", **who)
    middle = mk(c, "Backups are encrypted with AES-256.", **who)
    outer = mk(c, "Backups are encrypted with AES-256 and tested quarterly.", **who)
    assert (
        c.post(f"/api/knowledge/{middle['id']}/consolidate", json={"item_ids": [inner["id"]]}).status_code
        == 200
    )
    assert (
        c.post(f"/api/knowledge/{outer['id']}/consolidate", json={"item_ids": [middle["id"]]}).status_code
        == 200
    )
    revs = {
        k: uuid.UUID(detail(c, x)["latest_revision_id"])
        for k, x in (("i", inner), ("m", middle), ("o", outer))
    }
    w.authorize_record("knowledge_revision", revs["o"])
    w.authorize_record("knowledge_revision", revs["m"])
    ref = Ref("knowledge_revision", revs["o"])
    assert PReason.RECORD_UNAUTHORIZED in w.denied(dest, [ref])  # two levels down
    w.authorize_record("knowledge_revision", revs["i"])
    w.send(dest, [ref])
    w.hold("knowledge_item", uuid.UUID(inner["id"]))
    assert PReason.HELD in w.denied(dest, [ref])


def test_closeout_contradictory_items_forced_into_approval_are_both_ineligible(
    admin_client: Any, db: Session
) -> None:
    """Even if concurrent approvals had both completed, retrieval evaluates contradictions on every read
    and blocks both items for overlapping scope."""
    c = admin_client
    a = external(c, "Logs are retained for 1 year.")
    b = mk(c, "Logs are retained for 30 days.", applicability="general", disclosure="external")
    r = c.post(
        "/api/knowledge/relations", json={"item_a_id": a["id"], "item_b_id": b["id"], "kind": "contradiction"}
    )
    assert r.status_code == 201
    # Simulate the lost race directly in the database.
    assert decide(c, b, "accuracy").status_code == 200
    rid = uuid.UUID(detail(c, b)["latest_revision_id"])
    db.execute(
        update(KnowledgeItem)
        .where(KnowledgeItem.id == uuid.UUID(b["id"]))
        .values(status="approved", approved_revision_id=rid)
    )
    from sqp.models import KnowledgeApproval

    db.add(KnowledgeApproval(revision_id=rid, kind="disclosure", decision="approved", approver_id=None))
    db.commit()
    qn, _ = live_qn(c)
    assert "contradiction_unresolved" in reasons_for(c, qn, a)
    assert "contradiction_unresolved" in reasons_for(c, qn, b)


def test_closeout_concurrent_approvals_of_contradictory_items_cannot_both_succeed(
    app: Any, admin_client: Any
) -> None:
    import threading

    c = admin_client
    a = mk(c, "Keys rotate every 90 days.", applicability="general", disclosure="external")
    b = mk(c, "Keys rotate every 365 days.", applicability="general", disclosure="external")
    for x in (a, b):
        assert decide(c, x, "accuracy").status_code == 200
    r = c.post(
        "/api/knowledge/relations", json={"item_a_id": a["id"], "item_b_id": b["id"], "kind": "contradiction"}
    )
    assert r.status_code == 201
    revs = {x["id"]: detail(c, x)["latest_revision_id"] for x in (a, b)}
    clients = []
    for _ in (a, b):
        cl = new_client(app)
        cl.cookies.update(c.cookies)
        clients.append(cl)
    results: dict[str, int] = {}
    # Hold the serialization lock so both requests are in flight before either can decide.
    with app.state.engine.connect() as blocker:
        tx = blocker.begin()
        blocker.execute(text("select pg_advisory_xact_lock(:k)"), {"k": 0x5351_4B4E_4354_5244})

        def go(cl: Any, item: dict[str, Any]) -> None:
            results[item["id"]] = decide(cl, item, "disclosure", rev=revs[item["id"]]).status_code

        threads = [threading.Thread(target=go, args=(cl, x)) for cl, x in zip(clients, (a, b), strict=True)]
        for t in threads:
            t.start()
        for _ in range(100):
            waiting = blocker.execute(
                text("select count(*) from pg_locks where locktype = 'advisory' and not granted")
            ).scalar_one()
            if waiting >= 2:
                break
            threading.Event().wait(0.05)
        assert waiting >= 2, "both approvals should be waiting on the contradiction lock"
        tx.rollback()
    for t in threads:
        t.join(30)
    assert sorted(results.values()) == [200, 409], results
    statuses = {detail(c, x)["status"] for x in (a, b)}
    assert statuses == {"approved", "draft"}


def test_closeout_suspension_takes_effect_immediately_for_generation(admin_client: Any, db: Session) -> None:
    """A statement retrieved before suspension is refused at the pre-use recheck (generation and
    insertion both recheck right before use)."""
    c = admin_client
    item = external(c)
    qn, _ = live_qn(c)
    principal = Principal(
        person_id=uuid.uuid4(), display_name="t", roles=frozenset({Role.ADMIN}), restricted_access=False
    )
    got = retrieval.for_questionnaire(db, principal, uuid.UUID(qn))
    stmt = got.eligible[0]
    db.rollback()
    assert c.post(f"/api/knowledge/{item['id']}/suspend", json={"reason": "Under review."}).status_code == 200
    again = retrieval.recheck(db, principal, uuid.UUID(qn), [stmt.revision_id])
    assert not isinstance(again[stmt.revision_id], retrieval.EligibleStatement)
    assert retrieval.for_questionnaire(db, principal, uuid.UUID(qn)).eligible == []


def test_closeout_drafts_from_restricted_historical_candidates_default_to_restricted(
    curator_admin: Any, app: Any, db: Session
) -> None:
    from sqp.models import AnswerRestriction

    c = curator_admin
    _ingest_history(c)
    run_normalization(c)
    cand = next(i for i in c.get("/api/history/candidates").json()["items"] if "MFA" in i["statement"])
    # One contributing answer becomes restricted (manual mark).
    mfa = db.scalars(select(AnswerVersion.id).where(AnswerVersion.text.ilike("MFA is enforced%"))).first()
    db.execute(
        update(AnswerRestriction)
        .where(AnswerRestriction.answer_version_id == mfa)
        .values(manual="restricted", restricted=True)
    )
    db.commit()
    r = c.post(f"/api/history/candidates/{cand['id']}/decision", json={"action": "accept", "revision": 0})
    assert r.status_code == 200, r.text
    # Someone with curation but without restricted access cannot draft it.
    curator = client_for(app, c, "c4@example.test", ["compliance"], curation=True)
    r = curator.post("/api/knowledge/from-candidate", json={"proposal_id": cand["id"]})
    assert r.status_code == 403 and r.json()["error"]["code"] == "restricted_sources"
    r = c.post("/api/knowledge/from-candidate", json={"proposal_id": cand["id"]})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["revisions"][0]["disclosure"] == "restricted"
    # The draft is invisible to readers without restricted access.
    viewer = client_for(app, c, "v4@example.test", ["viewer"])
    assert viewer.get(f"/api/knowledge/{d['id']}").status_code == 404


def test_closeout_retrieval_reports_discovery_on_a_realistic_corpus(admin_client: Any, db: Session) -> None:
    """~3,000 approved synthetic statements: discovery is complete (no silent cap), the ranking limit is
    reported when it drops eligible matches, and retrieval stays fast enough for interactive use."""
    import time

    from sqp.models import KnowledgeApproval, Person

    c = admin_client
    admin_id = db.scalar(select(Person.id).where(Person.email == "admin@example.test"))
    topics = ["encryption", "access control", "logging", "backup", "incident response", "vendor review"]
    n = 3000
    items: list[KnowledgeItem] = []
    for k in range(n):
        item = KnowledgeItem(display_id=f"KN-S{k:05d}", status="approved", last_verified_at=func.now())
        db.add(item)
        db.flush()
        rev = KnowledgeRevision(
            item_id=item.id,
            rev=1,
            statement=f"Synthetic control {k}: {topics[k % 6]} is reviewed every {k % 12 + 1} months.",
            assertion_kind="practice",
            applicability="general",
            disclosure="external",
            author_id=admin_id,
        )
        db.add(rev)
        db.flush()
        item.latest_revision_id = rev.id
        item.approved_revision_id = rev.id
        for kind in ("accuracy", "disclosure"):
            db.add(
                KnowledgeApproval(revision_id=rev.id, kind=kind, decision="approved", approver_id=admin_id)
            )
        items.append(item)
    db.commit()
    qn, _ = live_qn(c)
    t0 = time.perf_counter()
    res = retrieve(c, qn, "How often is encryption reviewed?")
    elapsed = time.perf_counter() - t0
    disc = res["discovery"]
    assert disc["complete"] is True
    assert disc["candidates"] >= n // len(topics)  # every encryption statement was discovered
    assert disc["eligible_total"] >= n // len(topics)
    assert disc["ranking_limit_applied"] is True and len(res["eligible"]) == disc["ranking_limit"]
    assert all("encryption" in e["statement"] for e in res["eligible"][:5])
    assert elapsed < 20, f"retrieval took {elapsed:.1f}s"
    # A narrow query is not limited: everything eligible is returned.
    narrow = retrieve(c, qn, "Synthetic control 1234")
    assert any(e["display_id"] == "KN-S01234" for e in narrow["eligible"])


def test_the_views_of_the_library_list_exactly_what_they_count(admin_client: Any) -> None:
    c = admin_client
    ready = external(c, "Backups are kept for 35 days.")
    flagged = external(c, "Access is revoked within a day.")
    mk(c, "Training happens every year.")
    r = revise(c, ready, statement="Backups are kept for 90 days.")
    assert r.status_code in (200, 201), r.text
    r = c.post(f"/api/knowledge/{flagged['id']}/flags", json={"trigger": "manual"})
    assert r.status_code in (200, 201), r.text
    s = c.get("/api/knowledge/summary").json()

    def shown(**params: Any) -> list[str]:
        return sorted(i["statement"] for i in c.get("/api/knowledge", params=params).json()["items"])

    day, week = external(c, "Logs are kept for a day."), external(c, "Logs are kept for a week.")
    r = c.post(
        "/api/knowledge/relations",
        json={"item_a_id": day["id"], "item_b_id": week["id"], "kind": "contradiction"},
    )
    assert r.status_code == 201, r.text
    assert c.get("/api/knowledge/summary").json()["contradicting"] == 2
    assert shown(contradicting=True) == ["Logs are kept for a day.", "Logs are kept for a week."]
    assert detail(c, day)["relations"][0]["item"]["statement"] == "Logs are kept for a week."
    assert c.post(f"/api/knowledge/{day['id']}/suspend", json={"reason": "Wrong."}).status_code == 200
    assert c.get("/api/knowledge/summary").json()["contradicting"] == 0 and shown(contradicting=True) == []

    assert len(shown(awaiting_approval=True)) == s["by_status"]["draft"] + s["pending_revisions"] == 2
    assert shown(flagged=True) == ["Access is revoked within a day."] and s["flagged"] == 1
