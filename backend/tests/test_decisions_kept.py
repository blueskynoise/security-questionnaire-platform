"""What a person decided, asked or noted stays theirs: across updates, undo, restrictions and other people."""

from __future__ import annotations

import uuid
from threading import Thread
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete, select, update

from sqp.history import ingest, normalize, topics
from sqp.models import LibraryResult, LibraryTopic, Proposal, Questionnaire
from sqp.normalization.topics import NEW_SINCE
from tests.conftest import create_curator
from tests.m3_helpers import add_file, confirm_waiting, csv_bytes, drain, new_batch, report
from tests.test_knowledge import approve
from tests.test_library import MFA, MFA_2, PARAPHRASES, PEN_QUARTER, PEN_YEAR, REST, Library, Model
from tests.test_library import lib as lib  # noqa: PLC0414
from tests.test_library import settings as settings  # noqa: PLC0414
from tests.test_library import three as three  # noqa: PLC0414
from tests.test_review import ANYONE, Review, mark, signed_in
from tests.test_review import rv as rv  # noqa: PLC0414


def topic(lib: Library, tid: Any) -> LibraryTopic:
    with lib.app.state.sessionmaker() as db:
        return db.get(LibraryTopic, uuid.UUID(str(tid)))


def ask_sam(rv: Review, t: dict[str, Any], note: str = "Is this still right?") -> tuple[str, dict[str, Any]]:
    sam = create_curator(rv.c, "sam@example.test", ["compliance"])
    r = rv.post(t, "ask", person_id=sam, note=note)
    assert r.status_code == 200, r.text
    return sam, r.json()


def test_question_asked_before_the_first_update_after_the_upgrade_survives(rv: Review) -> None:
    sam, t = ask_sam(rv, rv.about(REST))
    with rv.lib.app.state.sessionmaker() as db:  # as 0014 leaves rows: the column's default
        db.execute(update(Proposal).values(digests=[]))
        db.commit()
    rv.lib.build(Model(**PARAPHRASES))
    now = rv.about(REST)
    assert (now["status"], now["note"], now["asked_id"]) == ("waiting", "Is this still right?", sam)


def test_undo_of_later_brings_the_question_back(rv: Review) -> None:
    sam, t = ask_sam(rv, rv.about(REST))
    t = rv.post(t, "defer").json()
    t = rv.post(t, "reopen").json()
    assert (t["status"], t["asked_id"]) == ("waiting", sam)


def test_undo_of_settling_brings_the_question_back(rv: Review) -> None:
    sam, t = ask_sam(rv, rv.about(REST))
    t = rv.settle(t, rv.choice(t["statements"][0], "history")).json()
    t = rv.post(t, "reopen").json()
    assert (t["status"], t["asked_id"]) == ("waiting", sam)


def test_undo_of_settling_a_deferred_one_defers_it_again(rv: Review) -> None:
    t = rv.post(rv.about(REST), "defer", note="After the audit").json()
    t = rv.settle(t, rv.choice(t["statements"][0], "history")).json()
    t = rv.post(t, "reopen").json()
    assert (t["status"], t["note"]) == ("deferred", "After the audit")


def test_question_about_a_restricted_statement_survives_lifting(rv: Review) -> None:
    mark(rv, PEN_YEAR)
    sam, t = ask_sam(rv, rv.about(PEN_YEAR), "May we say this?")
    now = mark(rv, PEN_YEAR, False)
    assert "May we say this?" in (now["note"] or "")
    assert (now["status"], now["asked_id"]) == ("waiting", sam)


def test_question_with_a_person_only_survives_lifting(rv: Review) -> None:
    mark(rv, PEN_YEAR)
    sam = create_curator(rv.c, "sam@example.test", ["compliance"])
    assert rv.post(rv.about(PEN_YEAR), "ask", person_id=sam).status_code == 200
    now = mark(rv, PEN_YEAR, False)
    assert now["asked"] or "sam" in (now["note"] or "")


