"""Stored restriction state for historical material (M3.1 completion).

Authorization is separate from classification:
- Seeing historical material at all needs the curation grant (sqp.core.authz.GRANTS).
- Seeing restricted material additionally needs the restricted-access grant, for everyone, admins
  included.
- The classifier (the engine's lexicon) only ever *adds* restriction. It never grants access, never
  clears a restriction, and is not consulted to authorize disclosure or model transmission.
- An answer that has not been classified (no `answer_restrictions` row) counts as restricted.
- Flags are sticky. A newer classifier that no longer recognizes some wording does not clear them;
  only an authorized person does, with a reason, and the cleared flags are recorded so that no later
  run re-adds the same flags.
- A person marks a *sentence* as restricted, through the suggestion that holds it. The mark is kept on every
  past answer that says it, with the sentence it is about, so lifting one mark never opens an answer that
  another mark, or another sentence, keeps closed. A new answer that says a marked sentence is closed too.
- Classification is versioned by classifier version and content digest, so unchanged sources are not
  re-read on every run or every view.
"""

from __future__ import annotations

import hashlib
import inspect
import uuid
from collections.abc import Collection, Iterable, Mapping
from functools import lru_cache
from typing import Any

from sqlalchemy import ColumnElement, Select, false, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from sqp.history import keys
from sqp.models import (
    AnswerRestriction,
    AnswerVersion,
    LibraryTopic,
    ProcessingHold,
    Proposal,
    ProposalSource,
    Question,
    Questionnaire,
)
from sqp.models._types import utcnow
from sqp.normalization import features
from sqp.normalization.engine import answer_keys
from sqp.normalization.features import extract
from sqp.normalization.text import digest, split_claims
from sqp.questionnaires.common import Ctx, ServiceError, not_found

RESTRICTED_FLAGS = frozenset({"sensitive", "customer_commitment", "possible_gap", "manual"})
INACTIVE_STATUSES = ("superseded", "merged")


@lru_cache(maxsize=1)
def classifier_version() -> str:
    """Changes whenever the lexicon or feature extraction changes (hash of that module's source)."""
    src = inspect.getsource(features)
    return "lex-" + hashlib.sha256(src.encode()).hexdigest()[:16]


def content_digest(choice: str | None, text: str | None, customer: str | None) -> str:
    return hashlib.sha256(f"{choice or ''}\x00{text or ''}\x00{customer or ''}".encode()).hexdigest()


def text_flags(text: str | None, customer: str | None) -> set[str]:
    """Restricted flags the lexicon reads from wording alone. An aid, never an authorization."""
    if not (text or "").strip():
        return set()
    return set(RESTRICTED_FLAGS & set(extract(text or "", customer=customer).flags))


def _effective(row: AnswerRestriction) -> bool:
    return row.manual == "restricted" or bool(set(row.flags) - set(row.cleared_flags))


def can_see_restricted(ctx: Ctx) -> bool:
    return ctx.principal.restricted_access


def decided_elsewhere(ctx: Ctx) -> ColumnElement[bool]:
    """Decisions this person can't make: a past answer behind one of the statements is restricted, and using
    the statement takes access to everything it rests on. They are listed with the restricted ones from the
    start, rather than refused after the work of deciding is done."""
    if can_see_restricted(ctx):
        return false()
    live = (Proposal.topic_id.is_not(None), Proposal.status.notin_(INACTIVE_STATUSES))
    # No row: not classified yet, which counts as restricted.
    closed = or_(AnswerRestriction.answer_version_id.is_(None), AnswerRestriction.restricted)
    row = AnswerRestriction.answer_version_id
    return or_(
        LibraryTopic.id.in_(
            select(Proposal.topic_id)
            .join(ProposalSource, ProposalSource.proposal_id == Proposal.id)
            .outerjoin(AnswerRestriction, row == ProposalSource.answer_version_id)
            .where(*live, closed)
        ),
        LibraryTopic.id.in_(
            select(Proposal.topic_id)
            .outerjoin(AnswerRestriction, row == Proposal.wording_source_id)
            .where(*live, Proposal.wording_source_id.is_not(None), closed)
        ),
    )


