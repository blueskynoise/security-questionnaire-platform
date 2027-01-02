"""Deciding topics (X5): one screen, three separate judgements, and a way back.

Settling a topic may draft, confirm accuracy and allow sharing in one request. Each must still be its own
record with its own permission, nothing undecided may slip into the library, and undoing must restore
exactly what was there."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import func, select

from sqp.models import Event, KnowledgeApproval, KnowledgeItem, KnowledgeRelation, LibraryTopic, Proposal
from tests.conftest import create_curator, login_ready, new_client
from tests.test_knowledge import set_settings
from tests.test_library import (
    COMMIT,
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


def test_an_old_page_cannot_overwrite_a_decision(rv: Review) -> None:
    t = rv.about(REST)
    assert rv.post(t, "defer").status_code == 200
    assert error(rv.settle(t, rv.choice(t["statements"][0]))) == (409, "stale_topic")


def test_bulk_never_adds_and_skips_disagreement(rv: Review) -> None:
    ids = [x["id"] for x in rv.rows()["items"]]
    out = rv.c.post("/api/history/topics/bulk", json={"ids": ids, "action": "history"}).json()
    assert len(out["done"]) == 2 and [x["reason"] for x in out["skipped"]] == ["needs_decision"]
    assert rv.c.post("/api/history/topics/bulk", json={"ids": ids, "action": "use"}).status_code == 422
    with rv.lib.app.state.sessionmaker() as db:
        assert db.scalar(select(func.count()).select_from(KnowledgeItem)) == 0
    out = rv.c.post("/api/history/topics/bulk", json={"ids": out["done"], "action": "reopen"}).json()
    assert len(out["done"]) == 2 and rv.rows()["total"] == 3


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
