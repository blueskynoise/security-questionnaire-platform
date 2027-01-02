"""Deciding topics (X5): one screen, three separate judgements, and a way back.

Settling a topic may draft, confirm accuracy and allow sharing in one request. Each must still be its own
record with its own permission, nothing undecided may slip into the library, and undoing must restore
exactly what was there."""

from __future__ import annotations

import threading
import uuid
from collections import Counter
from typing import Any

import pytest
from psycopg.errors import DeadlockDetected
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from sqp.history import topics
from sqp.library.review import _limit
from sqp.models import (
    AnswerRestriction,
    AnswerVersion,
    Event,
    KnowledgeApproval,
    KnowledgeItem,
    KnowledgeRelation,
    LibraryTopic,
    Proposal,
    ProposalSource,
)
from tests.conftest import create_curator, login_ready, new_client
from tests.m3_helpers import add_file, confirm_waiting, csv_bytes, drain, new_batch, report
from tests.test_knowledge import set_settings
from tests.test_library import (
    COMMIT,
    MFA,
    MFA_2,
    PARAPHRASES,
    PEN_QUARTER,
    PEN_YEAR,
    REST,
    Library,
    Model,
)
from tests.test_library import lib as lib  # noqa: PLC0414 - fixture
from tests.test_library import settings as settings  # noqa: PLC0414 - fixture
from tests.test_library import three as three  # noqa: PLC0414 - fixture

ANYONE = {"applicability": "general", "disclosure": "external"}


class Review:
    def __init__(self, lib: Library, c: Any = None) -> None:
        self.lib, self.c = lib, c or lib.c

    def rows(self, **params: Any) -> dict[str, Any]:
        r = self.c.get("/api/history/topics", params=params)
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]

    def open(self, topic_id: str) -> dict[str, Any]:
        r = self.c.get(f"/api/history/topics/{topic_id}")
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]

    def about(self, text: str) -> dict[str, Any]:
        for view in ("open", "waiting", "deferred", "settled", "kept_out"):
            for row in self.rows(view=view)["items"]:
                if any(s["text"] == text for s in row["statements"]):
                    return self.open(row["id"])
        raise AssertionError(f"no topic says {text!r}")

    def choice(self, s: dict[str, Any], action: str = "use", **more: Any) -> dict[str, Any]:
        out: dict[str, Any] = {"id": s["id"], "revision": s["revision"], "action": action}
        if action == "use":
            fields = {k: more.pop(k) for k in list(more) if k not in ("accurate", "shareable")}
            out["statement"] = {"statement": s["text"], **ANYONE, **fields}
        return out | more

    def settle(self, t: dict[str, Any], *choices: dict[str, Any], **more: Any) -> Any:
        body = {"revision": t["revision"], "choices": list(choices), **more}
        return self.c.post(f"/api/history/topics/{t['id']}/settle", json=body)

    def post(self, t: dict[str, Any], what: str, **body: Any) -> Any:
        return self.c.post(f"/api/history/topics/{t['id']}/{what}", json={"revision": t["revision"], **body})

    def bulk(self, seen: list[dict[str, Any]], action: str) -> dict[str, Any]:
        topics = [{"id": x["id"], "revision": x["revision"]} for x in seen]
        r = self.c.post("/api/history/topics/bulk", json={"topics": topics, "action": action})
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]

    def item(self, item_id: str) -> dict[str, Any]:
        return self.c.get(f"/api/knowledge/{item_id}").json()  # type: ignore[no-any-return]


def error(r: Any) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


def signed_in(lib: Library, email: str, role: str) -> Any:
    password = "a fine long password 1"
    create_curator(lib.c, email, [role], password)
    c = new_client(lib.app)
    login_ready(c, email, password)
    return c


@pytest.fixture
def rv(three: Library) -> Review:
    three.build(Model(**PARAPHRASES, scope=""))
    return Review(three)


# --- Seeing what there is to decide ---------------------------------------------------------------------


def test_the_queue_lists_every_decision_and_its_size(rv: Review) -> None:
    page = rv.rows()
    assert page["total"] == 3 == len(page["items"])
    assert page["counts"]["views"]["open"] == 3 and page["counts"]["categories"]["conflict"] == 1
    first = page["items"][0]
    assert first["category"] == "conflict"  # disagreement comes before routine confirmation
    assert {s["text"] for s in first["statements"]} == {PEN_YEAR, PEN_QUARTER}
    one_by_one = [rv.rows(limit=1, offset=n)["items"][0]["id"] for n in range(3)]
    assert one_by_one == [x["id"] for x in page["items"]]
    assert [x["id"] for x in rv.rows(category="conflict")["items"]] == [first["id"]]


