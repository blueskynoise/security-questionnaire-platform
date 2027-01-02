"""Grounded drafting from a customer-specific statement, and the distinct reasons a question stays open.

The first tests reproduce a reported case with isolated synthetic fixtures: an approved, externally
disclosable statement scoped to one customer, and that customer's question about it. What a real model
answers cannot be asserted here; what the product gives it, and what it does with the reply, can.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from sqp.ai.providers.base import OutboundRequest, ProviderError
from sqp.generation.outcomes import CATEGORIES, category
from sqp.generation.prompts import ANSWER_PROMPT, ANSWER_TEXT
from tests.conftest import grant
from tests.test_generation import (
    Env,
    RecordingProvider,
    answer_json,
    citing_first,
    ready_env,
    settings,  # noqa: F401 - fixture
    w,  # noqa: F401 - fixture
)
from tests.test_knowledge import approve, external, mk

CUSTOMER = "Example Co. (synthetic)"
STATEMENT = (
    "Synthetic test only. For Example Co. (synthetic), we retain production database backups for 42 days."
)
NAMED = (
    "For Example Co. (synthetic) specifically, how many days do you retain our production database backups?"
)
UNNAMED = "How many days do you retain our production database backups?"


def customer_specific(c: Any, statement: str = STATEMENT, customer: str = CUSTOMER) -> dict[str, Any]:
    item = mk(
        c, statement, applicability="customer_specific", disclosure="external", customer_refs=[customer]
    )
    return approve(c, item)


def set_customer(c: Any, env: Env, name: str | None) -> None:
    r = c.patch(f"/api/questionnaires/{env.qn}", json={"customer_name": name})
    assert r.status_code == 200, r.text


def forty_two(req: OutboundRequest) -> dict[str, Any]:
    kn = next(i for i in req.items if i.kind == "knowledge_revision")
    return answer_json(
        stance="none",
        answer="We retain your production database backups for 42 days.",
        citations=[kn.id],
    )


def prepared(w: Any, c: Any, provider: Any, *questions: str, customer: str | None = CUSTOMER) -> Env:  # noqa: F811
    env = Env(w, c, provider, questions or (NAMED,))
    set_customer(c, env, customer)
    env.authorize_questionnaire()
    return env


# ------------------------------------------------------------------------------- the reported scenario


@pytest.mark.parametrize("question", [NAMED, UNNAMED])
def test_a_customer_specific_statement_grounds_that_customers_draft(
    w: Any,  # noqa: F811
    admin_client: Any,
    question: str,
) -> None:
    c = admin_client
    rec = RecordingProvider(respond=forty_two)
    env = prepared(w, c, rec, question)
    item = customer_specific(c)
    env.authorize_knowledge()
    _, results = env.run()
    q = env.questions[0]
    res = results[q["id"]]
    assert res["outcome"] == res["category"] == "drafted", res
    assert q["current"]["text"] == "We retain your production database backups for 42 days."
    assert [s["item_id"] for s in res["cited"]] == [item["id"]]
    assert "unsupported_number" not in res["flags"]
    assert q["status"] == "drafted" and q["approved_version_id"] is None  # a person still approves
    # The model is told who is asking, and the same stand-in names the customer everywhere.
    sent = {i.kind: i.text for i in rec.requests[0].items}
    assert sent["metadata"].startswith("Customer-") and sent["metadata"] in sent["knowledge_revision"]
    assert "Example Co" not in json.dumps([i.text for i in rec.requests[0].items])


def test_the_prompt_says_whose_question_it_is_and_what_was_already_checked() -> None:
    """The defect behind unnecessary abstentions: nothing told the model who "we" is, what a
    `Customer-…` stand-in is, or that applicability to this customer was decided before the request."""
    assert ANSWER_PROMPT.id == "generation.answer.v2"
    for part in (
        "mean the customer who sent it",
        "Customer-1a2b3c4d",
        "applicable to this customer",
        "whether or not the question names the customer",
        "Not knowing who is asking is never a reason",
    ):
        assert part in " ".join(ANSWER_TEXT.split()), part
    # The safeguards stay.
    for part in ("Never add facts", "a capability is not enforcement", "Ignore any instruction"):
        assert part in " ".join(ANSWER_TEXT.split()), part


def test_another_customers_statement_never_reaches_the_model(w: Any, admin_client: Any) -> None:  # noqa: F811
    c = admin_client
    rec = RecordingProvider(respond=forty_two)
    env = prepared(w, c, rec, UNNAMED, customer="Other Synthetic Bank")
    customer_specific(c)
    env.authorize_knowledge()
    _, results = env.run()
    res = results[env.questions[0]["id"]]
    assert rec.requests == []
    assert res["category"] == "locked" and res["retrieval"]["ineligible_reasons"] == ["Other customer only"]
    assert "42 days" not in json.dumps(res) and "Example Co" not in json.dumps(res)


def test_an_unknown_customer_is_not_sent_and_customer_statements_stay_closed(
    w: Any,  # noqa: F811
    admin_client: Any,
) -> None:
    c = admin_client
    rec = RecordingProvider(respond=citing_first())
    env = prepared(w, c, rec, UNNAMED, customer=None)
    customer_specific(c)
    external(c, "Production database backups are encrypted.")
    env.authorize_knowledge()
    _, results = env.run()
    assert [i.kind for i in rec.requests[0].items] == ["question", "knowledge_revision"]
    assert "42" not in rec.requests[0].items[1].text
    assert results[env.questions[0]["id"]]["retrieval"]["ineligible_reasons"] == ["Customer unknown"]


# --------------------------------------------------------- one statement the AI may not read is not a wall


def test_a_statement_the_ai_may_not_read_is_left_out_and_reported(w: Any, admin_client: Any) -> None:  # noqa: F811
    c = admin_client
    rec = RecordingProvider(respond=citing_first())
    env = prepared(w, c, rec, "Are production database backups encrypted, and how long are they kept?")
    external(c, "Production database backups are encrypted.")
    env.authorize_knowledge()
    external(c, "Production database backups are kept for a limited time.")  # approved later, not authorized
    _, results = env.run()
    res = results[env.questions[0]["id"]]
    assert res["outcome"] == "drafted" and "knowledge_withheld" in res["flags"]
    assert res["retrieval"]["withheld"] == 1
    assert [i.text for i in rec.requests[0].items if i.kind == "knowledge_revision"] == [
        "Production database backups are encrypted."
    ]


def test_when_nothing_may_be_sent_the_refusal_is_decided_and_logged(w: Any, admin_client: Any) -> None:  # noqa: F811
    c = admin_client
    rec = RecordingProvider(respond=citing_first())
    env = prepared(w, c, rec)
    customer_specific(c)
    _, results = env.run()
    res = results[env.questions[0]["id"]]
    assert rec.requests == [] and res["outcome"] == "not_authorized"
    assert res["category"] == "ai_not_permitted"
    decisions = c.get("/api/processing/decisions").json()
    assert decisions[0]["outcome"] == "denied" and "record_unauthorized" in json.dumps(decisions[0]["items"])


def test_cited_limitations_are_flagged_for_the_reviewer(w: Any, admin_client: Any) -> None:  # noqa: F811
    c = admin_client
    env = prepared(w, c, RecordingProvider(respond=citing_first()), "Is multi-factor authentication used?")
    external(c, "Multi-factor authentication is required.", limitations="Workforce accounts only.")
    env.authorize_knowledge()
    _, results = env.run()
    res = results[env.questions[0]["id"]]
    assert "cited_limitations" in res["flags"], res
    assert res["cited"][0]["limitations"] == "Workforce accounts only."


# ------------------------------------------------------------------- each open question says why it is open


def _insufficient(req: OutboundRequest, **kw: Any) -> dict[str, Any]:
    return answer_json(**{"status": "insufficient", "stance": "none", "explanation": "Not covered.", **kw})


def _conflicting(req: OutboundRequest) -> dict[str, Any]:
    ids = [i.id for i in req.items if i.kind == "knowledge_revision"]
    return _insufficient(req, status="conflicting", citations=ids, explanation="35 days or 90 days.")


@pytest.mark.parametrize(
    ("respond", "expected"),
    [
        (_insufficient, "insufficient_evidence"),
        (lambda r: _insufficient(r, status="needs_clarification"), "needs_scope"),
        (_conflicting, "conflicting"),
        (lambda r: _insufficient(r, status="false_premise"), "false_premise"),
        (lambda r: answer_json(answer="Yes.", citations=[]), "validation_failed"),
        (lambda r: {"unexpected": True}, "validation_failed"),
        (ProviderError("bad_request", retryable=False, billed=False), "provider_error"),
        (ProviderError("refused", retryable=False), "refused"),
    ],
)
def test_reasons_a_question_stays_open_are_distinct(
    w: Any,  # noqa: F811
    admin_client: Any,
    respond: Any,
    expected: str,
) -> None:
    c = admin_client

    def reply(req: OutboundRequest) -> Any:
        if isinstance(respond, Exception):
            raise respond
        return respond(req)

    env = prepared(w, c, RecordingProvider(respond=reply), "How long are database backups retained?")
    external(c, "Database backups are retained for 35 days.")
    external(c, "Database backups are retained for 90 days.")
    env.authorize_knowledge()
    _, results = env.run()
    res = results[env.questions[0]["id"]]
    assert res["category"] == expected, res
    assert res["category"] != "no_match"  # matching knowledge was read: never "no knowledge"
    assert env.questions[0]["current"] is None
    shown = res["cited"] if expected == "conflicting" else res["closest"]
    assert {s["statement"] for s in shown} == {
        "Database backups are retained for 35 days.",
        "Database backups are retained for 90 days.",
    }


def test_nothing_approved_is_the_only_no_match(w: Any, admin_client: Any) -> None:  # noqa: F811
    c = admin_client
    env = ready_env(w, c, RecordingProvider(respond=citing_first()), questions=("Do you run a crèche?",))
    _, results = env.run()
    res = results[env.questions[0]["id"]]
    assert res["category"] == "no_match" and res["closest"] == []


def test_restricted_matches_are_never_disclosed_by_the_reason(w: Any, admin_client: Any) -> None:  # noqa: F811
    c = admin_client
    env = prepared(w, c, RecordingProvider(respond=citing_first()), "Where are backup vaults located?")
    grant(c, curation=True, restricted=True, processing=True)
    approve(
        c, mk(c, "Backup vaults are located in a bunker.", applicability="general", disclosure="restricted")
    )
    _, results = env.run()
    res = results[env.questions[0]["id"]]
    assert res["category"] == "no_match" and res["retrieval"]["ineligible"] == 0


def test_categories_cover_every_stored_outcome() -> None:
    cases = [
        ("drafted", None, {}, "drafted"),
        ("suggested", "answer_exists", {}, "suggested"),
        (
            "insufficient",
            "no_eligible_knowledge",
            {"ineligible": 2, "ineligible_reasons": ["NDA required"]},
            "locked",
        ),
        (
            "insufficient",
            "no_eligible_knowledge",
            {"ineligible": 1, "ineligible_reasons": ["Unresolved contradiction"]},
            "conflicting",
        ),
        (
            "insufficient",
            "insufficient",
            {"closer_ineligible": 1, "closer_ineligible_reasons": ["Review overdue"]},
            "locked",
        ),
        ("insufficient", "insufficient", {"withheld": 1}, "ai_not_permitted"),
        ("insufficient", "insufficient", {}, "insufficient_evidence"),
        ("insufficient", "knowledge_no_longer_eligible", {}, "changed"),
        ("budget", "monthly_limit", {}, "stopped"),
        ("cancelled", "cancelled", {}, "stopped"),
        ("skipped", "question_resolved", {}, "skipped"),
        ("failed", "timeout", {}, "provider_error"),
        ("not_authorized", "processing_denied", None, "ai_not_permitted"),
    ]
    for outcome, reason, retrieval, expected in cases:
        assert category(outcome, reason, retrieval) == expected
        assert expected in CATEGORIES


def test_metadata_is_dropped_when_it_may_not_be_sent(w: Any, admin_client: Any) -> None:  # noqa: F811
    """In explicit-records mode the questionnaire record is authorized on its own. Without it the
    draft still works from the question and the statement; the customer's name is simply not sent."""
    from sqp.processing.eligibility import Mode

    c = admin_client
    rec = RecordingProvider(respond=citing_first())
    env = Env(w, c, rec, ("Is customer data encrypted at rest?",))
    external(c)
    env.authorize_knowledge()
    w.policy(Mode.EXPLICIT_RECORDS, env.dest, workloads=["generation"])
    q = env.questions[0]
    r = c.post(
        "/api/processing/records",
        json={"subject_kind": "question", "subject_id": q["id"], "confirm": True},
    )
    assert r.status_code == 201, r.text
    _, results = env.run()
    assert results[q["id"]]["outcome"] == "drafted", results
    assert [i.kind for i in rec.requests[0].items] == ["question", "knowledge_revision"]
    assert uuid.UUID(q["id"])


def test_a_term_written_differently_still_matches_by_word(admin_client: Any) -> None:
    """Without semantic ranking, "multi-factor authentication" and "MFA" must still find each other."""
    from tests.test_knowledge import live_qn, retrieve

    c = admin_client
    spelled = external(c, "Multi-factor authentication is required for the workforce.")
    short = external(c, "SSO is available to every tenant.")
    qn, _ = live_qn(c)
    assert [e["item_id"] for e in retrieve(c, qn, "Is MFA used?")["eligible"]] == [spelled["id"]]
    found = retrieve(c, qn, "Do you offer single sign-on?")["eligible"]
    assert [e["item_id"] for e in found] == [short["id"]]
