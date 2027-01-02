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
- Classification is versioned by classifier version and content digest, so unchanged sources are not
  re-read on every run or every view.
"""

from __future__ import annotations

import hashlib
import inspect
import uuid
from collections.abc import Iterable
from functools import lru_cache
from typing import Any

from sqlalchemy import ColumnElement, Select, false, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from sqp.models import (
    AnswerRestriction,
    AnswerVersion,
    LibraryTopic,
    Proposal,
    ProposalSource,
    Question,
    Questionnaire,
)
from sqp.models._types import utcnow
from sqp.normalization import features
from sqp.normalization.features import extract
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
    done = 0
    fresh: list[dict[str, Any]] = []
    for av_id, choice, text, customer, known, ver, dig in db.execute(stmt).all():
        d = content_digest(choice, text, customer)
        if ver == version and dig == d:
            continue
        found = text_flags(text, customer)
        done += 1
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
    return done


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
        "log": list(row.log or []) if show_flags else [],
    }


# --- Authorized changes ---------------------------------------------------------------------------------


def _historical_answer(db: Session, av_id: uuid.UUID) -> AnswerVersion:
    av = db.get(AnswerVersion, av_id)
    if av is None or av.origin != "historical":
        raise not_found("Historical answer")
    return av


def _log(row: AnswerRestriction, ctx: Ctx, action: str, reason: str, via: str | None = None) -> None:
    entry = {
        "action": action,
        "reason": reason.strip()[:1000] or None,
        "by": str(ctx.principal.person_id),
        "at": utcnow().isoformat(),
    }
    if via:
        entry["via"] = via
    row.log = [*(row.log or []), entry]  # reassigned: append-only, and change-tracked


def _mark(ctx: Ctx, av_id: uuid.UUID, reason: str, via: str | None = None) -> tuple[AnswerRestriction, int]:
    db = ctx.db
    _ensure_row(db, av_id)
    db.flush()
    row = db.get(AnswerRestriction, av_id, with_for_update=True, populate_existing=True)
    assert row is not None
    row.manual = "restricted"
    row.reason = reason.strip()[:1000] or None
    row.updated_by = ctx.principal.person_id
    row.updated_at = utcnow()
    row.restricted = True
    _log(row, ctx, "marked", reason, via)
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
    return row, touched


def _clear(ctx: Ctx, row: AnswerRestriction, reason: str, via: str | None = None) -> list[str]:
    cleared = sorted(set(row.flags) | set(row.cleared_flags))
    row.cleared_flags = cleared
    row.manual = None
    row.reason = reason.strip()[:1000]
    row.updated_by = ctx.principal.person_id
    row.updated_at = utcnow()
    row.restricted = _effective(row)
    _log(row, ctx, "cleared", reason, via)
    return cleared


def _still_marked(row: AnswerRestriction) -> bool:
    """Whether someone's mark on this answer stands. A mark made on a suggestion is lifted only there; one
    made on the answer itself by any decision that the answer isn't restricted."""
    standing: set[str | None] = set()
    for entry in row.log or []:
        if entry["action"] == "marked":
            standing.add(entry.get("via"))
        else:
            standing -= {entry.get("via"), None}
    return row.manual == "restricted" or bool(standing)


def _lift_spread(ctx: Ctx, answers: Iterable[uuid.UUID]) -> list[Proposal]:
    """Marking spreads to every suggestion that shares an answer. Once the marks on all its answers are
    lifted, such a suggestion loses its own too. One that was marked itself keeps it, and so does one whose
    mark can't be traced; what the classifier found always stays. The caller holds their decisions."""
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
        traced = any(e["action"] == "marked" for r in rows if r is not None for e in r.log or [])
        if traced and not any(r is None or _still_marked(r) for r in rows):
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
    row = db.get(AnswerRestriction, av_id, with_for_update=True)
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


def mark_candidate(ctx: Ctx, proposal_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """Restrict a candidate. The mark is stored on every source answer (manual), so it also hides those
    answers in search and source views and survives runs that re-cluster the wording."""
    db = ctx.db
    p = db.get(Proposal, proposal_id, with_for_update=True)
    if p is None or p.status in INACTIVE_STATUSES:
        raise not_found("Candidate")
    answers = _source_answers(db, p.id)
    for av_id in answers:
        _mark(ctx, av_id, reason, via=p.display_id)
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
    """Clear a candidate's restriction as incorrect, and with it the restriction of its classified
    source answers (reason recorded on each). Unclassified sources stay restricted: unknown is not
    permission."""
    if not reason.strip():
        raise ServiceError(422, "reason_required", "Say why the restriction is incorrect.")
    db = ctx.db
    p = db.get(Proposal, proposal_id, with_for_update=True)
    if p is None or p.status in INACTIVE_STATUSES:
        raise not_found("Candidate")
    cleared_answers = unclassified = 0
    answers = _source_answers(db, p.id)
    for av_id in answers:
        row = db.get(AnswerRestriction, av_id, with_for_update=True)
        if row is None or row.classifier_version is None:
            unclassified += 1
            continue
        _clear(ctx, row, reason, via=p.display_id)
        cleared_answers += 1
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
        "answers_still_unclassified": unclassified,
    }