def test_the_queue_can_be_searched_by_what_a_statement_says(rv: Review) -> None:
    assert [len(rv.rows(q=q)["items"]) for q in ("quarterly", "AES-256", "encrypted rest", "100%")] == [
        1,
        1,
        1,
        0,
    ]


def test_a_decision_shows_the_evidence_for_each_side(rv: Review) -> None:
    t = rv.about(PEN_QUARTER)
    assert t["decide"] == "Which of these is right?" and t["can"]["decide"]
    year, quarter = sorted(t["statements"], key=lambda s: -s["questionnaires"])
    assert (year["text"], year["questionnaires"], quarter["questionnaires"]) == (PEN_YEAR, 2, 1)
    # What disagrees stands beside it. The engine's tally of related wordings is not repeated.
    assert not [n for x in t["statements"] for n in x["notes"] if "in history" in n]
    [w] = quarter["wordings"]
    assert w["text"] == PEN_QUARTER and w["sources"] == 1
    assert w["examples"][0]["question"] == "How often are penetration tests performed?"
    assert w["examples"][0]["answer"] == PEN_QUARTER


# --- Three judgements -----------------------------------------------------------------------------------


def test_using_a_statement_alone_makes_a_draft_and_nothing_more(rv: Review) -> None:
    t = rv.about(REST)
    r = rv.settle(t, rv.choice(t["statements"][0]))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "settled"
    [made] = out["outcome"]["items"]
    assert not made["accurate"] and not made["shareable"]
    item = rv.item(made["id"])
    assert item["status"] == "draft" and not item["readiness"]["ready"]
    with rv.lib.app.state.sessionmaker() as db:
        assert db.scalar(select(func.count()).select_from(KnowledgeApproval)) == 0


def test_accuracy_and_sharing_are_recorded_separately(rv: Review) -> None:
    t = rv.about(REST)
    out = rv.settle(t, rv.choice(t["statements"][0], accurate=True)).json()
    [made] = out["outcome"]["items"]
    assert made["accurate"] and not made["shareable"]
    assert rv.item(made["id"])["status"] == "draft"  # accurate is not permission to share
    out = rv.post(out, "reopen").json()
    out = rv.settle(out, rv.choice(out["statements"][0], accurate=True, shareable=True)).json()
    [made] = out["outcome"]["items"]
    assert rv.item(made["id"])["status"] == "approved"
    with rv.lib.app.state.sessionmaker() as db:
        kinds = list(db.scalars(select(KnowledgeApproval.kind).order_by(KnowledgeApproval.created_at)))
    assert kinds == ["accuracy", "accuracy", "disclosure"]


def test_sharing_needs_to_know_with_whom_and_where(rv: Review) -> None:
    t = rv.about(REST)
    s = t["statements"][0]
    for fields, code in (
        ({"disclosure": "unknown"}, "disclosure_unknown"),
        ({"applicability": "unknown"}, "applicability_unknown"),
        ({"disclosure": "nda"}, "nda_authorization_unknown"),
    ):
        r = rv.settle(t, rv.choice(s, accurate=True, shareable=True, **fields))
        assert error(r) == (422, code)
    assert rv.open(t["id"])["status"] == "open"  # a refused request leaves nothing behind
    with rv.lib.app.state.sessionmaker() as db:
        assert db.scalar(select(func.count()).select_from(KnowledgeItem)) == 0


def test_two_person_approval_still_needs_two_people(rv: Review) -> None:
    set_settings(rv.c, approvals={"require_separate_approvers": True})
    t = rv.about(REST)
    assert t["policy"]["separate_approvers"]
    out = rv.settle(t, rv.choice(t["statements"][0], accurate=True, shareable=True)).json()
    [made] = out["outcome"]["items"]
    assert made["accurate"] and not made["shareable"] and made["needs_second_person"]
    assert rv.item(made["id"])["status"] == "draft"


# --- Disagreement ---------------------------------------------------------------------------------------


class CallsItScope(Model):
    def complete(self, request: Any) -> Any:
        out = super().complete(request)
        for t in out.output["topics"]:
            if len(t["statements"]) > 1:
                t["relation"] = "scope"
        return out