def test_question_survives_when_a_model_sets_its_wording_aside(rv: Review) -> None:
    sam, t = ask_sam(rv, rv.about(REST))
    with rv.lib.app.state.sessionmaker() as db:
        db.execute(delete(LibraryResult))
        db.commit()

    class Aside(Model):
        def complete(self, request: Any) -> Any:
            out = super().complete(request)
            said = {k: i.text for k, i in enumerate(request.items, 1)}
            n = [k for k, x in said.items() if x == REST]
            out.output["topics"] = [
                x for x in out.output["topics"] if not any(s["from"] == n for s in x["statements"])
            ]
            out.output["set_aside"] = [{"items": n, "reason": "no_content"}]
            return out

    rv.lib.build(Aside(**PARAPHRASES))
    assert topic(rv.lib, t["id"]).status == "waiting"


def no_rows(lib: Library, choice: str = "No") -> None:
    for n in ("2024-a", "2025-b", "2025-c"):
        batch = new_batch(lib.c)
        rows = [("Is customer data encrypted at rest?", choice, ""), (f"Who signs in, {n}?", "", MFA)]
        add_file(lib.c, batch, csv_bytes(rows), f"{n}{choice}.csv", customer_name=f"{n}{choice}")
        drain(lib.c)
        confirm_waiting(lib.c, report(lib.c, batch))
        drain(lib.c)


def test_three_times_no_does_not_become_yes(lib: Library) -> None:
    no_rows(lib)
    lib.build()
    rv = Review(lib)
    page = rv.rows()
    texts = [s["text"] for x in page["items"] for s in x["statements"]]
    assert "Customer data encrypted at rest" not in texts


def test_a_decision_on_a_no_from_before_the_upgrade_is_not_asked_again(lib: Library) -> None:
    lib.setup_ai()
    no_rows(lib)
    lib.build(with_ai=False)
    [p] = [p for p in lib.statements() if "customer data" in p.proposed_statement]
    lib.decide(p, "reject")
    with lib.app.state.sessionmaker() as db:  # as 0014 leaves rows
        db.execute(update(Proposal).values(digests=[]))
        db.commit()
    lib.build(Model())
    assert [
        p.proposed_statement
        for p in lib.statements()
        if p.digests != [] and "MFA" not in p.proposed_statement
    ] == []


def test_a_decision_on_a_no_does_not_hide_a_later_yes(lib: Library) -> None:
    lib.setup_ai()
    no_rows(lib)
    lib.build(with_ai=False)
    [p] = [p for p in lib.statements() if "customer data" in p.proposed_statement]
    lib.decide(p, "history_only")
    with lib.app.state.sessionmaker() as db:  # as 0014 leaves rows
        db.execute(update(Proposal).values(digests=[]))
        db.commit()
    no_rows(lib, "Yes")
    lib.build(Model())
    left = [
        p
        for p in lib.statements()
        if "ncrypted at rest" in p.proposed_statement or "only: yes" in p.proposed_statement
    ]
    assert any(not d.endswith("|no") for p in left for d in p.digests)


def test_a_disagreement_called_scope_still_warns(three: Library) -> None:
    class Scope(Model):
        def complete(self, request: Any) -> Any:
            out = super().complete(request)
            for t in out.output["topics"]:
                if len(t["statements"]) > 1:
                    t["relation"] = "scope"
            return out

    three.setup_ai()
    three.build(Scope(**PARAPHRASES))
    rv = Review(three)
    t = rv.about(PEN_QUARTER)
    r = rv.settle(t, *[rv.choice(s, accurate=True, shareable=True) for s in t["statements"]])
    assert r.status_code == 409