def lock(db: Session) -> None:
    """One at a time: marking or lifting a restriction, and an analysis that carries restrictions over to new
    suggestions. Otherwise a mark made meanwhile would stay behind on what the analysis replaces. Taken
    before any decision, answer or questionnaire family is locked; held until the transaction ends."""
    db.execute(text("select pg_advisory_xact_lock(hashtext('sqp.history_restrictions'))"))


# --- Classification ---------------------------------------------------------------------------------


def classify_answers(db: Session, answer_ids: Iterable[uuid.UUID] | None = None) -> int:
    """Classify historical answers that are new, changed or classified by an older classifier.

    Returns the number of answers (re)classified. Unchanged answers are skipped, so a run over a large
    history only reads what is new.
    """
    version = classifier_version()
    stmt = (
        select(
            AnswerVersion.id,
            AnswerVersion.choice,
            AnswerVersion.text,
            Questionnaire.customer_name,
            AnswerRestriction.answer_version_id,
            AnswerRestriction.classifier_version,
            AnswerRestriction.content_digest,
        )
        .join(Question, Question.id == AnswerVersion.question_id)
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
        .outerjoin(AnswerRestriction, AnswerRestriction.answer_version_id == AnswerVersion.id)
        .where(AnswerVersion.origin == "historical")
    )
    ids = None if answer_ids is None else list(answer_ids)
    if ids is not None:
        if not ids:
            return 0
        stmt = stmt.where(AnswerVersion.id.in_(ids))
    fresh: list[dict[str, Any]] = []
    todo = [
        (av_id, answer, customer, known, d)
        for av_id, choice, answer, customer, known, ver, dig in db.execute(stmt).all()
        if (d := content_digest(choice, answer, customer)) != dig or ver != version
    ]
    if todo:
        lock(db)
    for av_id, answer, customer, known, d in todo:
        found = text_flags(answer, customer)
        if known is None:
            fresh.append(
                {
                    "answer_version_id": av_id,
                    "flags": sorted(found),
                    "cleared_flags": [],
                    "restricted": bool(found),
                    "classifier_version": version,
                    "content_digest": d,
                    "updated_at": utcnow(),
                }
            )
        else:
            add_flags(db, {av_id: found}, version=version, digest=d)
    # First classifications are written together. A row someone created meanwhile (a manual mark) wins; it
    # carries no classifier version, so the next run classifies it.
    for i in range(0, len(fresh), 1000):
        db.execute(
            pg_insert(AnswerRestriction)
            .values(fresh[i : i + 1000])
            .on_conflict_do_nothing(index_elements=["answer_version_id"])
        )
    if fresh:
        mark_alike(db, [f["answer_version_id"] for f in fresh])
    return len(todo)


def add_flags(
    db: Session,
    flags_by_answer: dict[uuid.UUID, set[str]],
    *,
    version: str | None = None,
    digest: str | None = None,
) -> int:
    """Add restriction flags (never remove). Flags an authorized person cleared stay cleared.
    With `version`/`digest`, also records that the answer was classified. Returns rows that changed
    effective state."""
    changed = 0
    for av_id, new in flags_by_answer.items():
        existing = db.get(AnswerRestriction, av_id)
        row = existing or _ensure_row(db, av_id)
        was = row.restricted if existing is not None else None
        merged = set(row.flags) | (set(new) & RESTRICTED_FLAGS)
        if merged != set(row.flags):
            row.flags = sorted(merged)
            row.updated_at = utcnow()
        if version is not None:
            row.classifier_version = version
            row.content_digest = digest
        row.restricted = _effective(row)
        if was is not row.restricted:
            changed += 1
    db.flush()
    return changed


def _ensure_row(db: Session, av_id: uuid.UUID) -> AnswerRestriction:
    """The answer's row, created if missing. Insert-or-ignore, so a concurrent run and mark cannot
    collide on the primary key."""
    row = db.get(AnswerRestriction, av_id)
    if row is None:
        db.execute(
            pg_insert(AnswerRestriction)
            .values(answer_version_id=av_id, flags=[], cleared_flags=[], restricted=True, updated_at=utcnow())
            .on_conflict_do_nothing(index_elements=["answer_version_id"])
        )
        row = db.get(AnswerRestriction, av_id)
        assert row is not None
    return row


# --- Reading ------------------------------------------------------------------------------------------