@pytest.mark.parametrize("with_ai", [True, False])
def test_two_figures_for_one_thing_need_a_word_whatever_a_model_calls_them(
    lib: Library, with_ai: bool
) -> None:
    a, b = "Access logs are kept for 12 months.", "We keep access logs for 6 months."
    lib.setup_ai()
    for n, more in (("2024-a", MFA), ("2025-b", REST), ("2025-c", PEN_YEAR)):
        lib.add(n, more, a, b)
    lib.build(CallsItScope(together=[{a, b}]), with_ai=with_ai)
    rv = Review(lib)
    t = rv.about(a)
    both = [rv.choice(s, accurate=True, shareable=True) for s in t["statements"]]
    r = rv.settle(t, *both)
    assert error(r) == (409, "statements_disagree")
    assert set(r.json()["error"]["details"]["statements"]) == {s["id"] for s in t["statements"]}


def test_every_statement_needs_an_answer(rv: Review) -> None:
    t = rv.about(PEN_QUARTER)
    assert error(rv.settle(t, rv.choice(t["statements"][0]))) == (422, "undecided")
    twice = [rv.choice(t["statements"][0])] * 2
    assert error(rv.settle(t, *twice)) == (422, "undecided")


def test_statements_that_disagree_cannot_both_apply_to_the_same_thing(rv: Review) -> None:
    t = rv.about(PEN_QUARTER)
    both = [rv.choice(s, accurate=True, shareable=True) for s in t["statements"]]
    r = rv.settle(t, *both)
    assert error(r) == (409, "statements_disagree")
    assert len(r.json()["error"]["details"]["statements"]) == 2
    ids = [
        rv.c.post("/api/scopes", json={"kind": "product", "name": n}).json()["id"] for n in ("Alpha", "Beta")
    ]
    apart = [
        rv.choice(s, accurate=True, shareable=True, applicability="scoped", scope_ids=[i])
        for s, i in zip(t["statements"], ids, strict=True)
    ]
    out = rv.settle(t, *apart)
    assert out.status_code == 200, out.text
    assert all(rv.item(x["id"])["status"] == "approved" for x in out.json()["outcome"]["items"])
    with rv.lib.app.state.sessionmaker() as db:
        assert list(db.scalars(select(KnowledgeRelation.kind))) == ["scope_difference"]


def test_a_person_can_say_that_both_are_true(rv: Review) -> None:
    t = rv.about(PEN_QUARTER)
    r = rv.settle(t, *[rv.choice(s) for s in t["statements"]], both_hold=True)
    assert r.status_code == 200 and r.json()["outcome"]["both_hold"]
    with rv.lib.app.state.sessionmaker() as db:
        assert list(db.scalars(select(KnowledgeRelation.kind))) == ["overlap"]


def test_keeping_one_leaves_the_other_in_past_answers(rv: Review) -> None:
    t = rv.about(PEN_QUARTER)
    use, drop = (next(s for s in t["statements"] if s["text"] == x) for x in (PEN_QUARTER, PEN_YEAR))
    new = "An independent firm tests our products every quarter."
    choices = (
        rv.choice(use, statement=new, accurate=True, shareable=True),
        rv.choice(drop, "history", replaced=True),
    )
    out = rv.settle(t, *choices).json()
    by = {s["id"]: s for s in out["statements"]}
    assert by[use["id"]]["status"] == "edited_accepted" and by[use["id"]]["item"]["statement"] == new
    assert by[drop["id"]]["status"] == "history_only" and by[drop["id"]]["item"] is None
    assert "Replaced" in by[drop["id"]]["reason"]
    assert rv.rows(view="settled")["total"] == 1 and rv.rows()["total"] == 2
    # A later analysis over the same answers does not ask again.
    rv.lib.build(Model(**PARAPHRASES))
    assert rv.rows()["total"] == 2 and rv.rows(view="settled")["total"] == 1


def test_known_products_are_suggested_as_limits(three: Library) -> None:
    three.c.post("/api/scopes", json={"kind": "product", "name": "Alpha"})
    three.c.post("/api/scopes", json={"kind": "product", "name": "Alphabet"})
    three.build(Model(scope="Alpha only"))
    s = Review(three).about(REST)["statements"][0]
    assert s["scope"] == "Alpha only" and len(s["scope_ids"]) == 1


