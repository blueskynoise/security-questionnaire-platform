"""Arranging wordings into topics: what counts as the same claim, and what a model may not change."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from sqp.normalization import topics
from sqp.normalization.features import extract
from sqp.normalization.text import digest


def w(text: str, question: str = "What is your practice?", weight: int = 1) -> topics.Wording:
    return topics.Wording(digest(text), text, question, extract(text), weight)


def reply(text: str, *numbers: int, **kw: Any) -> dict[str, Any]:
    s = {"text": text, "from": list(numbers), "scope": "", "time": "current", "share": "anyone", "check": ""}
    topic = {"question": "Q?", "area": "access", "relation": "single", "decide": ""}
    return {"topics": [{**topic, "statements": [{**s, **kw}]}], "set_aside": []}


def judged(text: str, *sources: str, **kw: Any) -> tuple[list[str], dict[str, int]]:
    ws = [w(s) for s in sources]
    j = topics.check(reply(text, *range(1, len(ws) + 1), **kw), ws, {n + 1: n for n in range(len(ws))})
    assert j is not None
    return [s.text for t in j.topics for s in t.statements], dict(j.corrections)


@pytest.mark.parametrize(
    ("a", "b", "differ"),
    [
        ("Backups are kept for 90 days.", "Backups are kept for three months.", True),
        ("Backups are kept for 35 days.", "Backups are kept for 90 days.", True),
        ("Logs are kept for one year.", "Logs are kept for 12 months.", False),
        ("Logs are kept for 365 days.", "Logs are kept for one year.", False),
        ("Access is reviewed every quarter.", "Access is reviewed every year.", True),
        ("Access is reviewed once a year.", "Access is reviewed annually.", False),
        ("Data is encrypted with AES-256.", "Data is encrypted with AES-128.", True),
        ("We hold a SOC 2 Type I report.", "We hold a SOC 2 Type II report.", True),
        ("We sell customer data.", "We do not sell customer data.", True),
        ("Staff complete training each year.", "All staff finish training annually.", False),
    ],
)
def test_when_two_sentences_disagree(a: str, b: str, differ: bool) -> None:
    assert topics.disagree(w(a), w(b)) is differ
    assert topics.disagree(w(b), w(a)) is differ


@pytest.mark.parametrize(
    ("text", "sources", "why"),
    [
        ("We keep backups for 90 days.", ["Backups are kept for three months."], "new_number"),
        ("We do not sell customer data.", ["We sell customer data."], "contradicts_source"),
        ("We enforce MFA for employees.", ["MFA is available to employees."], "stronger"),
        ("Every office has badge access.", ["The Berlin office has badge access."], "broader"),
        ("We notify Customer-1a2b3c4d first.", ["We notify Fictional Bank first."], "customer"),
    ],
)
def test_wording_that_goes_beyond_its_sources_is_replaced(text: str, sources: list[str], why: str) -> None:
    texts, corrections = judged(text, *sources)
    assert texts == sources and corrections == {f"wording_{why}": 1}


def test_a_clearer_wording_is_kept() -> None:
    said = ["MFA is enforced for all employees.", "All employees have MFA enforced on their accounts."]
    texts, corrections = judged("We enforce MFA for all employees.", *said)
    assert texts == ["We enforce MFA for all employees."] and corrections == {}


def test_a_merge_of_sentences_that_disagree_is_undone() -> None:
    texts, corrections = judged(
        "We keep backups for 35 days.", "Backups are kept for 35 days.", "Backups are kept for 90 days."
    )
    assert sorted(texts) == ["Backups are kept for 90 days.", "We keep backups for 35 days."]
    assert corrections["merge_undone"] == 1


def test_a_note_naming_a_stand_in_is_dropped() -> None:
    ws = [w("Backups are kept for 35 days.")]
    j = topics.check(
        reply("We keep backups for 35 days.", 1, scope="Customer-1a2b3c4d", check="Ask Customer-1a2b3c4d"),
        ws,
        {1: 0},
    )
    assert j is not None
    (s,) = j.topics[0].statements
    assert (s.scope, s.check) == ("", "")


def test_sentences_the_model_left_out_or_invented_are_handled() -> None:
    ws = [w("Backups are kept for 35 days."), w("Offices have badge access.")]
    j = topics.check(reply("We keep backups for 35 days.", 1, 9), ws, {1: 0, 2: 1})
    assert j is not None
    assert {i for t in j.topics for s in t.statements for i in s.members} == {0, 1}
    assert j.corrections["left_out"] == 1 and j.corrections["unknown_item"] == 1


def test_a_group_makes_the_same_request_in_any_order() -> None:
    ws = [w(f"Practice number {n} applies.", f"Question {n % 2}?") for n in range(6)]
    a = [text for _, _, text in topics.layout(ws, [0, 1, 2, 3, 4, 5])]
    assert a == [text for _, _, text in topics.layout(ws, [5, 3, 1, 4, 2, 0])]


def _spread(groups: int, each: int) -> topics.Vectors:
    rng = np.random.default_rng(7)
    centres = rng.normal(size=(groups, 24))
    return topics.unit(
        np.concatenate([c + 0.25 * rng.normal(size=(each, 24)) for c in centres]).astype(np.float32)
    )


def test_a_new_wording_changes_only_the_group_it_belongs_to() -> None:
    v = _spread(6, 20)
    keys = [str(n) for n in range(len(v))]
    new = [5, 105]  # one in the first subject, one in the last
    old = [i for i in range(len(v)) if i not in new]
    before = topics.blocks(v[old], [keys[i] for i in old])
    named = [[keys[old[i]] for i in b] for b in before]
    after = [[keys[i] for i in b] for b in topics.blocks(v, keys, named)]
    assert sorted(k for b in after for k in b) == sorted(keys)
    changed = [b for b in after if sorted(b) not in [sorted(x) for x in named]]
    assert 1 <= len(changed) <= 2
    for n in new:
        home = next(b for b in after if keys[n] in b)
        assert len([k for k in home if int(k) // 20 == n // 20]) > 1  # beside its relatives


def test_a_small_history_is_always_read_whole() -> None:
    v = _spread(3, 5)
    keys = [str(n) for n in range(15)]
    assert topics.blocks(v, keys, [keys[:5], keys[5:10]]) == [list(range(15))]


def test_without_a_model_only_what_is_alike_is_put_together() -> None:
    ws = [
        w("Backups are kept for 35 days."),
        w("Backups are kept for 90 days."),
        w("Offices have badge access.", "How are your offices protected?"),
    ]
    found = topics.by_rules(ws)
    sizes = sorted(len(t.statements) for t in found)
    assert sizes == [1, 2]
    assert next(t for t in found if len(t.statements) == 2).relation == "conflict"


def test_without_a_model_different_answers_to_one_question_are_one_decision() -> None:
    ws = [
        w("All laptops use full-disk encryption."),
        w("Nobody can sign in without a hardware key."),
        w("we ask for a badge at the door."),
    ]
    [t] = topics.by_rules(ws)
    # Nothing is known about how they relate, so none of them is called a conflict, and none is merged.
    assert t.relation == "question" and [len(s.members) for s in t.statements] == [1, 1, 1]
    assert "We ask for a badge at the door." in {s.text for s in t.statements}
    many = topics.by_rules([w(f"{x} is reviewed by the {x} team.") for x in "ABCDEFGHIJKLMNOPQRST"])
    assert all(len(t.statements) <= topics.MAX_TOGETHER or t.relation != "question" for t in many)