def test_naming_the_customer_regroups_copies_at_once(lib: Library, db: Any) -> None:
    c = lib.c
    batch = new_batch(c)
    base = [
        (f"Question number {n} about topic {n}?", "", f"Answer number {n} says something {n}.")
        for n in range(12)
    ]
    add_file(c, batch, csv_bytes(base), "a.csv", customer_name="Same")
    add_file(
        c,
        batch,
        csv_bytes([*base[:11], ("Another?", "", "Another answer here.")]),
        "b.csv",
        customer_name="Other",
    )
    drain(c)
    confirm_waiting(c, report(c, batch))
    drain(c)

    def fams() -> int:
        db.expire_all()
        out = len(
            set(db.scalars(select(Questionnaire.family_id).where(Questionnaire.origin == "historical")))
        )
        db.rollback()
        return out

    fams()
    docs = {f["filename"]: f["id"] for f in report(c, batch)["files"]}
    r = c.post(
        "/api/history/files/customers", json={"files": [{"id": docs["b.csv"], "customer_name": "Same"}]}
    )
    assert r.status_code == 200, r.text
    after = fams()
    with lib.app.state.sessionmaker() as s:
        ingest.refresh_families(SimpleNamespace(db=s, event=lambda *a, **k: None))  # type: ignore[arg-type]
        s.commit()
    assert after == fams()


def test_a_promoted_and_accepted_answer_is_not_asked_again(lib: Library) -> None:
    once = "We rotate our service account credentials every thirty days."
    lib.add("one", MFA, once)
    lib.add("two", MFA_2)
    lib.build()
    c = lib.c
    hit = c.get("/api/history/search", params={"q": "rotate service account"}).json()["items"][0]
    r = c.post(
        "/api/history/candidates/promote",
        json={
            "answer_version_id": hit["answer_version_id"],
            "category": "operator_selected",
            "reason": "Asked often",
        },
    )
    assert r.status_code in (200, 201), r.text
    [p] = [p for p in lib.statements() if p.proposed_statement == once]
    lib.decide(p, "history_only")
    lib.add("three", once)
    lib.add("four", once)
    lib.build()
    assert [p.proposed_statement for p in lib.statements() if p.proposed_statement == once] == []


def test_bulk_does_not_overwrite_a_decision_made_meanwhile(rv: Review, monkeypatch: Any) -> None:
    """`db.get(..., with_for_update=True)` returns a row that is already loaded with its old values."""
    make = rv.lib.app.state.sessionmaker
    p = next(p for p in rv.lib.statements() if p.route != "attention" and p.kind != "conflict")
    real = normalize.decide

    def meanwhile(ctx: Any, pid: Any, *a: Any, **k: Any) -> Any:
        if k.get("bulk"):  # a colleague's decision commits between the check and the lock
            with make() as db:
                db.execute(
                    update(Proposal)
                    .where(Proposal.id == pid)
                    .values(status="accepted", revision=p.revision + 1)
                )
                db.commit()
        return real(ctx, pid, *a, **k)

    monkeypatch.setattr(normalize, "decide", meanwhile)
    rv.c.post("/api/history/candidates/bulk-decision", json={"ids": [str(p.id)], "action": "reject"})
    with make() as db:
        now = db.get(Proposal, p.id)
        assert now.status == "accepted"


def test_an_answer_marked_while_the_library_is_stored_stays_restricted(
    three: Library, monkeypatch: Any
) -> None:
    lib = three
    hit = lib.c.get("/api/history/search", params={"q": "encrypted at rest"}).json()["items"][0]
    real = topics.store
    told: list[int] = []
    marker = signed_in(lib, "marker@example.test", "compliance")

    def mark_it() -> None:
        r = marker.post(
            f"/api/history/answers/{hit['answer_version_id']}/restriction",
            json={"reason": "Synthetic", "same_wording": True},
        )
        told.append(r.status_code)

    someone = Thread(target=mark_it)

    def meanwhile(*a: Any, **k: Any) -> Any:  # the build has read what is restricted, and stores next
        someone.start()
        someone.join(1)
        return real(*a, **k)

    monkeypatch.setattr(topics, "store", meanwhile)
    assert lib.build(Model(**PARAPHRASES))["status"] == "completed"
    someone.join(30)
    assert told == [200]
    rv = Review(lib)
    other = Review(lib, signed_in(lib, "reader@example.test", "compliance"))
    shown = [s["text"] for x in other.rows()["items"] for s in x["statements"]]
    assert REST not in shown and rv.about(REST)["category"] == "kept_out"