# --- Waiting, later, and changing one's mind ------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "limit"),
    [
        ("All Falcon customers", "All Falcon customers"),
        ("All EU regions", "All EU regions"),
        ("any Product B tenant", "any Product B tenant"),
        ("Every customer on the Enterprise plan", "Every customer on the Enterprise plan"),
        ("customers", "customers"),
        ("All customers", None),
        ("all of our products and services", None),
        ("Company-wide", None),
        ("n/a", None),
        ("", None),
    ],
)
def test_only_a_limit_on_nothing_counts_as_everything(said: str, limit: str | None) -> None:
    assert _limit(Proposal(details={"scope": said})) == limit


def test_an_answer_about_one_product_is_not_taken_for_all_of_them(lib: Library) -> None:
    lib.setup_ai()
    r = lib.c.post("/api/scopes", json={"kind": "product", "name": "Falcon"})
    assert r.status_code == 201, r.text
    for n in ("2024-a", "2025-b", "2025-c"):
        batch = new_batch(lib.c)
        rows = [("Is customer data in Falcon encrypted at rest?", "", REST), (f"Who signs in, {n}?", "", MFA)]
        add_file(lib.c, batch, csv_bytes(rows), f"{n}.csv")
        drain(lib.c)
        confirm_waiting(lib.c, report(lib.c, batch))
        drain(lib.c)
    lib.build()
    rv = Review(lib)
    [s] = rv.about(REST)["statements"]
    assert s["scope"] is None and s["asked_about"] == ["Falcon"]
    assert rv.about(MFA)["statements"][0]["asked_about"] == []


def test_asking_someone_parks_the_decision(rv: Review) -> None:
    t = rv.about(PEN_QUARTER)
    assert error(rv.post(t, "ask")) == (422, "ask_whom")
    assert error(rv.post(t, "ask", person_id=str(uuid.uuid4()))) == (422, "person_not_found")
    me = rv.c.get("/api/auth/session").json()["person"]["id"]
    out = rv.post(t, "ask", person_id=me, note="Which is in the contract?").json()
    assert out["status"] == "waiting" and out["note"] == "Which is in the contract?" and out["asked"]
    assert rv.rows(view="waiting")["total"] == 1 and rv.rows()["total"] == 2
    # Still there, still asked, after another analysis; and it can be settled directly.
    rv.lib.build(Model(**PARAPHRASES))
    t = rv.about(PEN_QUARTER)
    assert t["status"] == "waiting" and t["asked"]
    use, drop = t["statements"]
    assert rv.settle(t, rv.choice(use), rv.choice(drop, "reject")).status_code == 200


def test_deferring_and_returning(rv: Review) -> None:
    t = rv.about(REST)
    out = rv.post(t, "defer", note="After the audit").json()
    assert out["status"] == "deferred" and rv.rows(view="deferred")["total"] == 1
    assert rv.settle(out, rv.choice(out["statements"][0])).status_code == 200


def test_undo_restores_the_open_decision(rv: Review) -> None:
    t = rv.about(PEN_QUARTER)
    use, drop = t["statements"]
    out = rv.settle(t, rv.choice(use, accurate=True, shareable=True), rv.choice(drop, "reject")).json()
    item_id = out["outcome"]["items"][0]["id"]
    back = rv.post(out, "reopen").json()
    assert back["status"] == "open" and back["outcome"] == {}
    assert [s["status"] for s in back["statements"]] == ["open", "open"]
    assert [s["item"] for s in back["statements"]] == [None, None]
    assert rv.item(item_id)["status"] == "archived"
    assert (
        rv.settle(
            back,
            rv.choice(use | {"revision": back["statements"][0]["revision"]}),
            rv.choice(drop | {"revision": back["statements"][1]["revision"]}, "reject"),
        ).status_code
        == 200
    )


def test_undo_refuses_to_discard_later_work(rv: Review) -> None:
    t = rv.about(REST)
    out = rv.settle(t, rv.choice(t["statements"][0], accurate=True)).json()
    [made] = out["outcome"]["items"]
    item = rv.item(made["id"])
    r = rv.c.post(
        f"/api/knowledge/{item['id']}/revisions",
        json={
            "base_revision_id": made["revision_id"],
            "statement": REST + " In use since 2020.",
            **ANYONE,
        },
    )
    assert r.status_code == 200, r.text
    assert error(rv.post(out, "reopen")) == (409, "changed_since")
    assert rv.item(item["id"])["status"] == "draft"


