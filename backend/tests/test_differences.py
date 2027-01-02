"""Claims that differ in product, applicability, time, population or strength stay apart.

The model proposes what to merge. These are merges it must not get through, one list per kind of
difference, and the harmless ones that must still go through. The first seven are reworded versions of the
merges that went wrong in the held-out evaluation (docs/evidence/X9-final-review.md)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from sqp.normalization import engine, topics
from sqp.normalization.engine import Config, Record

NAMES = frozenset({"atlas", "beacon"})


def checked(
    said: list[str], text: str, choice: str | None = None, **more: Any
) -> tuple[list[Any], dict[str, int]]:
    """What is left of a model's reply that puts all of `said` into one statement worded as `text`."""
    records = [
        Record(
            id=f"r{i}",
            questionnaire=f"r{i}",
            question="Is customer data encrypted at rest?" if choice else "Tell us about it?",
            answer=answer,
            choice=choice,
            answered_on=date(2025, 1, 1),
            customer=f"r{i}",
            location="x",
        )
        for i, answer in enumerate(said)
    ]
    result = engine.run(records, Config(mode="exact"))
    wordings, _ = topics.from_result(result, {r.id: r.question for r in records}, frozenset())
    numbers = {n: n - 1 for n in range(1, len(wordings) + 1)}
    statement = {"text": text, "from": list(numbers), **more}
    reply = {"topics": [{"question": "Q", "statements": [statement]}], "set_aside": []}
    out = topics.check(reply, wordings, numbers, NAMES)
    assert out is not None
    return [s for t in out.topics for s in t.statements], dict(out.corrections)


def apart(a: str, b: str, text: str | None = None) -> bool:
    return len(checked([a, b], text or b)[0]) == 2


def noted(a: str, b: str, text: str | None = None) -> bool:
    """Merged, and the reviewer is told what the sources do not agree on."""
    statements, _ = checked([a, b], text or b)
    return len(statements) == 1 and bool(statements[0].differs)


# --- the seven, in other words --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # Concealed contradictions: who staffs the monitoring, and what a product-only claim covers.
        (
            "Our own staff monitor security alerts around the clock.",
            "A third party monitors security alerts around the clock.",
        ),
        ("Only Atlas logs are kept for one year.", "Logs are kept for one year."),
        # The weaker of two obligations.
        (
            "Customers may require a second factor at sign-in.",
            "A second factor is required at every sign-in.",
        ),
        (
            "Security logs are kept for one year.",
            "Security logs are kept for one year, three months of it online.",
        ),
        # Another party does it.
        ("Customers enforce MFA in their own identity provider.", "We enforce MFA for every user."),
        # A report anyone may have, and one that needs an agreement.
        ("Our SOC 2 report is shared under NDA.", "Our SOC 2 report is public."),
        # Another length of time.
        ("Security logs are kept for 365 days.", "Security logs are kept for 90 days."),
    ],
)
def test_the_merges_that_went_wrong_are_kept_apart_or_shown(a: str, b: str) -> None:
    assert apart(a, b) or noted(a, b)


# --- by kind of difference ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # product
        ("Atlas data is encrypted at rest.", "Beacon data is encrypted at rest."),
        ("Atlas supports single sign-on.", "All our products support single sign-on."),
        # applicability
        ("Devices are encrypted, except those in the warehouse.", "Devices are encrypted."),
        ("Most laptops are encrypted.", "All laptops are encrypted."),
        # time
        ("Backups are kept for 30 days.", "Backups are kept for 90 days."),
        ("We plan to enforce MFA for contractors.", "MFA is enforced for contractors."),
        ("Until 2023 we used a third party for log storage.", "We use a third party for log storage."),
        ("Our last penetration test was in March 2022.", "Our last penetration test was in March 2025."),
        ("We no longer support TLS 1.0.", "We support TLS 1.0."),
        # population
        ("Contractors complete security training.", "Employees complete security training."),
        ("MFA is enforced for administrators.", "MFA is enforced for all users."),
        ("Three reviewers approve each change.", "Two reviewers approve each change."),
        # strength of the obligation
        ("MFA can be enabled by customers.", "MFA is enforced for all customers."),
        ("Changes should be reviewed by a second person.", "Changes must be reviewed by a second person."),
        ("We aim to fix critical findings in 7 days.", "Critical findings are fixed in 7 days."),
        ("Passwords are recommended to be long.", "Passwords are required to be long."),
        # contradiction
        ("We never store card numbers.", "We store card numbers in an encrypted vault."),
        ("Support staff cannot read customer data.", "Support staff can read customer data."),
    ],
)
def test_different_claims_stay_apart_whichever_a_model_prefers(a: str, b: str) -> None:
    assert apart(a, b, a) and apart(a, b, b) and apart(b, a, b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("In Atlas, backups run every day.", "Backups run every day."),
        ("Only customers on the enterprise plan get audit logs.", "Customers get audit logs."),
        ("Engineers have access to production.", "All employees have access to production."),
        ("Employees and contractors complete security training.", "Employees complete security training."),
        ("We notify customers within 72 hours on request.", "We notify customers within 72 hours."),
    ],
)
def test_what_only_one_past_answer_says_is_shown_when_they_are_merged(a: str, b: str) -> None:
    assert apart(a, b, a) or noted(a, b, a)
    assert apart(a, b, b) or noted(a, b, b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (
            "Customer data is encrypted at rest with AES-256.",
            "We encrypt customer data at rest using AES-256.",
        ),
        ("Logs are kept for one year.", "We keep logs for 12 months."),
        (
            "An independent firm tests our systems every year.",
            "Every year, an independent firm tests our systems.",
        ),
        ("All employees complete training annually.", "Training is completed every year by all employees."),
        (
            "Access is revoked within 24 hours of termination.",
            "When someone leaves, access is revoked in 24 hours.",
        ),
        ("We review access every quarter.", "Access is reviewed quarterly."),
        ("Two people approve each change.", "Each change is approved by two people."),
    ],
)
def test_the_same_claim_in_other_words_is_one_statement(a: str, b: str) -> None:
    assert not apart(a, b) and not noted(a, b)


# --- the text a model writes ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "text"),
    [
        (["We plan to encrypt all backups by the end of the year."], "All backups are encrypted."),
        (
            ["All laptops are encrypted except those used by the warehouse team."],
            "All laptops are encrypted.",
        ),
        (["Most laptops are encrypted."], "Laptops are encrypted."),
        (["Until 2023 we used a third party for log storage."], "We use a third party for log storage."),
        (["Atlas data is encrypted.", "Beacon data is encrypted."], "Data is encrypted at rest."),
    ],
)
def test_a_statement_says_no_more_than_its_sources(said: list[str], text: str) -> None:
    statements, corrections = checked(said, text, time="current")
    assert corrections and text not in [s.text for s in statements]


@pytest.mark.parametrize(
    "text", ["We encrypt customer data at rest.", "Data is not encrypted on 3 systems.", ""]
)
def test_a_rejected_wording_for_a_no_does_not_fall_back_to_yes(text: str) -> None:
    statements, _ = checked([""], text, choice="No")
    assert [s.text for s in statements] != ["Customer data encrypted at rest"]


def test_a_disagreement_is_called_one_whatever_the_model_says() -> None:
    said = ["Backups are kept for 30 days.", "Backups are kept for 90 days."]
    _, corrections = checked(said, said[0])
    assert corrections["relation_conflict"] == 1
    assert topics.clash(*said) and not topics.clash("Atlas is encrypted.", "Beacon is not encrypted.", NAMES)
