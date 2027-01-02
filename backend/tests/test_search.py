"""One search over everything a person may open (X6): found by the words people use, labelled for what it
is, and silent about what this person may not see."""

from __future__ import annotations

from typing import Any

import pytest

from sqp.core.search_terms import parse
from tests.conftest import create_curator, create_login_person, grant, login_ready, new_client
from tests.test_library import COMMIT, PARAPHRASES, PEN_QUARTER, PEN_YEAR, REST, Library, Model
from tests.test_library import lib as lib  # noqa: PLC0414 - fixture
from tests.test_library import settings as settings  # noqa: PLC0414 - fixture
from tests.test_library import three as three  # noqa: PLC0414 - fixture

PASSWORD = "a fine long password 1"  # noqa: S105


def get(c: Any, url: str, **params: Any) -> dict[str, Any]:
    r = c.get(url, params=params)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def other(lib: Library, email: str, role: str, *, curator: bool) -> Any:
    (create_curator if curator else create_login_person)(lib.c, email, [role], PASSWORD)
    c = new_client(lib.app)
    login_ready(c, email, PASSWORD)
    return c


# --- What the words mean ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "also"),
    [
        ("backup retention", ["retained", "kept"]),
        ("MFA", ["multi & factor", "2fa"]),
        ("multi-factor authentication", ["mfa"]),
        ("penetration testing", ["pentest"]),
        ("SOC2", ["soc & (2|'-2')"]),
        ("DPAs", ["data & processing & agreement"]),
    ],
)
def test_a_word_is_also_looked_for_as_its_equivalents(typed: str, also: list[str]) -> None:
    every = parse(typed).every
    assert all(f"({a})" in every for a in also), every


def test_only_what_was_asked_about_has_to_be_there() -> None:
    assert len(parse("How long do you keep your backups?").groups) == 2
    assert parse("the").groups and not parse("   ") and not parse("?!")
    assert parse('"at rest" -backups').literal == '"at rest" -backups'


def test_the_last_word_may_be_unfinished_until_a_space_follows() -> None:
    assert ":*" in parse("encryp").every
    assert ":*" not in parse("encryp ").every and ":*" not in parse("encryp", typing=False).every


def test_nothing_typed_can_change_the_query() -> None:
    for text in ("a' | !b:* & (", "x'); drop table answer_versions;--", "\\ <-> 'q", "💥 <b>"):
        assert set("!<>;\\").isdisjoint(parse(text).every), text


# --- Past answers -------------------------------------------------------------------------------------------


def test_equal_wordings_are_shown_once_with_how_often_they_were_said(three: Library) -> None:
    found = get(three.c, "/api/history/search/grouped", q="pentest")
    assert found["total"] == 2 and found["answers"] == 3 and not found["closest"]
    year, quarter = found["items"]
    assert (year["answer"], year["times"], year["questionnaires"]) == (PEN_YEAR, 2, 2)
    assert (quarter["answer"], quarter["times"]) == (PEN_QUARTER, 1)
    same = get(three.c, "/api/history/search", same_as=year["answer_version_id"])
    assert same["total"] == 2 and {x["answer"] for x in same["items"]} == {PEN_YEAR}
    one = get(three.c, "/api/history/search/grouped", questionnaire=year["questionnaire"])
    assert one["answers"] == len(
        get(three.c, "/api/history/search", questionnaire=year["questionnaire"])["items"]
    )


def test_a_whole_question_finds_the_closest_answers(three: Library) -> None:
    q = "Please describe how frequently an external penetration test of the platform takes place"
    strict = get(three.c, "/api/history/search/grouped", q=q)
    near = get(three.c, "/api/history/search/grouped", q=q, closest=True)
    assert strict["closest"] and near["closest"]
    assert {x["answer"] for x in near["items"]} == {PEN_YEAR, PEN_QUARTER}


def test_the_nearest_answers_are_not_passed_off_as_answers_to_this(three: Library) -> None:
    def asked(q: str) -> tuple[bool, bool]:
        r = get(three.c, "/api/history/search/grouped", q=q, closest=True)
        return bool(r["items"]), r["asked_before"]

    assert asked("Is customer data encrypted at rest?") == (True, True)
    # One word in common, and three that no past answer ever had.
    assert asked("Do you encrypt quantum escrow satellites?") == (True, False)
    assert asked("Do you sponsor a football club?") == (False, False)


def test_a_past_answer_says_which_decision_it_is_part_of(three: Library) -> None:
    three.build(Model(**PARAPHRASES, scope=""))
    for x in get(three.c, "/api/history/search/grouped", q="penetration test")["items"]:
        assert x["decision"]["category"] == "conflict" and x["decision"]["status"] == "open"