def test_undo_covers_a_draft_written_outside_the_review(rv: Review) -> None:
    t = rv.about(REST)
    s = t["statements"][0]
    r = rv.c.post(
        f"/api/history/candidates/{s['id']}/decision", json={"action": "accept", "revision": s["revision"]}
    )
    assert r.status_code == 200, r.text
    assert rv.c.post("/api/knowledge/from-accepted").json() == {"created": 1}
    [draft] = rv.c.get("/api/knowledge").json()["items"]
    again = rv.post(rv.open(t["id"]), "reopen")
    assert again.status_code == 200, again.text
    assert rv.item(draft["id"])["status"] == "archived"
    t = again.json()
    assert rv.settle(t, rv.choice(t["statements"][0], accurate=True)).status_code == 200


def test_an_old_page_cannot_overwrite_a_decision(rv: Review) -> None:
    t = rv.about(REST)
    assert rv.post(t, "defer").status_code == 200
    assert error(rv.settle(t, rv.choice(t["statements"][0]))) == (409, "stale_topic")


def test_bulk_never_adds_and_skips_disagreement(rv: Review) -> None:
    seen = rv.rows()["items"]
    out = rv.bulk(seen, "history")
    assert len(out["done"]) == 2 and [x["reason"] for x in out["skipped"]] == ["needs_decision"]
    body = {"topics": [{"id": x["id"], "revision": x["revision"]} for x in seen], "action": "use"}
    assert rv.c.post("/api/history/topics/bulk", json=body).status_code == 422
    with rv.lib.app.state.sessionmaker() as db:
        assert db.scalar(select(func.count()).select_from(KnowledgeItem)) == 0
    out = rv.bulk(out["done"], "reopen")
    assert len(out["done"]) == 2 and rv.rows()["total"] == 3


def test_a_group_action_leaves_alone_what_a_colleague_dealt_with_since(rv: Review) -> None:
    seen = [x for x in rv.rows()["items"] if x["category"] != "conflict"]
    asked = rv.post(rv.open(seen[0]["id"]), "ask", note="Waiting for the platform team").json()
    out = rv.bulk(seen, "history")
    assert [x["id"] for x in out["done"]] == [seen[1]["id"]]
    assert [x["reason"] for x in out["skipped"]] == ["stale_topic"]
    assert rv.open(asked["id"])["status"] == "waiting"
    # Undoing the group takes back the group, not what somebody decided after it.
    again = rv.post(rv.open(seen[1]["id"]), "reopen").json()
    t = rv.settle(again, rv.choice(again["statements"][0], accurate=True)).json()
    assert [x["reason"] for x in rv.bulk(out["done"], "reopen")["skipped"]] == ["stale_topic"]
    assert rv.open(t["id"])["status"] == "settled"


# --- Who may do what ------------------------------------------------------------------------------------


def test_restricted_wording_stays_hidden_and_undecided(lib: Library) -> None:
    lib.setup_ai()
    for n in ("2024-a", "2025-b", "2025-c"):
        lib.add(n, REST, COMMIT)
    lib.build()
    rv = Review(lib)
    [row] = [x for x in rv.rows(view="kept_out")["items"]]
    assert row["statements"][0]["text"] and rv.rows(view="kept_out", q="four hours")["total"] == 1
    other = Review(lib, signed_in(lib, "reader@example.test", "compliance"))
    [seen] = other.rows(view="kept_out")["items"]
    assert seen["question"] is None and seen["statements"][0]["text"] is None
    assert other.rows(view="kept_out", q="four hours")["total"] == 0
    t = other.open(row["id"])
    assert not t["can"]["decide"] and "four hours" not in str(t) and "Fictional Bank" not in str(t)
    s = t["statements"][0]
    r = other.settle(t, {"id": s["id"], "revision": s["revision"], "action": "history"})
    assert error(r) == (403, "restricted_content")


