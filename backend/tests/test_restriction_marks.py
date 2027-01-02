"""Marks on past answers: what stays restricted as marks come and go, libraries are rebuilt, AI reads."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select

from sqp.models import AIDestination, AnswerRestriction, AnswerVersion, Proposal, ProposalSource
from sqp.processing import admin
from sqp.processing.boundary import Ref, filter_eligible
from sqp.processing.eligibility import Workload
from tests.conftest import create_login_person, grant, login_ready, new_client
from tests.m3_helpers import drain
from tests.test_ai_setup import setup
from tests.test_library import COMMIT, MFA, MFA_2, PEN_QUARTER, PEN_YEAR, REST, Library, Model
from tests.test_library import lib as lib  # noqa: PLC0414
from tests.test_library import settings as settings  # noqa: PLC0414
from tests.test_review import Review, flags, mark, signed_in
from tests.test_review import shared as shared  # noqa: PLC0414

G = Workload.GENERATION


def both(rv: Review, a: str = REST, b: str = MFA) -> list[Any]:
    """The answers that hold both sentences."""
    with rv.lib.app.state.sessionmaker() as db:
        return list(
            db.scalars(
                select(ProposalSource.answer_version_id)
                .join(Proposal, Proposal.id == ProposalSource.proposal_id)
                .where(Proposal.proposed_statement.in_([a, b]))
                .group_by(ProposalSource.answer_version_id)
                .having(func.count(func.distinct(Proposal.id)) == 2)
            )
        )


def marks_of(rv: Review, ids: list[Any]) -> list[tuple[bool, str | None]]:
    with rv.lib.app.state.sessionmaker() as db:
        return [(r.restricted, r.manual) for r in (db.get(AnswerRestriction, i) for i in ids) if r]


def ai_reasons(rv: Review, ids: list[Any]) -> list[set[str]]:
    with rv.lib.app.state.sessionmaker() as db:
        dest = db.scalar(select(AIDestination.id))
        found = filter_eligible(
            db,
            rv.lib.app.state.settings,
            workload=Workload.NORMALIZATION,
            destination_id=dest,
            items=[Ref("answer_version", i) for i in ids],
        )
        return [{x.value for x in f[1].reasons} for f in found]


def found(c: Any, q: str) -> list[str]:
    r = c.get("/api/history/search", params={"q": q})
    assert r.status_code == 200, r.text
    return [str(h.get("answer")) for h in r.json()["items"]]


def test_lifting_one_mark_leaves_the_answers_another_mark_rests_on_restricted(lib: Library) -> None:
    lib.setup_ai()
    lib.add("2024-a", f"{REST} {MFA}")
    for n, more in (("2025-b", PEN_YEAR), ("2025-c", PEN_QUARTER), ("2025-d", MFA_2)):
        lib.add(n, REST, MFA, more)
    lib.build(with_ai=False)
    rv = Review(lib)
    ids = both(rv)
    assert ids
    mark(rv, MFA)
    mark(rv, REST)
    mark(rv, REST, False)
    assert "manual" in flags(rv, MFA)
    model = Model()
    lib.build(model, with_ai=True)
    assert MFA not in model.sent, "a sentence whose own mark stands was sent to the model"


def test_lifting_one_mark_keeps_the_answer_of_another_out_of_sight(shared: Review) -> None:
    other = signed_in(shared.lib, "reader@example.test", "compliance")
    mark(shared, MFA)
    mark(shared, REST)
    assert not any(MFA in x for x in found(other, "employees"))
    mark(shared, REST, False)
    assert "manual" in flags(shared, MFA)
    assert not any(MFA in x for x in found(other, "employees")), "the marked sentence can be read in search"


def test_lifting_a_suggestions_mark_leaves_a_mark_on_the_answer_itself(shared: Review) -> None:
    ids = both(shared)
    r = shared.c.post(f"/api/history/answers/{ids[0]}/restriction", json={"reason": "Names a customer"})
    assert r.status_code == 200
    mark(shared, REST)
    mark(shared, REST, False)
    assert marks_of(shared, ids[:1])[0][0], "a mark made on the answer itself was lifted from a suggestion"


def test_lifting_a_manual_mark_keeps_what_the_classifier_found_in_another_sentence(lib: Library) -> None:
    lib.add("2024-a", f"{REST} {COMMIT}")
    for n, more in (("2025-b", MFA), ("2025-c", PEN_YEAR), ("2025-d", PEN_QUARTER)):
        lib.add(n, REST, more)
    lib.build()
    rv, other = Review(lib), signed_in(lib, "reader@example.test", "compliance")
    assert found(other, "Fictional") == []
    # Someone marks the ordinary sentence by mistake and takes it back.
    mark(rv, REST)
    mark(rv, REST, False)
    assert found(other, "Fictional") == [], "undoing a mark opened an answer the classifier had restricted"


def test_a_marked_sentence_stays_unread_when_another_questionnaire_says_it_too(lib: Library) -> None:
    """The page says "AI never reads it" when someone marks a statement as restricted."""
    lib.setup_ai()
    for n, more in (("2025-b", PEN_YEAR), ("2025-c", PEN_QUARTER), ("2025-d", REST)):
        lib.add(n, MFA, more)
    lib.build(with_ai=False)
    rv = Review(lib)
    mark(rv, MFA)
    model = Model()
    lib.build(model, with_ai=True)
    assert MFA not in model.sent and "manual" in flags(rv, MFA)
    lib.add("2026-e", MFA, MFA_2)
    model = Model()
    lib.build(model, with_ai=True)
    assert "manual" in flags(rv, MFA)
    assert MFA not in model.sent, "a sentence someone restricted was sent, from a newer past answer"


def test_a_suggestion_marked_itself_stays_unread_after_its_answers_are_opened(lib: Library) -> None:
    lib.setup_ai()
    for n, more in (("2025-b", PEN_YEAR), ("2025-c", PEN_QUARTER), ("2025-d", REST)):
        lib.add(n, MFA, more)
    lib.build(with_ai=False)
    rv = Review(lib)
    mark(rv, MFA)
    with lib.app.state.sessionmaker() as db:
        ids = list(db.scalars(select(AnswerVersion.id).where(AnswerVersion.text == MFA)))
    for i in ids:
        r = lib.c.request("DELETE", f"/api/history/answers/{i}/restriction", json={"reason": "Synthetic"})
        assert r.status_code == 200, r.text
    assert "manual" in flags(rv, MFA)
    model = Model()
    lib.build(model, with_ai=True)
    assert MFA not in model.sent


def told(lib: Library, **kw: Any) -> Any:
    """A model that names both values in the question to settle, and in what to check on each statement."""

    class Told(Model):
        def complete(self, request: Any) -> Any:
            r = super().complete(request)
            for t in r.output["topics"]:
                if len(t["statements"]) > 1:
                    t["question"] = "Are penetration tests annual, or quarterly as one answer says?"
                    t["decide"] = "Is it annually, or quarterly as one answer says?"
                    for s in t["statements"]:
                        s["check"] = "Confirm the period. Another answer says quarterly."
            return r

    return Told(together=[{PEN_YEAR, PEN_QUARTER}], **kw)


def test_what_a_model_wrote_about_a_marked_statement_is_not_left_on_the_others(lib: Library) -> None:
    lib.setup_ai()
    for n, *more in (("2025-b", PEN_YEAR), ("2025-c", PEN_YEAR, MFA), ("2025-d", PEN_QUARTER)):
        lib.add(n, *more, REST)
    lib.build(told(lib))
    rv, other = Review(lib), Review(lib, signed_in(lib, "reader@example.test", "compliance"))
    t = rv.about(PEN_YEAR)
    assert len(t["statements"]) == 2, t
    mark(rv, PEN_QUARTER)
    left = other.open(rv.about(PEN_YEAR)["id"])
    assert "quarterly" not in str(left)


def test_what_a_model_wrote_stays_hidden_after_the_marked_statement_was_decided(lib: Library) -> None:
    lib.setup_ai()
    for n, *more in (("2025-b", PEN_YEAR), ("2025-c", PEN_YEAR, MFA), ("2025-d", PEN_QUARTER)):
        lib.add(n, *more, REST)
    lib.build(told(lib))
    rv, other = Review(lib), Review(lib, signed_in(lib, "reader@example.test", "compliance"))
    mark(rv, PEN_QUARTER)
    alone = rv.about(PEN_QUARTER)
    assert rv.settle(alone, rv.choice(alone["statements"][0], "history")).status_code == 200
    lib.build(told(lib))  # reads the stored reply again
    left = other.open(rv.about(PEN_YEAR)["id"])
    left["statements"] = []  # what to check is the other test
    assert "quarterly" not in str(left)


PEN_MONTH = "An independent firm performs penetration tests monthly."


def test_lifting_one_of_two_marks_does_not_bring_back_words_about_the_other(lib: Library) -> None:
    lib.setup_ai()
    for n, *more in (("2025-b", PEN_YEAR), ("2025-c", PEN_QUARTER, MFA), ("2025-d", PEN_MONTH)):
        lib.add(n, *more, REST)

    class Three(Model):
        def complete(self, request: Any) -> Any:
            r = super().complete(request)
            for t in r.output["topics"]:
                if len(t["statements"]) > 1:
                    t["decide"] = "Are penetration tests annual, quarterly or monthly?"
            return r

    lib.build(Three(together=[{PEN_YEAR, PEN_QUARTER, PEN_MONTH}]))
    rv, other = Review(lib), Review(lib, signed_in(lib, "reader@example.test", "compliance"))
    t = rv.about(PEN_YEAR)
    assert len(t["statements"]) == 3, t
    assert rv.post(t, "ask", note="Was it ever monthly? I doubt it.").status_code == 200
    mark(rv, PEN_QUARTER)
    mark(rv, PEN_MONTH)
    left = other.open(rv.about(PEN_YEAR)["id"])
    assert "monthly" not in str(left)
    mark(rv, PEN_QUARTER, False)
    left = other.open(rv.about(PEN_YEAR)["id"])
    assert PEN_MONTH not in str(left) and "manual" in flags(rv, PEN_MONTH)
    assert "monthly" not in str(left), "what was written about a statement that is still restricted came back"


def why(lib: Library, rev: str) -> set[str]:
    with lib.app.state.sessionmaker() as db:
        dest = db.scalar(select(AIDestination.id))
        found = filter_eligible(
            db,
            lib.app.state.settings,
            workload=G,
            destination_id=dest,
            items=[Ref("knowledge_revision", uuid.UUID(rev))],
        )
        return {x.value for x in found[0][1].reasons}


def test_a_mark_made_after_the_statement_was_added(lib: Library) -> None:
    lib.add("2024-a", f"{REST} {MFA}")
    for n, more in (("2025-b", PEN_YEAR), ("2025-c", PEN_QUARTER), ("2025-d", MFA_2)):
        lib.add(n, REST, MFA, more)
    lib.build()
    setup(grant(lib.c, curation=True, restricted=True, processing=True) and lib.c, answers=True, library=True)
    rv, other = Review(lib), signed_in(lib, "reader@example.test", "compliance")
    t = rv.about(MFA)
    done = rv.settle(
        t,
        *(
            rv.choice(s, accurate=True, shareable=True) if s["text"] == MFA else rv.choice(s, "history")
            for s in t["statements"]
        ),
    )
    assert done.status_code == 200, done.text
    item = done.json()["outcome"]["items"][0]
    rev = rv.item(item["id"])["approved_revision_id"]
    assert why(lib, rev) == set()
    mark(rv, MFA)
    assert "access_restricted" in why(lib, rev)
    assert other.get(f"/api/knowledge/{item['id']}").status_code == 200  # the approved statement itself stays
    mark(rv, REST)
    mark(rv, REST, False)
    assert why(lib, rev), "the statement whose suggestion is still marked may be sent again"


def test_nothing_is_sent_for_someone_who_lost_access_before_the_build_ran(lib: Library) -> None:
    lib.setup_ai()
    for n, more in (("b", PEN_YEAR), ("c", PEN_QUARTER), ("d", MFA_2)):
        lib.add(n, REST, MFA, more)
    pid = create_login_person(lib.c, "lead@example.test", ["compliance"])
    grant(lib.c, pid, curation=True)
    who = new_client(lib.app)
    login_ready(who, "lead@example.test", "a fine long password 1")
    assert who.post("/api/history/library/build", json={}).status_code == 201
    grant(lib.c, pid, curation=False)
    lib.c.patch(f"/api/people/{pid}", json={"roles": ["viewer"], "login_enabled": False})
    model = Model()
    drain(lib.c, gateway=lib.gateway(model))
    run = lib.run()
    assert (len(model.requests), run["status"]) == (0, "completed")
    assert run["stats"]["ai"]["stopped"] == "requester_not_authorized"


def test_events_hold_no_words_people_wrote(lib: Library) -> None:
    from sqlalchemy import text

    lib.setup_ai()
    for n, more in (("Northwind-b", PEN_YEAR), ("Northwind-c", PEN_QUARTER), ("Northwind-d", MFA_2)):
        lib.add(n, REST, MFA, more, customer="Northwind")
    c = lib.c
    batch = c.get("/api/history/batches").json()
    batch = (batch["items"] if isinstance(batch, dict) else batch)[0]["id"]
    assert c.patch(f"/api/history/batches/{batch}", json={"label": "Secretlabel"}).status_code == 200
    lib.build()
    rv = Review(lib)
    t = rv.about(REST)
    assert rv.post(t, "ask", note="Secretask").status_code == 200
    r = c.post(
        f"/api/history/candidates/{t['statements'][0]['id']}/restriction", json={"reason": "Secretreason"}
    )
    assert r.status_code == 200
    t = rv.about(MFA)
    done = rv.settle(
        t,
        *(rv.choice(s, statement=s["text"] + " Secretwords.", accurate=True) for s in t["statements"][:1]),
        *(rv.choice(s, "history") for s in t["statements"][1:]),
    )
    assert done.status_code == 200, done.text
    with lib.app.state.sessionmaker() as db:
        everything = db.execute(text("select type, payload::text from events")).all()
    assert not any("Secret" in e.payload for e in everything)


def test_a_hold_on_a_suggestion_keeps_its_sentence_from_the_model(lib: Library) -> None:
    lib.setup_ai()
    for n, more in (("b", PEN_YEAR), ("c", PEN_QUARTER), ("d", MFA_2)):
        lib.add(n, REST, MFA, more)
    lib.build(with_ai=False)
    rv = Review(lib)
    p = next(s for s in rv.about(MFA)["statements"] if s["text"] == MFA)["id"]
    me = uuid.UUID(lib.c.get("/api/auth/session").json()["person"]["id"])
    with lib.app.state.sessionmaker() as db:
        admin.set_hold(db, me, "proposal", uuid.UUID(p), True, "x")
        db.commit()
    model = Model()
    lib.build(model, with_ai=True)
    assert MFA not in model.sent


def test_marking_a_decided_statement_closes_what_came_in_later(lib: Library) -> None:
    """The sentence was decided, then said again in a new import that was analysed. Marking it now has to
    close the new past answer as well ('The mark is kept on every past answer that says it')."""
    for n, more in (("2025-b", PEN_YEAR), ("2025-c", PEN_QUARTER), ("2025-d", REST)):
        lib.add(n, MFA, more)
    lib.build()
    rv, other = Review(lib), signed_in(lib, "reader@example.test", "compliance")
    t = rv.about(MFA)
    assert rv.settle(t, *(rv.choice(s, "history") for s in t["statements"])).status_code == 200
    lib.add("2026-e", MFA, MFA_2)
    lib.build()
    mark(rv, MFA)
    assert "manual" in flags(rv, MFA)
    assert not [x for x in found(other, "employees") if MFA in x]
    # Lifted again, it opens all of them.
    mark(rv, MFA, on=False)
    assert [x for x in found(other, "employees") if MFA in x]