# --- what an update may not hide --------------------------------------------------------------------------

TRAIN = "Employees complete security training."
TRAIN_ALL = "Employees and contractors complete security training."


def test_a_later_answer_that_says_it_differently_is_a_decision_of_its_own(lib: Library) -> None:
    lib.setup_ai()
    for n, more in (("2024-a", PEN_YEAR), ("2025-b", REST), ("2025-c", MFA)):
        lib.add(n, more, TRAIN)
    lib.build(Model())
    rv = Review(lib)
    t = rv.about(TRAIN)
    done = rv.settle(t, *[rv.choice(s, accurate=True, shareable=True) for s in t["statements"]]).json()
    said = "All employees complete security training."
    lib.add("2026-c", MFA_2, TRAIN_ALL, said)
    lib.add("2026-d", MFA, REST, TRAIN_ALL, said)
    together = Model(merge=[{TRAIN, TRAIN_ALL, said}])
    lib.build(together)
    now = rv.about(TRAIN_ALL)
    [s] = now["statements"]
    assert s["text"] == TRAIN_ALL and s["check"] == NEW_SINCE and now["category"] == "expert"
    assert [e["text"] for e in now["earlier"]] == [TRAIN]
    assert rv.open(done["id"])["status"] == "settled"
    assert not [x for x in rv.rows()["items"] if said in str(x)]  # says nothing else, so nobody is asked
    # Once decided, it stays decided.
    assert rv.settle(now, rv.choice(s, "history")).status_code == 200
    lib.build(together)
    assert not [x for x in rv.rows()["items"] if TRAIN_ALL in str(x)]


class SetsAside(Model):
    def complete(self, request: Any) -> Any:
        out = super().complete(request)
        n = [k for k, i in enumerate(request.items, 1) if i.text == PEN_QUARTER]
        for x in out.output["topics"]:
            x["statements"] = [s for s in x["statements"] if s["from"] != n]
        out.output["set_aside"] = [{"items": n, "reason": "unclear"}]
        return out


@pytest.mark.parametrize("asked", [True, False])
def test_an_update_does_not_take_one_side_out_of_a_disagreement(three: Library, asked: bool) -> None:
    three.add("2025-d", PEN_YEAR, MFA)
    three.build(Model(**PARAPHRASES))
    rv = Review(three)
    before = rv.about(PEN_QUARTER)
    assert before["relation"] == "conflict"
    if asked:
        ask_sam(rv, before)
    three.add("2025-e", "Visitors sign in at reception.", REST)  # so that it is read again
    three.build(SetsAside(**PARAPHRASES))
    now = rv.about(PEN_YEAR)
    assert {s["text"] for s in now["statements"]} == {PEN_YEAR, PEN_QUARTER}
    assert (now["id"], now["relation"], now["category"]) == (before["id"], "conflict", "conflict")
    assert now["status"] == ("waiting" if asked else "open")


def test_undo_leaves_alone_what_was_decided_before(rv: Review) -> None:
    p = next(p for p in rv.lib.statements() if p.proposed_statement == PEN_YEAR)
    rv.lib.decide(p, "reject")
    t = rv.about(PEN_QUARTER)
    left = [s for s in t["statements"] if s["status"] == "open"]
    t = rv.settle(t, *[rv.choice(s, "history") for s in left]).json()
    t = rv.post(t, "reopen").json()
    assert {s["text"]: s["status"] for s in t["statements"]} == {PEN_YEAR: "rejected", PEN_QUARTER: "open"}