def test_a_decision_resting_on_restricted_answers_is_set_apart_before_any_work_is_done(lib: Library) -> None:
    # Without AI: with it, restricted answers are never read. The same ordinary sentence, once in an answer
    # that also holds a customer commitment.
    lib.add("2024-a", f"{REST} {COMMIT}")
    for n, more in (("2025-b", MFA), ("2025-c", PEN_YEAR), ("2025-d", PEN_QUARTER)):
        lib.add(n, REST, more)
    lib.build()
    rv, other = Review(lib), Review(lib, signed_in(lib, "reader@example.test", "compliance"))
    t = rv.about(REST)
    assert t["category"] == "ready" and t["can"]["decide"] and not t["closed"]
    assert t["id"] in [x["id"] for x in rv.rows()["items"]]

    assert t["id"] not in [x["id"] for x in other.rows()["items"]]
    assert t["id"] in [x["id"] for x in other.rows(view="kept_out")["items"]]
    for who in (rv, other):
        page, left = who.rows(), who.c.get("/api/history/library").json()["decisions"]
        assert page["total"] == page["counts"]["views"]["open"] == left["open"]
        assert sum(page["counts"]["categories"].values()) == left["open"] == sum(left["by_category"].values())
        assert who.rows(view="kept_out")["total"] == page["counts"]["views"]["kept_out"] == left["kept_out"]
    seen = other.open(t["id"])
    assert seen["closed"] and not seen["can"]["decide"] and "four hours" not in str(seen)
    assert error(other.settle(seen, other.choice(seen["statements"][0]))) == (403, "restricted_content")
    assert rv.settle(t, rv.choice(t["statements"][0], accurate=True, shareable=True)).status_code == 200


def test_nobody_locks_themselves_out_with_their_own_wording(rv: Review) -> None:
    other = Review(rv.lib, signed_in(rv.lib, "reader@example.test", "compliance"))
    t = other.about(REST)
    wording = "Customer data is encrypted at rest on gateway v3.2.1, which is unpatched."
    r = other.settle(t, other.choice(t["statements"][0], statement=wording))
    assert error(r) == (422, "restricted_wording") and "version or a host name" in r.text
    assert other.open(t["id"])["status"] == "open" and not other.c.get("/api/knowledge").json()["items"]
    # Someone with that access can write it, and the draft is as restricted as the wording.
    done = rv.settle(t, rv.choice(t["statements"][0], statement=wording, disclosure="unknown")).json()
    assert rv.item(done["outcome"]["items"][0]["id"])["revisions"][0]["disclosure"] == "restricted"
    seen = other.open(t["id"])
    assert seen["outcome"]["items"] == [] and seen["outcome"]["hidden"] == 1
    assert done["outcome"]["items"][0]["display_id"] not in str(seen)


def mark(rv: Review, text: str, on: bool = True) -> dict[str, Any]:
    """Mark or clear the suggestion with this wording, and return the decision it is in afterwards."""
    s = next(s for s in rv.about(text)["statements"] if s["text"] == text)
    url = f"/api/history/candidates/{s['id']}/restriction"
    r = rv.c.request("POST" if on else "DELETE", url, json={"reason": "Synthetic"})
    assert r.status_code == 200, r.text
    now = rv.about(text)
    assert r.json()["decision"] == {"id": now["id"], "status": now["status"]}  # where the page goes next
    return now


def test_a_restriction_set_by_hand_moves_the_decision_and_can_be_taken_back(rv: Review) -> None:
    t = rv.about(REST)
    assert mark(rv, REST)["id"] == t["id"] and rv.open(t["id"])["category"] == "kept_out"
    assert t["id"] in [x["id"] for x in rv.rows(view="kept_out")["items"]]
    mark(rv, REST, False)
    assert rv.open(t["id"])["category"] == "ready" and t["id"] in [x["id"] for x in rv.rows()["items"]]


def test_what_was_written_about_a_restricted_statement_goes_with_it(rv: Review) -> None:
    both = rv.about(PEN_QUARTER)
    note = "Is it really quarterly? Only one report was delivered."
    assert rv.post(both, "ask", note=note).status_code == 200
    moved = mark(rv, PEN_QUARTER)
    assert moved["id"] != both["id"] and (moved["category"], moved["note"]) == ("kept_out", note)
    assert moved["decide"] == both["decide"]
    # The others stay a decision for everyone, and nothing in it tells what left.
    other = Review(rv.lib, signed_in(rv.lib, "reader@example.test", "compliance"))
    left = other.open(both["id"])
    assert [s["text"] for s in left["statements"]] == [PEN_YEAR] and left["status"] == "waiting"
    assert (left["note"], left["decide"], left["relation"], left["category"]) == (
        None,
        None,
        "single",
        "ready",
    )
    assert (left["questionnaires"], left["sources"], both["questionnaires"]) == (2, 2, 3)
    assert left["question"] == "How often are penetration tests performed?"  # asked in the answers left too
    seen = other.open(moved["id"])
    assert seen["note"] is None and seen["decide"] is None and "uarterly" not in str(seen)