def restricted_answer_ids(db: Session, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """Answers among `ids` that a viewer without restricted access must not see. Unclassified answers
    (no row) are included: unknown is not permission."""
    wanted = set(ids)
    if not wanted:
        return set()
    visible = set(
        db.scalars(
            select(AnswerRestriction.answer_version_id).where(
                AnswerRestriction.answer_version_id.in_(wanted), AnswerRestriction.restricted.is_(False)
            )
        )
    )
    return wanted - visible


def visible_answers() -> Select[Any]:
    """Ids of historical answers a viewer without restricted access may see: classified and not
    restricted. Searches filter on this *before* matching, counting and paging."""
    return select(AnswerRestriction.answer_version_id).where(AnswerRestriction.restricted.is_(False))


def state_out(row: AnswerRestriction | None, show_flags: bool) -> dict[str, Any]:
    if row is None:
        return {"restricted": True, "classified": False, "manual": None, "flags": [], "cleared_flags": []}
    return {
        "restricted": row.restricted,
        "classified": row.classifier_version is not None,
        "manual": row.manual,
        "flags": sorted(row.flags) if show_flags else [],
        "cleared_flags": sorted(row.cleared_flags) if show_flags else [],
        "reason": row.reason if show_flags else None,
        "log": [{k: v for k, v in e.items() if k != "wordings"} for e in row.log or []] if show_flags else [],
    }


# --- Authorized changes ---------------------------------------------------------------------------------


def _historical_answer(db: Session, av_id: uuid.UUID) -> AnswerVersion:
    av = db.get(AnswerVersion, av_id)
    if av is None or av.origin != "historical":
        raise not_found("Historical answer")
    return av


def _log(
    row: AnswerRestriction,
    actor: uuid.UUID | None,
    action: str,
    reason: str,
    p: Proposal | None = None,
    wordings: Collection[str] = (),
) -> None:
    entry: dict[str, Any] = {
        "action": action,
        "reason": reason.strip()[:1000] or None,
        "by": str(actor) if actor else None,
        "at": utcnow().isoformat(),
    }
    if p is not None:
        entry["via"] = p.display_id
    if wordings:
        entry["wordings"] = sorted(wordings)
    row.log = [*(row.log or []), entry]  # reassigned: append-only, and change-tracked


THE_ANSWER = "answer"  # a mark made on the past answer itself rather than on a sentence


def _about(db: Session, entry: Mapping[str, Any]) -> set[str]:
    """What an entry of the log is about: THE_ANSWER, or the keys of sentences."""
    if entry.get("wordings"):
        return set(entry["wordings"])
    if entry.get("via"):  # written before the sentences were recorded with it
        p = db.scalar(select(Proposal).where(Proposal.display_id == entry["via"]))
        if p is not None:
            return keys.of(db, p) or {THE_ANSWER}
    return {THE_ANSWER}


def _marks(db: Session, row: AnswerRestriction) -> tuple[set[str], set[str]]:
    """(marks that stand, marks that keep this answer closed), each THE_ANSWER or the key of a sentence.

    A mark on a sentence is lifted only for that sentence. When a person says that this one answer isn't
    restricted, the answer opens, and the sentences stay marked."""
    standing: set[str] = set()
    closing: set[str] = set()
    log = row.log or []
    if row.manual and not any(e["action"] == "marked" for e in log):  # marked before there was a log
        standing, closing = {THE_ANSWER}, {THE_ANSWER}
    for e in log:
        about = _about(db, e)
        if e["action"] == "marked":
            standing |= about
            closing |= about
        elif about == {THE_ANSWER}:
            standing.discard(THE_ANSWER)
            closing.clear()
        else:
            standing -= about
            closing -= about
    return standing, closing


def _with_marks(db: Session) -> list[AnswerRestriction]:
    return list(
        db.scalars(
            select(AnswerRestriction)
            .where(AnswerRestriction.log != [])
            .order_by(AnswerRestriction.answer_version_id)
        )
    )


def marked_wordings(db: Session) -> set[str]:
    """The sentences that people marked as restricted, wherever they are said."""
    return {w for r in _with_marks(db) for w in _marks(db, r)[0]} - {THE_ANSWER}


def _close(row: AnswerRestriction, actor: uuid.UUID | None, reason: str) -> None:
    row.manual = "restricted"
    row.reason = reason.strip()[:1000] or None
    row.updated_by = actor
    row.updated_at = utcnow()
    row.restricted = True


def _mark(
    ctx: Ctx, av_id: uuid.UUID, reason: str, p: Proposal | None = None, wordings: Collection[str] = ()
) -> tuple[AnswerRestriction, int]:
    db = ctx.db
    _ensure_row(db, av_id)
    db.flush()
    row = db.get(AnswerRestriction, av_id, with_for_update=True, populate_existing=True)
    assert row is not None
    _close(row, ctx.principal.person_id, reason)
    _log(row, ctx.principal.person_id, "marked", reason, p, wordings)
    return row, _spread(db, av_id)


def _spread(db: Session, av_id: uuid.UUID) -> int:
    """A suggestion that rests on a closed answer is restricted too."""
    touched = 0
    for p in db.scalars(
        select(Proposal)
        .join(ProposalSource, ProposalSource.proposal_id == Proposal.id)
        .where(ProposalSource.answer_version_id == av_id, Proposal.status.notin_(INACTIVE_STATUSES))
        .distinct()
    ):
        if "manual" not in p.flags:
            p.flags = sorted(set(p.flags) | {"manual"})
            p.cleared_flags = sorted(set(p.cleared_flags) - {"manual"})
            touched += 1
    return touched


def mark_alike(db: Session, answers: Collection[uuid.UUID] | None = None) -> int:
    """Close the past answers that say a marked sentence and were not known to when it was marked: all of
    them, or only `answers`. One that a person opened on purpose stays open."""
    marked = marked_wordings(db)
    if not marked or answers is not None and not answers:
        return 0
    stmt = (
        select(AnswerVersion.id, Question.text, AnswerVersion.choice, AnswerVersion.text)
        .join(Question, Question.id == AnswerVersion.question_id)
        .where(AnswerVersion.origin == "historical")
        .order_by(AnswerVersion.id)
    )
    if answers is not None:
        stmt = stmt.where(AnswerVersion.id.in_(list(answers)))
    closed = 0
    for av_id, question, choice, answer in db.execute(stmt).all():
        about = answer_keys(question, choice, answer) & marked
        if not about:
            continue
        row = _ensure_row(db, av_id)
        if about <= _marks(db, row)[0]:
            continue
        reason = "Says the same as a statement that was marked as restricted"
        _close(row, None, reason)
        _log(row, None, "marked", reason, wordings=about)
        _spread(db, av_id)
        closed += 1
    db.flush()
    return closed


def saying(db: Session, proposal_id: uuid.UUID) -> list[uuid.UUID]:
    """Every past answer that says one of a suggestion's sentences, whether or not it is among its sources:
    one that came in later, or one behind a sentence that had been decided before."""
    p = db.get(Proposal, proposal_id)
    own = keys.of(db, p) if p is not None else set()
    rows = db.execute(
        select(AnswerVersion.id, Question.text, AnswerVersion.choice, AnswerVersion.text)
        .join(Question, Question.id == AnswerVersion.question_id)
        .where(AnswerVersion.origin == "historical")
        .order_by(AnswerVersion.id)
    )
    return [i for i, question, choice, text in rows if answer_keys(question, choice, text) & own]


def unreadable_wordings(db: Session) -> set[str]:
    """Sentences no AI may read, whichever past answer they are taken from: those of a suggestion that is
    marked as restricted, and of one that somebody put on hold."""
    out = marked_wordings(db)
    for p in db.scalars(
        select(Proposal).where(Proposal.status.notin_(INACTIVE_STATUSES), Proposal.flags.contains(["manual"]))
    ):
        out |= keys.of(db, p)
    latest: dict[tuple[str, uuid.UUID], bool] = {}
    for h in db.scalars(
        select(ProcessingHold)
        .where(ProcessingHold.subject_kind.in_(("proposal", "cluster")))
        .order_by(ProcessingHold.seq)
    ):
        latest[(h.subject_kind, h.subject_id)] = h.active
    for (kind, sid), active in latest.items():
        if active and kind == "proposal" and (held := db.get(Proposal, sid)):
            out |= keys.of(db, held)
        elif active and kind == "cluster":
            out |= {k for m in keys.members(db, [sid]).get(sid, ()) for k in (m.key, *m.now)}
    return out


def _clear(ctx: Ctx, row: AnswerRestriction, reason: str, p: Proposal | None = None) -> list[str]:
    """Lift a mark and what the classifier found: for the whole answer, or only for what `p` says in it."""
    db = ctx.db
    own = keys.of(db, p) if p is not None else set()
    found = set(row.flags)
    if p is not None:
        found &= set(p.flags)
        found -= _said_otherwise(db, row.answer_version_id, p, own)
    was_closed = _marks(db, row)[1]  # read while the log says what it is about
    row.cleared_flags = sorted(found | set(row.cleared_flags))
    _log(row, ctx.principal.person_id, "cleared", reason, p, own)
    row.manual = "restricted" if was_closed and _marks(db, row)[1] else None
    row.reason = reason.strip()[:1000]
    row.updated_by = ctx.principal.person_id
    row.updated_at = utcnow()
    row.restricted = _effective(row)
    return list(row.cleared_flags)


def _said_otherwise(db: Session, av_id: uuid.UUID, p: Proposal, own: Collection[str]) -> set[str]:
    """What the classifier finds in the other sentences of this answer and nobody has cleared there."""
    row = db.execute(
        select(AnswerVersion.text, Questionnaire.customer_name)
        .join(Question, Question.id == AnswerVersion.question_id)
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
        .where(AnswerVersion.id == av_id)
    ).one()
    cleared: dict[str, set[str]] = {}
    for other in db.scalars(
        select(Proposal)
        .join(ProposalSource, ProposalSource.proposal_id == Proposal.id)
        .where(
            ProposalSource.answer_version_id == av_id,
            Proposal.status.notin_(INACTIVE_STATUSES),
            Proposal.id != p.id,
        )
        .distinct()
    ):
        for w in keys.of(db, other):
            cleared.setdefault(w, set()).update(other.cleared_flags)
    return {
        f
        for c in split_claims(row.text or "")
        if (k := digest(c)) not in own
        for f in text_flags(c, row.customer_name) - cleared.get(k, set())
    }


def _lift_spread(ctx: Ctx, answers: Iterable[uuid.UUID]) -> list[Proposal]:
    """Marking spreads to every suggestion that shares an answer. Once nothing keeps its answers closed and
    no sentence of its own is marked, such a suggestion loses its mark too. One whose mark can't be traced
    keeps it; what the classifier found always stays. The caller holds their decisions."""
    db = ctx.db
    lifted = []
    for p in db.scalars(
        select(Proposal)
        .join(ProposalSource, ProposalSource.proposal_id == Proposal.id)
        .where(ProposalSource.answer_version_id.in_(list(answers)), Proposal.status.notin_(INACTIVE_STATUSES))
        .distinct()
        .order_by(Proposal.id)
    ).all():
        if "manual" not in p.flags:
            continue
        rows = [db.get(AnswerRestriction, a) for a in _source_answers(db, p.id)]
        if any(r is None or r.manual for r in rows):
            continue
        traced = any(e["action"] == "marked" for r in rows if r is not None for e in r.log or [])
        own = keys.of(db, p)
        if traced and not any(_marks(db, r)[0] & own for r in rows if r is not None):
            p.flags = sorted(set(p.flags) - {"manual"})
            lifted.append(p)
    return lifted


def mark_answer(ctx: Ctx, av_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """Mark a historical answer restricted. Narrows access, so any curator may do it; it propagates to
    every active candidate that rests on the answer, and later runs re-apply it to their successors."""
    _historical_answer(ctx.db, av_id)
    row, touched = _mark(ctx, av_id, reason)
    ctx.event(
        "history.restriction_marked",
        "answer_version",
        av_id,
        category="audit",
        payload={"candidates_restricted": touched},
    )
    return {
        "answer_version_id": str(av_id),
        **state_out(row, can_see_restricted(ctx)),
        "candidates_restricted": touched,
    }


def clear_answer(ctx: Ctx, av_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """Clear an answer's restriction as incorrect. Widens access: needs restricted access (checked by
    the action's grants) and a reason; the cleared flags are recorded and never re-added by a run.
    Candidates keep what was found in their wording or marked on them until they are cleared themselves."""
    if not reason.strip():
        raise ServiceError(422, "reason_required", "Say why the restriction is incorrect.")
    db = ctx.db
    _historical_answer(db, av_id)
    row = db.get(AnswerRestriction, av_id, with_for_update=True, populate_existing=True)
    if row is None or row.classifier_version is None:
        raise ServiceError(
            409, "not_classified", "This answer has not been classified yet, so there is nothing to clear."
        )
    cleared = _clear(ctx, row, reason)
    db.flush()
    lifted = _lift_spread(ctx, [av_id])
    ctx.event(
        "history.restriction_cleared",
        "answer_version",
        av_id,
        category="audit",
        payload={"cleared_flags": cleared, "candidates_cleared": len(lifted)},
    )
    return {
        "answer_version_id": str(av_id),
        **state_out(row, True),
        "candidates_cleared": [str(p.id) for p in lifted],
    }


def _source_answers(db: Session, proposal_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(ProposalSource.answer_version_id)
            .where(ProposalSource.proposal_id == proposal_id)
            .distinct()
        )
    )


def mark_candidate(
    ctx: Ctx, proposal_id: uuid.UUID, reason: str, alike: Collection[uuid.UUID] = ()
) -> dict[str, Any]:
    """Restrict a candidate. The mark is stored on every source answer (manual), so it also hides those
    answers in search and source views and survives runs that re-cluster the wording. `alike` are the other
    past answers that say the same (`saying`)."""
    db = ctx.db
    p = db.get(Proposal, proposal_id, with_for_update=True)
    if p is None or p.status in INACTIVE_STATUSES:
        raise not_found("Candidate")
    own = keys.of(db, p)
    said: dict[uuid.UUID, set[str]] = {a: set() for a in _source_answers(db, p.id)}
    for x in keys.sources(db, [p.id]).get(p.id, ()):
        said[x.answer] |= {x.key, *x.now} & own
    answers = sorted(said)
    for av_id in answers:
        _mark(ctx, av_id, reason, p, said[av_id] or own)
    mark_alike(db, alike)
    p.flags = sorted(set(p.flags) | {"manual"})
    p.cleared_flags = sorted(set(p.cleared_flags) - {"manual"})
    p.revision += 1
    ctx.event(
        "candidate.restriction_marked",
        "proposal",
        p.id,
        category="audit",
        payload={"reason_given": bool(reason.strip()), "answers_restricted": len(answers)},
    )
    return {
        "id": str(p.id),
        "flags": p.flags,
        "cleared_flags": p.cleared_flags,
        "answers_restricted": len(answers),
    }


def clear_candidate(ctx: Ctx, proposal_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """Clear a candidate's restriction as incorrect, and with it the restriction that its sentence put on
    its classified source answers (reason recorded on each). An answer stays closed while anything else
    closes it: another marked sentence, a mark on the answer, or what the classifier found in the rest of
    it. Unclassified sources stay restricted: unknown is not permission."""
    if not reason.strip():
        raise ServiceError(422, "reason_required", "Say why the restriction is incorrect.")
    db = ctx.db
    p = db.get(Proposal, proposal_id, with_for_update=True)
    if p is None or p.status in INACTIVE_STATUSES:
        raise not_found("Candidate")
    cleared_answers = still_closed = unclassified = 0
    own = keys.of(db, p)
    marked = {r.answer_version_id for r in _with_marks(db) if _marks(db, r)[0] & own}
    answers = sorted({*_source_answers(db, p.id), *marked})
    for av_id in answers:
        row = db.get(AnswerRestriction, av_id, with_for_update=True, populate_existing=True)
        if row is None or row.classifier_version is None:
            unclassified += 1
            continue
        _clear(ctx, row, reason, p)
        cleared_answers += not row.restricted
        still_closed += row.restricted
    removed = sorted(RESTRICTED_FLAGS & set(p.flags))
    p.flags = sorted(set(p.flags) - RESTRICTED_FLAGS)
    p.cleared_flags = sorted(set(p.cleared_flags) | set(removed))
    p.revision += 1
    db.flush()
    lifted = _lift_spread(ctx, answers)
    ctx.event(
        "candidate.restriction_cleared",
        "proposal",
        p.id,
        category="audit",
        payload={
            "cleared_flags": removed,
            "answers_cleared": cleared_answers,
            "answers_still_restricted": still_closed,
            "answers_still_unclassified": unclassified,
            "candidates_cleared": len(lifted),
        },
    )
    return {
        "candidates_cleared": [str(x.id) for x in lifted],
        "id": str(p.id),
        "flags": p.flags,
        "cleared_flags": p.cleared_flags,
        "answers_cleared": cleared_answers,
        "answers_still_restricted": still_closed,
        "answers_still_unclassified": unclassified,
    }