# --- what the last independent review found ---------------------------------------------------------------


def _approved_alone(rv: Review, text: str) -> str:
    """Accepted and added to the library by itself, outside the decision (older release, or the API)."""
    p = next(p for p in rv.lib.statements() if p.proposed_statement == text)
    rv.lib.decide(p, "accept")
    r = rv.c.post(
        "/api/knowledge/from-candidate",
        json={"proposal_id": str(p.id), "revision": {"statement": text, **ANYONE}},
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_undo_keeps_the_library_statement_of_a_suggestion_decided_before(rv: Review) -> None:
    item = _approved_alone(rv, PEN_YEAR)
    t = rv.about(PEN_QUARTER)
    left = [s for s in t["statements"] if s["status"] == "open"]
    r = rv.settle(t, *[rv.choice(s, "history") for s in left])
    assert r.status_code == 200, r.text
    r = rv.post(r.json(), "reopen")
    assert r.status_code == 200, r.text
    with rv.lib.app.state.sessionmaker() as db:
        p = db.scalars(select(Proposal).where(Proposal.proposed_statement == PEN_YEAR)).first()
        got = (p.status, str(p.knowledge_item_id), rv.item(item)["status"])
    assert got == ("accepted", item, "draft"), got


@pytest.mark.parametrize("how", ["later", "settled"])
def test_undo_keeps_an_approval_given_before(rv: Review, how: str) -> None:
    """The same with an approved statement: undoing another decision must not take it out of the library."""
    item = _approved_alone(rv, PEN_YEAR)
    approve(rv.c, rv.item(item))
    assert rv.item(item)["status"] == "approved"
    t = rv.about(PEN_QUARTER)
    if how == "later":
        t = rv.post(t, "defer").json()
    else:
        t = rv.settle(t, *[rv.choice(s, "history") for s in t["statements"] if s["status"] == "open"]).json()
    assert rv.post(t, "reopen").status_code == 200
    assert rv.item(item)["status"] == "approved", rv.item(item)["status"]


def test_undo_of_later_leaves_alone_what_was_decided_before(rv: Review) -> None:
    p = next(p for p in rv.lib.statements() if p.proposed_statement == PEN_YEAR)
    rv.lib.decide(p, "reject")
    t = rv.post(rv.about(PEN_QUARTER), "defer").json()
    t = rv.post(t, "reopen").json()
    assert {s["text"]: s["status"] for s in t["statements"]} == {PEN_YEAR: "rejected", PEN_QUARTER: "open"}


def test_undo_of_an_outcome_from_before_the_change(rv: Review) -> None:
    """No DECIDED key: everything opens, as it did."""
    t = rv.about(PEN_QUARTER)
    t = rv.settle(t, *[rv.choice(s, "history") for s in t["statements"]]).json()
    with rv.lib.app.state.sessionmaker() as db:
        row = db.scalars(select(LibraryTopic).where(LibraryTopic.status == "settled")).one()
        db.execute(
            update(LibraryTopic)
            .where(LibraryTopic.id == row.id)
            .values(outcome={k: v for k, v in row.outcome.items() if k != "decided"})
        )
        db.commit()
    t = rv.post(t, "reopen").json()
    assert {s["status"] for s in t["statements"]} == {"open"}


def _trained(lib: Library) -> tuple[Review, Model]:
    lib.setup_ai()
    for n, more in (("2024-a", PEN_YEAR), ("2025-b", REST), ("2025-c", MFA)):
        lib.add(n, more, TRAIN)
    lib.build(Model())
    rv = Review(lib)
    t = rv.about(TRAIN)
    assert (
        rv.settle(t, *[rv.choice(s, accurate=True, shareable=True) for s in t["statements"]]).status_code
        == 200
    )
    return rv, Model()


def test_what_was_decided_about_a_later_answer_covers_its_paraphrases(lib: Library) -> None:
    rv, _ = _trained(lib)
    lib.add("2026-c", MFA_2, TRAIN_ALL)
    lib.add("2026-d", PEN_YEAR, TRAIN_ALL)
    lib.build(Model(merge=[{TRAIN, TRAIN_ALL}]))
    now = rv.about(TRAIN_ALL)
    assert (
        rv.settle(
            now, *[rv.choice(s, accurate=True, shareable=True) for s in now["statements"]], both_hold=True
        ).status_code
        == 200
    )
    # The same claim again, in other words.
    again = "Employees and contractors take security training."
    lib.add("2027-a", REST, again)
    lib.build(Model(merge=[{TRAIN, TRAIN_ALL, again}]))
    open_ = [s["text"] for x in rv.rows()["items"] for s in x["statements"]]
    assert again not in open_, "asked again although the same claim was decided"


def test_two_later_answers_that_disagree_are_not_one_statement_without_a_remark(lib: Library) -> None:
    rv, _ = _trained(lib)
    only = "Only employees complete security training."
    lib.add("2026-c", MFA_2, TRAIN_ALL)
    lib.add("2026-d", PEN_YEAR, only)
    lib.build(Model(merge=[{TRAIN, TRAIN_ALL, only}]))
    found = [
        s
        for x in rv.rows()["items"]
        for s in rv.open(x["id"])["statements"]
        if {TRAIN_ALL, only} <= {w["text"] for w in s["wordings"]}
    ]
    assert not found or any("only" in n or "contractors" in n for s in found for n in s["notes"])


def test_lifting_a_mark_restores_every_decision_it_touched(lib: Library) -> None:
    """A mark on a decided sentence now also closes later answers; lifting it has to undo all of that."""
    lib.setup_ai()
    for n, more in (("2025-b", PEN_YEAR), ("2025-c", PEN_QUARTER), ("2025-d", MFA_2)):
        lib.add(n, MFA, more)
    lib.build(Model())
    rv = Review(lib)
    t = rv.about(MFA)
    assert rv.settle(t, *(rv.choice(s, "history") for s in t["statements"])).status_code == 200
    both = f"{MFA} {REST}"
    for n, more in (
        ("2026-e", "Visitors sign in."),
        ("2026-f", "Doors are locked."),
        ("2026-g", "Keys are kept."),
    ):
        lib.add(n, both, more)
    lib.build(Model())
    before = rv.about(REST)
    mark(rv, MFA)
    assert rv.about(REST)["category"] == "kept_out"
    mark(rv, MFA, on=False)
    after = rv.about(REST)
    assert (after["category"], after["status"]) == (before["category"], before["status"])


def test_later_is_stable_while_nobody_decides(lib: Library) -> None:
    rv, _ = _trained(lib)
    lib.add("2026-c", MFA_2, TRAIN_ALL)
    m = Model(merge=[{TRAIN, TRAIN_ALL}])
    lib.build(m)
    first = rv.about(TRAIN_ALL)
    for _ in range(2):
        lib.add(f"2026-x{_}", REST)
        lib.build(m)
    now = rv.about(TRAIN_ALL)
    assert now["id"] == first["id"] and len([x for x in rv.rows()["items"] if TRAIN_ALL in str(x)]) == 1


def test_undo_of_a_later_answer_keeps_the_approval_it_was_compared_with(lib: Library) -> None:
    """Only buttons of this release: approve, import, update, decide the later answer, undo that."""
    rv, _ = _trained(lib)
    with lib.app.state.sessionmaker() as db:
        item = str(
            db.scalars(
                select(Proposal.knowledge_item_id).where(
                    Proposal.proposed_statement == TRAIN, Proposal.knowledge_item_id.is_not(None)
                )
            ).one()
        )
    if rv.item(item)["status"] != "approved":
        approve(rv.c, rv.item(item))
    lib.add("2026-c", MFA_2, TRAIN_ALL)
    lib.build(Model(merge=[{TRAIN, TRAIN_ALL}]))
    now = rv.about(TRAIN_ALL)
    left = [s for s in now["statements"] if s["status"] == "open"]
    r = rv.settle(now, *[rv.choice(s, accurate=True, shareable=True) for s in left], both_hold=True)
    assert r.status_code == 200, r.text
    r = rv.post(r.json(), "reopen")
    assert r.status_code == 200, r.text
    assert rv.item(item)["status"] == "approved", rv.item(item)["status"]


def test_undo_after_the_upgrade_keeps_what_the_earlier_release_approved(rv: Review) -> None:
    """The earlier release had no decisions: every suggestion was accepted, drafted and approved by itself.
    The first update puts such a suggestion and open ones under one decision; undoing that takes it out."""
    item = _approved_alone(rv, PEN_YEAR)
    approve(rv.c, rv.item(item))
    with rv.lib.app.state.sessionmaker() as db:  # as migration 0012 and later leave it: no topics yet
        db.execute(update(Proposal).values(topic_id=None))
        db.query(LibraryTopic).delete()
        db.commit()
    rv.lib.add("2026-z", PEN_QUARTER)
    rv.lib.build(Model(together=[{PEN_YEAR, PEN_QUARTER}]))
    t = rv.about(PEN_QUARTER)
    left = [s for s in t["statements"] if s["status"] == "open"]
    r = rv.settle(t, *[rv.choice(s, "history") for s in left])
    assert r.status_code == 200, r.text
    r = rv.post(r.json(), "reopen")
    assert rv.item(item)["status"] == "approved", rv.item(item)["status"]


def test_undo_after_going_back_and_forward_keeps_the_approval(rv: Review) -> None:
    """railway.md 2b: on the earlier release a suggestion is accepted, drafted and approved by itself;
    after going forward and updating, the rest of its decision is settled, and that is undone."""
    item = _approved_alone(rv, PEN_YEAR)
    approve(rv.c, rv.item(item))
    rv.lib.add("2026-z", REST)
    rv.lib.build(Model(together=[{PEN_YEAR, PEN_QUARTER}]))
    t = rv.about(PEN_QUARTER)
    r = rv.settle(t, *[rv.choice(s, "history") for s in t["statements"] if s["status"] == "open"])
    assert r.status_code == 200, r.text
    r = rv.post(r.json(), "reopen")
    assert rv.item(item)["status"] == "approved", rv.item(item)["status"]


def test_undo_after_a_mark_was_lifted_keeps_the_approval(rv: Review) -> None:
    """Only buttons of this release: settle, mark one side restricted, lift that, settle it again, undo."""
    t = rv.about(PEN_QUARTER)
    r = rv.settle(
        t,
        *[
            rv.choice(s, accurate=True, shareable=True) if s["text"] == PEN_YEAR else rv.choice(s, "history")
            for s in t["statements"]
        ],
    )
    assert r.status_code == 200, r.text
    with rv.lib.app.state.sessionmaker() as db:
        item = str(
            db.scalars(
                select(Proposal.knowledge_item_id).where(
                    Proposal.proposed_statement == PEN_YEAR, Proposal.knowledge_item_id.is_not(None)
                )
            ).one()
        )
    if rv.item(item)["status"] != "approved":
        approve(rv.c, rv.item(item))
    mark(rv, PEN_QUARTER)
    mark(rv, PEN_QUARTER, on=False)
    t = rv.about(PEN_QUARTER)
    left = [s for s in t["statements"] if s["status"] == "open"]
    if left:
        t = rv.settle(t, *[rv.choice(s, "history") for s in left]).json()
        r = rv.post(t, "reopen")
        print("after the undo:", [(s["text"], s["status"]) for s in r.json()["statements"]])
        assert rv.item(item)["status"] == "approved", rv.item(item)["status"]