def test_the_question_that_stays_was_asked_in_the_answers_that_stay() -> None:
    asked = Counter({"How often is staff trained?": 5, "Are developers trained?": 1})
    assert topics._still_asked("How often is staff trained?", asked) == "How often is staff trained?"
    assert topics._still_asked("Are developers trained?", asked) == "Are developers trained?"
    assert topics._still_asked("What does v3.2.1 lack?", asked) == "How often is staff trained?"


def test_clearing_a_restriction_puts_the_disagreement_back(rv: Review) -> None:
    both = rv.about(PEN_YEAR)
    alone = mark(rv, PEN_YEAR)["id"]
    again = mark(rv, PEN_YEAR, False)
    assert again["id"] == both["id"] and again["relation"] == "conflict" and again["decide"] == both["decide"]
    assert {s["text"] for s in again["statements"]} == {PEN_YEAR, PEN_QUARTER}
    assert (again["questionnaires"], again["category"]) == (both["questionnaires"], "conflict")
    assert rv.c.get(f"/api/history/topics/{alone}").status_code == 404
    r = rv.settle(again, *(rv.choice(s, accurate=True, shareable=True) for s in again["statements"]))
    assert error(r) == (409, "statements_disagree")


def test_a_restriction_set_by_hand_lasts_when_the_library_is_updated(rv: Review) -> None:
    both, alone = rv.about(PEN_YEAR), mark(rv, PEN_YEAR)
    for ai in (True, False):
        rv.lib.build(Model(**PARAPHRASES, scope=""), with_ai=ai)
        now = rv.about(PEN_YEAR)
        assert (now["id"], now["category"]) == (alone["id"], "kept_out"), ai
        assert [s["text"] for s in rv.open(both["id"])["statements"]] == [PEN_QUARTER], ai
    assert mark(rv, PEN_YEAR, False)["relation"] == "conflict"
    assert {s["text"] for s in rv.about(PEN_YEAR)["statements"]} == {PEN_YEAR, PEN_QUARTER}


def test_clearing_after_the_rest_was_decided_shows_that_decision_beside_it(rv: Review) -> None:
    mark(rv, PEN_YEAR)
    left = rv.about(PEN_QUARTER)
    assert rv.settle(left, rv.choice(left["statements"][0], accurate=True)).status_code == 200
    now = mark(rv, PEN_YEAR, False)
    assert now["id"] != left["id"] and now["category"] == "conflict"
    assert [x["text"] for x in now["earlier"]] == [PEN_QUARTER]


@pytest.fixture
def shared(lib: Library) -> Review:
    """Two statements that rest on the same past answer."""
    lib.add("2024-a", f"{REST} {MFA}")
    for n, more in (("2025-b", PEN_YEAR), ("2025-c", PEN_QUARTER), ("2025-d", MFA_2)):
        lib.add(n, REST, MFA, more)
    lib.build()
    return Review(lib)


def flags(rv: Review, text: str) -> list[str]:
    return list(next(s for s in rv.about(text)["statements"] if s["text"] == text)["flags"])


def test_a_mark_that_only_spread_goes_with_the_one_it_came_from(shared: Review) -> None:
    before = {x: shared.about(x)["category"] for x in (REST, MFA)}
    mark(shared, REST)
    assert {shared.about(x)["category"] for x in (REST, MFA)} == {"kept_out"}
    mark(shared, REST, False)
    assert {x: shared.about(x)["category"] for x in (REST, MFA)} == before
    assert "manual" not in flags(shared, MFA)


def test_a_statement_that_was_marked_itself_stays_restricted(shared: Review) -> None:
    mark(shared, MFA)
    mark(shared, REST)
    mark(shared, REST, False)
    assert shared.about(MFA)["category"] == "kept_out" and "manual" in flags(shared, MFA)
    assert "manual" not in flags(shared, REST)
    mark(shared, MFA, False)
    assert shared.about(MFA)["category"] != "kept_out"


def test_a_mark_that_cannot_be_traced_stays(shared: Review) -> None:
    mark(shared, MFA)
    with shared.lib.app.state.sessionmaker() as db:  # as it is after a rebuild: made on a predecessor
        for row in db.scalars(select(AnswerRestriction)):
            row.log = [{**e, "via": "P-9999"} if e.get("via") else e for e in row.log or []]
        db.commit()
    mark(shared, REST, False)
    assert "manual" in flags(shared, MFA) and shared.about(MFA)["category"] == "kept_out"