# --- Everything at once ---------------------------------------------------------------------------------


def test_one_search_covers_statements_past_answers_questions_and_decisions(three: Library) -> None:
    three.build(Model(**PARAPHRASES, scope=""))
    c = three.c
    r = c.post(
        "/api/knowledge",
        json={
            "statement": "An external firm runs a pentest each year.",
            "disclosure": "external",
            "applicability": "general",
        },
    )
    assert r.status_code == 201, r.text
    r = c.post("/api/questionnaires", json={"title": "Penetration review", "customer_name": "Initech"})
    assert r.status_code == 201, r.text
    qn = r.json()
    r = c.post(
        f"/api/questionnaires/{qn['id']}/questions",
        json={"text": "Do you run penetration tests?"},
    )
    assert r.status_code == 201, r.text

    found = get(c, "/api/search", q="penetration tests")
    [s] = found["statements"]["items"]
    assert s["status"] == "draft" and not s["readiness"]["ready"]  # found, and never mistaken for approved
    assert found["past"]["answers"] == 3 and found["past"]["unverified"]
    assert [d["category"] for d in found["decisions"]["items"]] == ["conflict"]
    [q] = found["questions"]["items"]
    assert (q["text"], q["questionnaire_id"]) == ("Do you run penetration tests?", qn["id"])
    assert [x["title"] for x in get(c, "/api/search", q="initech")["questionnaires"]["items"]] == [
        "Penetration review"
    ]
    assert set(get(c, "/api/search", q="  ")) == {"q", "duration_ms"}


def test_a_section_without_the_right_to_it_is_absent(three: Library) -> None:
    three.build(Model(**PARAPHRASES, scope=""))
    title = get(three.c, "/api/history/search/grouped", q="pentest")["items"][0]["questionnaire_title"]
    viewer = other(three, "viewer@example.test", "viewer", curator=False)
    found = get(viewer, "/api/search", q="pentest")
    assert "past" not in found and "decisions" not in found and found["statements"]["total"] == 0
    # Not even the name of an imported questionnaire.
    assert get(viewer, "/api/search", q=title)["questionnaires"]["total"] == 0
    sme = other(three, "sme@example.test", "sme", curator=False)
    assert set(get(sme, "/api/search", q="pentest")) == {"q", "duration_ms"}
    assert sme.get("/api/history/search/grouped?q=pentest").status_code == 403


def test_restricted_answers_leave_no_trace_for_people_without_access(three: Library) -> None:
    three.add("commitment.csv", COMMIT)
    three.build(Model(**PARAPHRASES, scope=""))
    grant(three.c, restricted=True)
    o = other(three, "approver@example.test", "approver", curator=True)
    words = COMMIT.split()[-3:]
    mine = get(three.c, "/api/search", q=" ".join(words))
    assert mine["past"]["total"] == 1 and mine["past"]["items"][0]["restricted"]
    for q in (" ".join(words), COMMIT, *(w for w in words)):
        for near in (False, True):
            theirs = get(o, "/api/history/search/grouped", q=q, closest=near)
            assert all(x["answer"] != COMMIT and not x["restricted"] for x in theirs["items"])
        assert all(
            s["text"] for d in get(o, "/api/search", q=q)["decisions"]["items"] for s in d["statements"]
        )
    hist = mine["past"]["items"][0]["hist_id"]
    assert get(three.c, "/api/history/search/grouped", q=hist)["total"] == 1
    assert get(o, "/api/history/search/grouped", q=hist)["total"] == 0
    same = mine["past"]["items"][0]["answer_version_id"]
    assert get(o, "/api/history/search", same_as=same)["total"] == 0
    assert get(three.c, "/api/search", q=REST)["past"]["total"] >= 1


def test_restricting_a_result_restricts_every_answer_it_stands_for(three: Library) -> None:
    o = other(three, "approver@example.test", "approver", curator=True)
    url = "/api/history/search/grouped"
    hit = get(o, url, q="annually")["items"][0]
    assert hit["times"] == 2
    mark = f"/api/history/answers/{hit['answer_version_id']}/restriction"
    assert o.post(mark, json={"reason": "promised to one customer", "same_wording": True}).status_code == 200
    assert get(o, url, q="annually")["total"] == 0
    grant(three.c, restricted=True)
    assert get(three.c, url, q="annually")["items"][0]["restricted"]
    body = {"reason": "said to everyone", "same_wording": True}
    assert three.c.request("DELETE", mark, json=body).status_code == 200
    again = get(o, url, q="annually")["items"][0]
    assert (again["times"], again["restricted"]) == (2, False)
