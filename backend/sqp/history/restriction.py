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

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from sqp.models import AnswerRestriction, AnswerVersion, Proposal, ProposalSource, Question, Questionnaire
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
    for av_id, choice, text, customer, ver, dig in db.execute(stmt).all():
        d = content_digest(choice, text, customer)
        if ver == version and dig == d:
            continue
        found = text_flags(text, customer)
        add_flags(db, {av_id: found}, version=version, digest=d)
        done += 1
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
        row = db.get(AnswerRestriction, av_id)
        if row is None:
            row = AnswerRestriction(
                answer_version_id=av_id, flags=[], cleared_flags=[], restricted=True, updated_at=utcnow()
            )
            db.add(row)
            was = None
        else:
            was = row.restricted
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
    }


# --- Authorized changes ---------------------------------------------------------------------------------


def _historical_answer(db: Session, av_id: uuid.UUID) -> AnswerVersion:
    av = db.get(AnswerVersion, av_id)
    if av is None or av.origin != "historical":
        raise not_found("Historical answer")
    return av


def mark_answer(ctx: Ctx, av_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """Mark a historical answer restricted. Narrows access, so any curator may do it; it propagates to
    every active candidate that rests on the answer."""
    db = ctx.db
    _historical_answer(db, av_id)
    row = db.get(AnswerRestriction, av_id, with_for_update=True)
    if row is None:
        add_flags(db, {av_id: set()})
        row = db.get(AnswerRestriction, av_id)
        assert row is not None
    row.manual = "restricted"
    row.reason = reason.strip()[:1000] or None
    row.updated_by = ctx.principal.person_id
    row.updated_at = utcnow()
    row.restricted = True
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
    ctx.event(
        "history.restriction_marked",
        "answer_version",
        av_id,
        category="audit",
        payload={"candidates_restricted": touched},
    )
    return {"answer_version_id": str(av_id), **state_out(row, True), "candidates_restricted": touched}


def clear_answer(ctx: Ctx, av_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """Clear an answer's restriction as incorrect. Widens access: needs restricted access (checked by
    the action's grants) and a reason; the cleared flags are recorded and never re-added by a run.
    Candidates keep their own flags until they are reviewed and cleared themselves."""
    if not reason.strip():
        raise ServiceError(422, "reason_required", "Say why the restriction is incorrect.")
    db = ctx.db
    _historical_answer(db, av_id)
    row = db.get(AnswerRestriction, av_id, with_for_update=True)
    if row is None or row.classifier_version is None:
        raise ServiceError(
            409, "not_classified", "This answer has not been classified yet, so there is nothing to clear."
        )
    cleared = sorted(set(row.flags) | set(row.cleared_flags))
    row.cleared_flags = cleared
    row.manual = None
    row.reason = reason.strip()[:1000]
    row.updated_by = ctx.principal.person_id
    row.updated_at = utcnow()
    row.restricted = _effective(row)
    ctx.event(
        "history.restriction_cleared",
        "answer_version",
        av_id,
        category="audit",
        payload={"cleared_flags": cleared},
    )
    return {"answer_version_id": str(av_id), **state_out(row, True)}


def mark_candidate(ctx: Ctx, proposal_id: uuid.UUID, reason: str) -> dict[str, Any]:
    db = ctx.db
    p = db.get(Proposal, proposal_id, with_for_update=True)
    if p is None or p.status in INACTIVE_STATUSES:
        raise not_found("Candidate")
    p.flags = sorted(set(p.flags) | {"manual"})
    p.cleared_flags = sorted(set(p.cleared_flags) - {"manual"})
    p.revision += 1
    ctx.event(
        "candidate.restriction_marked",
        "proposal",
        p.id,
        category="audit",
        payload={"reason_given": bool(reason.strip())},
    )
    return {"id": str(p.id), "flags": p.flags, "cleared_flags": p.cleared_flags}


def clear_candidate(ctx: Ctx, proposal_id: uuid.UUID, reason: str) -> dict[str, Any]:
    if not reason.strip():
        raise ServiceError(422, "reason_required", "Say why the restriction is incorrect.")
    db = ctx.db
    p = db.get(Proposal, proposal_id, with_for_update=True)
    if p is None or p.status in INACTIVE_STATUSES:
        raise not_found("Candidate")
    removed = sorted(RESTRICTED_FLAGS & set(p.flags))
    p.flags = sorted(set(p.flags) - RESTRICTED_FLAGS)
    p.cleared_flags = sorted(set(p.cleared_flags) | set(removed))
    p.revision += 1
    ctx.event(
        "candidate.restriction_cleared",
        "proposal",
        p.id,
        category="audit",
        payload={"cleared_flags": removed},
    )
    return {"id": str(p.id), "flags": p.flags, "cleared_flags": p.cleared_flags}