def test_lifting_it_from_a_past_answer_brings_back_what_rests_on_it(shared: Review) -> None:
    with shared.lib.app.state.sessionmaker() as db:
        answer = db.scalar(
            select(ProposalSource.answer_version_id)
            .join(Proposal, Proposal.id == ProposalSource.proposal_id)
            .where(Proposal.proposed_statement.in_([REST, MFA]))
            .group_by(ProposalSource.answer_version_id)
            .having(func.count() == 2)
        )
    url, body = f"/api/history/answers/{answer}/restriction", {"reason": "Synthetic"}
    assert shared.c.post(url, json=body).status_code == 200
    assert {shared.about(x)["category"] for x in (REST, MFA)} == {"kept_out"}
    r = shared.c.request("DELETE", url, json=body)
    assert r.status_code == 200 and len(r.json()["candidates_cleared"]) == 2
    assert "kept_out" not in {shared.about(x)["category"] for x in (REST, MFA)}


def test_marking_a_past_answer_sets_apart_what_rests_on_it(rv: Review) -> None:
    both = rv.about(PEN_QUARTER)
    w = next(s for s in both["statements"] if s["text"] == PEN_QUARTER)["wordings"][0]
    with rv.lib.app.state.sessionmaker() as db:
        answer = db.scalar(
            select(AnswerVersion.id).where(AnswerVersion.display_id == w["examples"][0]["hist_id"])
        )
    r = rv.c.post(f"/api/history/answers/{answer}/restriction", json={"reason": "Synthetic"})
    assert r.status_code == 200, r.text
    other = Review(rv.lib, signed_in(rv.lib, "reader@example.test", "compliance"))
    left = other.open(both["id"])
    assert left["can"]["decide"] and [s["text"] for s in left["statements"]] == [PEN_YEAR]


def test_two_people_at_the_same_decision_never_end_in_an_error(rv: Review) -> None:
    """Every action takes the decision before its suggestions. Marking and splitting did it the other way
    round, and then the database ended one of the two requests."""
    other = signed_in(rv.lib, "second@example.test", "compliance")
    for n in range(6):
        t = rv.about(PEN_YEAR)
        s = next(s for s in t["statements"] if s["text"] == PEN_YEAR)
        later = f"/api/history/topics/{t['id']}/defer"
        seen: list[int] = []
        gate = threading.Barrier(2)

        def go(
            c: Any, method: str, url: str, body: dict[str, Any], gate: Any = gate, seen: Any = seen
        ) -> None:
            gate.wait(5)
            seen.append(c.request(method, url, json=body).status_code)

        what = ("POST", f"/api/history/candidates/{s['id']}/restriction", {"reason": "Synthetic"})
        pair = [
            threading.Thread(target=go, args=(rv.c, *what)),
            threading.Thread(target=go, args=(other, "POST", later, {"revision": t["revision"]})),
        ]
        for x in pair:
            x.start()
        for x in pair:
            x.join(20)
        assert len(seen) == 2 and max(seen) < 500, (n, seen)
        now = mark(rv, PEN_YEAR, False)
        if now["status"] != "open":
            assert rv.post(now, "reopen").status_code == 200


def test_a_collision_the_database_ends_asks_to_try_again(rv: Review, monkeypatch: pytest.MonkeyPatch) -> None:
    def collide(*_: Any, **__: Any) -> Any:
        raise OperationalError("update", {}, DeadlockDetected())

    t = rv.about(REST)
    monkeypatch.setattr("sqp.library.review.defer", collide)
    assert error(rv.post(t, "defer")) == (409, "busy")


def test_roles_limit_each_judgement(rv: Review) -> None:
    other = Review(rv.lib, signed_in(rv.lib, "approver@example.test", "approver"))
    t = other.about(REST)
    assert t["can"] == {"decide": True, "add": False, "approve": True, "manage_scopes": False}
    assert error(other.settle(t, other.choice(t["statements"][0])))[0] == 403
    assert other.settle(t, other.choice(t["statements"][0], "history")).status_code == 200


def test_decisions_are_audited_without_their_text(rv: Review) -> None:
    t = rv.about(REST)
    rv.settle(t, rv.choice(t["statements"][0], accurate=True))
    with rv.lib.app.state.sessionmaker() as db:
        e = db.scalars(select(Event).where(Event.type == "library.topic_settled")).one()
        assert e.payload["used"] == 1 and "AES" not in str(e.payload)
        assert (
            db.scalar(select(LibraryTopic.status).where(LibraryTopic.id == uuid.UUID(t["id"]))) == "settled"
        )
        assert db.scalar(select(func.count()).select_from(Proposal).where(Proposal.status == "accepted")) == 1
