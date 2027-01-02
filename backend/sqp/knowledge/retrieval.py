"""The only way questionnaire answering obtains knowledge (M4 → M5 interface; INV-2).

`EligibleStatement` can be constructed only here, after the full check for one questionnaire:
- the item is approved and this is its approved (current) revision;
- factual accuracy and disclosure are both approved for that revision, with separation if required;
- disclosure, NDA, customer, scope and grant conditions hold for *this* questionnaire;
- the item is fresh, has no open reverification flag and no confirmed contradiction;
- the caller may read the questionnaire and knowledge (internal access).

Processing authorization is separate: `EligibleStatement.content_item()` gives the reference an AI
feature passes to `AIGateway.invoke`, where the D27 boundary decides independently whether the
statement (and its sources) may be sent to a provider. Disclosure eligibility never implies processing
authorization, and processing authorization never implies disclosure eligibility.

The future answering pipeline must use `for_questionnaire` / `recheck` and must not query knowledge
tables or history directly (import-linter contract "Answering reads knowledge only through retrieval").
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, literal, or_, select
from sqlalchemy.orm import Session, aliased

from sqp.core.authz import Action, Principal, can
from sqp.knowledge import service
from sqp.knowledge.eligibility import GRANTABLE, Eligibility, Reason, can_view, evaluate
from sqp.knowledge.semantic import Ranker
from sqp.models import (
    AnswerRestriction,
    AnswerVersion,
    KnowledgeItem,
    KnowledgeRevision,
    KnowledgeSource,
    Question,
    Questionnaire,
)
from sqp.models._types import utcnow
from sqp.normalization.features import token_set
from sqp.normalization.text import canonical
from sqp.processing.boundary import Ref

_ISSUER = object()
log = logging.getLogger(__name__)

# Candidate discovery reads every approved item matching the query. This bound exists only to keep a
# pathological corpus from exhausting memory; reaching it is reported (`Discovery.complete = False`),
# never silent. It is far above the evaluation corpus (~3k items) and the realistic-size test.
DISCOVERY_SAFETY_BOUND = 20_000
# With semantic ranking, one place in this many of the offered statements goes to word matches.
LEXICAL_SHARE = 5


@dataclass(frozen=True, eq=False)
class EligibleStatement:
    item_id: uuid.UUID
    display_id: str
    revision_id: uuid.UUID
    rev: int
    statement: str = field(repr=False)
    limitations: str | None
    disclosure: str
    applicability: str
    questionnaire_id: uuid.UUID
    checked_at: datetime
    _issuer: object = field(default=None, repr=False, compare=False)
    # How closely it matches the query, on the scale of `Discovery.method`. For ordering and for saying
    # "a closer match cannot be used here"; never a confidence that it answers the question.
    score: float = 0.0
    # It rests on answers to this very question.
    asked_before: bool = False

    def __post_init__(self) -> None:
        if self._issuer is not _ISSUER:
            raise TypeError("EligibleStatement can only be created by sqp.knowledge.retrieval")

    def content_item(self) -> Ref:
        """The processing-boundary reference for this statement (D27 decides separately)."""
        return Ref("knowledge_revision", self.revision_id)


@dataclass(frozen=True)
class Candidate:
    """A matching approved item that is *not* eligible here, with the reasons (for the interface)."""

    item_id: uuid.UUID
    display_id: str
    revision_id: uuid.UUID
    statement: str
    eligibility: Eligibility
    disclosure: str = ""
    score: float = 0.0
    sharing_conditions: str | None = None  # what to check before allowing it for one questionnaire


@dataclass(frozen=True)
class Discovery:
    """How complete candidate discovery was, separately from the intentional ranking limit.

    `candidates` is every approved, readable item the query matched (no silent cap: discovery either
    covers the whole approved corpus or `complete` is False and `safety_bound` says why). `ranking_limit`
    is the number of results the caller asked for; `eligible_total` / `ineligible_total` show whether
    that limit actually dropped anything (`ranking_limit_applied`)."""

    candidates: int
    eligible_total: int
    ineligible_total: int
    ranking_limit: int
    ranking_limit_applied: bool
    complete: bool
    safety_bound: int
    # How the candidates were found and ordered: "lexical" (shared words) or "semantic" (meaning).
    method: str = "lexical"


@dataclass(frozen=True)
class Retrieval:
    eligible: list[EligibleStatement]
    ineligible: list[Candidate]
    discovery: Discovery | None = None


class RetrievalDenied(Exception):
    pass


def _authorized(principal: Principal) -> None:
    if not (can(principal, Action.QUESTIONNAIRE_READ) and can(principal, Action.KNOWLEDGE_READ)):
        raise RetrievalDenied("not authorized to read questionnaires and knowledge")


def _readable(db: Session, principal: Principal, item: KnowledgeItem, rev: KnowledgeRevision) -> bool:
    """The same rule as the corpus: an item whose latest or approved revision is restricted is not
    disclosed to readers without restricted access, even through its other revision."""
    if not can_view(rev.disclosure, principal.restricted_access):
        return False
    if item.latest_revision_id is None or item.latest_revision_id == rev.id:
        return True
    latest = db.get(KnowledgeRevision, item.latest_revision_id)
    return latest is None or can_view(latest.disclosure, principal.restricted_access)


def _check(
    db: Session, qn: Questionnaire, pairs: Sequence[tuple[KnowledgeItem, KnowledgeRevision]], now: datetime
) -> list[tuple[KnowledgeItem, KnowledgeRevision, Eligibility]]:
    fresh, approval_policy = service.policies(db)
    qfacts = service.questionnaire_facts(db, qn)
    appr = service.approvers(db, [r.id for _, r in pairs])
    flags = service.open_flag_counts(db, [i.id for i, _ in pairs])
    out = []
    for item, rev in pairs:
        result = evaluate(
            service.revision_facts(rev, appr.get(rev.id)),
            service.item_facts(db, item, rev, flags.get(item.id, 0)),
            qfacts,
            now,
            fresh,
            approval_policy,
        )
        out.append((item, rev, result))
    return out


def _issue(
    item: KnowledgeItem,
    rev: KnowledgeRevision,
    qn: Questionnaire,
    now: datetime,
    score: float = 0.0,
    asked_before: bool = False,
) -> EligibleStatement:
    return EligibleStatement(
        item.id,
        item.display_id,
        rev.id,
        rev.rev,
        rev.statement,
        rev.limitations,
        rev.disclosure,
        rev.applicability,
        qn.id,
        now,
        _ISSUER,
        score,
        asked_before,
    )


def _asked_before(db: Session, query: str) -> set[uuid.UUID]:
    """Items that rest on answers to this same question. Customers repeat each other's questions word for
    word, and no measure of similarity says as much. Restricted answers are left out for everyone, so the
    order tells nobody about one."""
    words = func.regexp_replace(Question.text, r"\s+", " ", "g")
    same = func.rtrim(func.lower(words), " .!;:,") == canonical(query)
    return set(
        db.scalars(
            select(KnowledgeSource.item_id)
            .join(AnswerVersion, AnswerVersion.id == KnowledgeSource.source_id)
            .join(Question, Question.id == AnswerVersion.question_id)
            .outerjoin(AnswerRestriction, AnswerRestriction.answer_version_id == AnswerVersion.id)
            .where(
                KnowledgeSource.source_type.in_(("historical_answer", "live_answer")),
                or_(AnswerVersion.origin == "live", AnswerRestriction.restricted.is_(False)),
                same,
            )
        )
    )


def _overlap(words: frozenset[str], statement: str) -> float:
    """Word overlap (Jaccard) between the question's words and a statement's."""
    other = token_set(statement)
    return len(words & other) / len(words | other) if words and other else 0.0


def _with_word_matches[P: tuple[KnowledgeItem, KnowledgeRevision]](
    ranked: list[P], words: frozenset[str], limit: int
) -> list[P]:
    """Keep one place in `LEXICAL_SHARE` of the first `limit` for the closest word matches that
    similarity of meaning ranked below the cut.

    Measured on the C1 set: an embedding places a short negative statement ("We do not offer mobile
    applications") far below the question it answers ("Do your mobile clients pin certificates?"),
    while word overlap ranks it first. `ranked` is already eligible and in similarity order."""
    keep = limit // LEXICAL_SHARE
    if not keep or len(ranked) <= limit:
        return ranked
    head, rest = ranked[: limit - keep], ranked[limit - keep :]
    scored = [(_overlap(words, pair[1].statement), n) for n, pair in enumerate(rest)]
    picks = sorted((s for s in scored if s[0] > 0), key=lambda s: (-s[0], s[1]))[:keep]
    chosen = {n for _, n in picks}
    return head + [rest[n] for _, n in picks] + [p for n, p in enumerate(rest) if n not in chosen]


def for_questionnaire(
    db: Session,
    principal: Principal,
    questionnaire_id: uuid.UUID,
    *,
    query: str | None = None,
    asked: str | None = None,
    limit: int = 20,
    include_ineligible: bool = False,
    now: datetime | None = None,
    ranker: Ranker | None = None,
) -> Retrieval:
    """Approved knowledge for one live questionnaire, ranked against `query` (all approved items when
    `query` is empty). Only the approved revision of an approved item is ever a candidate; drafts,
    suspended, archived and rejected items never are.

    Without a `ranker`, candidates are the items sharing a word with the query, ordered by deterministic
    word overlap. With one (semantic retrieval, D5), every approved item is a candidate and the order is
    similarity of meaning, with one place in five of the first `limit` kept for the closest word
    matches (`_with_word_matches`). Either way the ranking only orders: each candidate still passes
    `_check`.

    What rests on answers to this very question comes before everything else, whatever its words.
    `asked` is the question in full, where `query` is a shortened form of it."""
    _authorized(principal)
    now = now or utcnow()
    qn = db.get(Questionnaire, questionnaire_id)
    if qn is None or qn.origin != "live":
        raise RetrievalDenied("not a live questionnaire")
    rev = aliased(KnowledgeRevision)
    stmt = (
        select(KnowledgeItem, rev)
        .join(rev, rev.id == KnowledgeItem.approved_revision_id)
        .where(KnowledgeItem.status == "approved")
    )
    words = token_set(query or "")
    whole = asked or query or ""
    before = _asked_before(db, whole) if whole.strip() else set()
    semantic = ranker is not None and bool(query and query.strip())
    matched: Any = literal(True)
    if query and query.strip() and not semantic:
        tsq = func.websearch_to_tsquery("english", " OR ".join(sorted(words)) or query)
        matched = or_(
            func.to_tsvector("english", rev.statement).op("@@")(tsq),
            rev.statement.ilike(f"%{query.strip()[:200]}%"),
        )
    rows = db.execute(stmt.add_columns(matched).limit(DISCOVERY_SAFETY_BOUND + 1)).all()
    complete = len(rows) <= DISCOVERY_SAFETY_BOUND
    # The index compares raw words, so it misses terms written differently ("multi-factor
    # authentication" and "MFA"). `token_set` maps those to one term on both sides.
    pairs = [
        (i, r)
        for i, r, hit in rows[:DISCOVERY_SAFETY_BOUND]
        if (hit or i.id in before or _overlap(words, r.statement) > 0) and _readable(db, principal, i, r)
    ]

    similar = (
        ranker.similarities(db, query, [r for _, r in pairs], (qn.customer_name, qn.customer_ref))
        if ranker is not None and query and semantic
        else {}
    )

    def score(r: KnowledgeRevision) -> float:
        return similar.get(r.id, 0.0) if semantic else _overlap(words, r.statement)

    pairs.sort(key=lambda p: (p[0].id not in before, -score(p[1]), p[0].display_id))
    checked = _check(db, qn, pairs, now)
    all_eligible = [(i, r) for i, r, e in checked if e.eligible]
    if semantic:
        all_eligible = _with_word_matches(all_eligible, words, limit)
    all_ineligible = [(i, r, e) for i, r, e in checked if not e.eligible]
    eligible = [_issue(i, r, qn, now, score(r), i.id in before) for i, r in all_eligible[:limit]]
    ineligible = (
        [
            Candidate(
                i.id, i.display_id, r.id, r.statement, e, r.disclosure, score(r), r.disclosure_restrictions
            )
            for i, r, e in all_ineligible[:limit]
        ]
        if include_ineligible
        else []
    )
    discovery = Discovery(
        candidates=len(pairs),
        eligible_total=len(all_eligible),
        ineligible_total=len(all_ineligible),
        ranking_limit=limit,
        ranking_limit_applied=len(all_eligible) > limit,
        complete=complete,
        safety_bound=DISCOVERY_SAFETY_BOUND,
        method="semantic" if semantic else "lexical",
    )
    if not complete:
        log.warning("knowledge retrieval discovery reached its safety bound (%d)", DISCOVERY_SAFETY_BOUND)
    return Retrieval(eligible, ineligible, discovery)


def recheck(
    db: Session,
    principal: Principal,
    questionnaire_id: uuid.UUID,
    revision_ids: Sequence[uuid.UUID],
    now: datetime | None = None,
) -> dict[uuid.UUID, EligibleStatement | Eligibility]:
    """Re-evaluate specific revisions for one questionnaire, right before they are used (insertion,
    answer approval). A revision that is no longer the approved revision is reported ineligible."""
    _authorized(principal)
    now = now or utcnow()
    qn = db.get(Questionnaire, questionnaire_id)
    if qn is None or qn.origin != "live":
        raise RetrievalDenied("not a live questionnaire")
    out: dict[uuid.UUID, EligibleStatement | Eligibility] = {}
    pairs = []
    for rid in dict.fromkeys(revision_ids):
        r = db.get(KnowledgeRevision, rid)
        item = db.get(KnowledgeItem, r.item_id) if r else None
        if r is None or item is None:
            out[rid] = Eligibility((Reason.NOT_APPROVED,))
        elif not _readable(db, principal, item, r):
            out[rid] = Eligibility((Reason.NOT_EXTERNAL,))
        else:
            pairs.append((item, r))
    for item, r, e in _check(db, qn, pairs, now):
        out[r.id] = _issue(item, r, qn, now) if e.eligible else e
    return out


def describe(result: Retrieval) -> dict[str, Any]:
    return {
        "eligible": [
            {
                "item_id": str(s.item_id),
                "display_id": s.display_id,
                "revision_id": str(s.revision_id),
                "rev": s.rev,
                "statement": s.statement,
                "limitations": s.limitations,
                "disclosure": s.disclosure,
                "applicability": s.applicability,
                "asked_before": s.asked_before,
            }
            for s in result.eligible
        ],
        "ineligible": [
            {
                "item_id": str(c.item_id),
                "display_id": c.display_id,
                "revision_id": str(c.revision_id),
                "statement": c.statement,
                "reasons": [r.value for r in c.eligibility.reasons],
                "labels": c.eligibility.labels,
                "sharing_conditions": c.sharing_conditions,
                "allowable": bool(c.eligibility.reasons) and set(c.eligibility.reasons) <= GRANTABLE,
            }
            for c in result.ineligible
        ],
        "discovery": None
        if result.discovery is None
        else {
            "candidates": result.discovery.candidates,
            "eligible_total": result.discovery.eligible_total,
            "ineligible_total": result.discovery.ineligible_total,
            "ranking_limit": result.discovery.ranking_limit,
            "ranking_limit_applied": result.discovery.ranking_limit_applied,
            "complete": result.discovery.complete,
            "method": result.discovery.method,
        },
    }
