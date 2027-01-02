"""Deciding topics: the guided review of suggested statements (X5).

One topic is one decision. Settling it says, for every statement in it, whether it goes into the library,
stays in past answers or is wrong. Three judgements stay separate even though they are made on one screen:

- *use this wording* turns the suggestion into a library statement (a draft, never usable by itself);
- *it is accurate* records an accuracy approval;
- *it is OK to share* records a disclosure approval.

Each is its own record with its own permission, exactly as if it had been made on the statement's page.
Settling can be undone: the statements it created are archived and the suggestions are open again."""

from __future__ import annotations

import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from itertools import combinations
from typing import Any, Literal

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from sqp.core.authz import Action, can
from sqp.core.search_terms import parse
from sqp.history import normalize, restriction, topics
from sqp.history.ingest import history_ctx
from sqp.history.restriction import RESTRICTED_FLAGS
from sqp.knowledge import read, service
from sqp.knowledge.service import RevisionInput
from sqp.models import (
    KnowledgeItem,
    KnowledgeRevision,
    LibraryTopic,
    Person,
    Proposal,
    ProposalSource,
    ScopeEntity,
)
from sqp.models._types import utcnow
from sqp.normalization import differences
from sqp.normalization import topics as wording
from sqp.normalization.text import digest
from sqp.questionnaires.common import Ctx, ServiceError, conflict, not_found

# Where a decision stood before it was settled or set aside, kept with its outcome: undoing goes back there.
BEFORE = "before"
DECIDED = "decided"  # the suggestions it was about
VIEWS = ("open", "waiting", "deferred", "settled", "kept_out")
# A rules-only analysis knows no product limits, and a model's are only suggestions: these words name
# everything, so they are not a limit.
_EVERYTHING = frozenset(
    re.findall(r"\w+", "all any every entire everything everyone general global none na company organization")
)
# "All customers" is everything; "all EU customers" is not.
_PLAIN = frozenset(
    re.findall(
        r"\w+",
        "a across and for in of on our the to we wide and customer customers data employee employees "
        "environment environments location locations office offices people plan plans platform platforms "
        "product products region regions service services staff system systems team teams tenant tenants "
        "user users",
    )
)
# The engine counts related wordings in its notes; here they stand beside the statement instead.
_SHOWN_BESIDE = re.compile(r"^\d+ related groups? in history: ")
_READS_AS = {
    "sensitive": "a technical detail such as a version or a host name",
    "customer_commitment": "a promise to one customer",
    "possible_gap": "a known gap",
}
_SHARE = {"anyone": "external", "nda": "nda", "internal": "internal"}
EXAMPLES = 6  # past answers shown per wording before "show all"


@dataclass
class Choice:
    """What a person decided about one statement of a topic."""

    id: uuid.UUID
    action: Literal["use", "history", "reject"]
    revision: int
    replaced: bool = False  # kept in past answers because another statement took its place
    input: RevisionInput | None = None
    accurate: bool = False
    shareable: bool = False


@dataclass
class Made:
    proposal: Proposal
    item: KnowledgeItem
    revision: KnowledgeRevision
    accuracy: bool = False
    disclosure: bool = False
    needs_second_person: bool = False
    input: RevisionInput = field(default_factory=lambda: RevisionInput(statement=""))


# --- Reading ----------------------------------------------------------------------------------------


def _topic(db: Session, topic_id: uuid.UUID, *, lock: bool = False) -> LibraryTopic:
    if lock:
        db.flush()  # reading it again must not undo what this request has changed
    t = db.get(LibraryTopic, topic_id, with_for_update=lock, populate_existing=lock)
    if t is None or t.status == "superseded":
        raise not_found("Topic")
    return t


def _members(db: Session, topic_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[Proposal]]:
    out: dict[uuid.UUID, list[Proposal]] = defaultdict(list)
    if topic_ids:
        rows = db.scalars(
            select(Proposal).where(
                Proposal.topic_id.in_(topic_ids), Proposal.status.notin_(normalize.INACTIVE_STATUSES)
            )
        )
        for p in rows:
            if p.topic_id is not None:
                out[p.topic_id].append(p)
    for ps in out.values():
        ps.sort(key=_by_support)
    return out


def _by_support(p: Proposal) -> tuple[int, int, str]:
    return (
        -int(p.priority.get("questionnaires", 0)),
        -int(p.priority.get("sources", p.priority.get("occurrences", 0))),
        p.display_id,
    )


def _hidden(ctx: Ctx, p: Proposal) -> bool:
    return bool(RESTRICTED_FLAGS & set(p.flags)) and not restriction.can_see_restricted(ctx)


def _decided_elsewhere(ctx: Ctx, t: LibraryTopic) -> bool:
    return bool(
        ctx.db.scalar(
            select(func.count())
            .select_from(LibraryTopic)
            .where(LibraryTopic.id == t.id, restriction.decided_elsewhere(ctx))
        )
    )


def _place(ctx: Ctx) -> Any:
    """The kind of decision, as far as this person is concerned."""
    return case((restriction.decided_elsewhere(ctx), "kept_out"), else_=LibraryTopic.category)


def _in_view(ctx: Ctx, view: str) -> Any:
    if view == "kept_out":
        return (LibraryTopic.status == "open") & (_place(ctx) == "kept_out")
    if view == "open":
        return (LibraryTopic.status == "open") & (_place(ctx) != "kept_out")
    return LibraryTopic.status == view


def _about(ctx: Ctx, q: str) -> list[Any]:
    """Decisions whose question and statements together have everything asked about.

    Someone who may not see restricted wording finds nothing through it, nor through a question that only
    restricted statements answer."""
    if re.fullmatch(r"(?i)t-\d+", q.strip()):
        return [LibraryTopic.display_id == q.strip().upper()]
    terms = parse(q)
    can_see = restriction.can_see_restricted(ctx)
    plain = ~Proposal.flags.overlap(list(RESTRICTED_FLAGS))
    live = (Proposal.topic_id.is_not(None), Proposal.status.notin_(normalize.INACTIVE_STATUSES))
    out: list[Any] = []
    if not can_see:
        out.append(LibraryTopic.id.in_(select(Proposal.topic_id).where(*live, plain)))
    for tsq in (
        [func.websearch_to_tsquery("english", terms.literal)]
        if terms.literal
        else [func.to_tsquery("english", g) for g in terms.groups]
    ):
        wording = func.coalesce(Proposal.edited_statement, Proposal.proposed_statement)
        said = select(Proposal.topic_id).where(*live, func.to_tsvector("english", wording).op("@@")(tsq))
        if not can_see:
            said = said.where(plain)
        out.append(
            or_(func.to_tsvector("english", LibraryTopic.question).op("@@")(tsq), LibraryTopic.id.in_(said))
        )
    return out


def listing(
    ctx: Ctx,
    view: str = "open",
    category: str | None = None,
    q: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    """The decisions in one view, the most useful first. Every one of them is reachable."""
    if view not in VIEWS:
        raise ServiceError(422, "bad_view", "Unknown view.")
    db = ctx.db
    where = [_in_view(ctx, view)]
    if category:
        where.append(LibraryTopic.category == category)
    if q and q.strip():
        where += _about(ctx, q)
    order = (
        (LibraryTopic.decided_at.desc().nulls_last(), LibraryTopic.display_id)
        if view == "settled"
        else (LibraryTopic.score.desc(), func.length(LibraryTopic.display_id), LibraryTopic.display_id)
    )
    total = int(db.scalar(select(func.count()).select_from(LibraryTopic).where(*where)) or 0)
    rows = list(db.scalars(select(LibraryTopic).where(*where).order_by(*order).limit(limit).offset(offset)))
    members = _members(db, [t.id for t in rows])
    people = _names(db, [t.asked_id for t in rows] + [t.decided_by for t in rows])
    return {
        "total": total,
        "offset": offset,
        "items": [_row(ctx, t, members[t.id], people) for t in rows],
        "counts": counts(ctx),
    }


def tally(ctx: Ctx) -> dict[tuple[str, str], int]:
    """How many decisions there are by status and kind, the kind as this person meets it."""
    placed = select(LibraryTopic.status, _place(ctx).label("kind")).where(LibraryTopic.status != "superseded")
    each = placed.subquery()
    rows = ctx.db.execute(
        select(each.c.status, each.c.kind, func.count()).group_by(each.c.status, each.c.kind)
    )
    return {(status, kind): n for status, kind, n in rows}


def counts(ctx: Ctx) -> dict[str, Any]:
    views: Counter[str] = Counter()
    cats: Counter[str] = Counter()
    for (status, cat), n in tally(ctx).items():
        if status == "open" and cat == "kept_out":
            views["kept_out"] += n
        else:
            views[status] += n
            if status == "open":
                cats[cat] += n
    return {"views": {v: views[v] for v in VIEWS}, "categories": dict(cats)}


def _names(db: Session, ids: Sequence[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    return dict(
        db.execute(select(Person.id, Person.display_name).where(Person.id.in_(wanted))).tuples().all()
    )


def _row(
    ctx: Ctx, t: LibraryTopic, members: Sequence[Proposal], people: dict[uuid.UUID, str]
) -> dict[str, Any]:
    hidden = [_hidden(ctx, p) for p in members]
    return {
        "id": str(t.id),
        "display_id": t.display_id,
        # The question a customer asked can itself give away what was restricted about the answer.
        "question": None if members and all(hidden) else t.question,
        "area": t.area,
        "category": t.category,
        "relation": t.relation,
        "status": t.status,
        "origin": t.origin,
        "revision": t.revision,
        "statements": [
            {
                "text": None if h else (p.edited_statement or p.proposed_statement),
                "status": p.status,
                "questionnaires": int(p.priority.get("questionnaires", 0)),
                "sources": int(p.priority.get("sources", p.priority.get("occurrences", 0))),
            }
            for p, h in zip(members, hidden, strict=True)
        ],
        "questionnaires": int(t.priority.get("questionnaires", 0)),
        "sources": int(t.priority.get("sources", t.priority.get("occurrences", 0))),
        "newest": t.priority.get("newest"),
        "note": None if any(hidden) else t.note,
        "asked": people.get(t.asked_id) if t.asked_id else None,
        "decided_by": people.get(t.decided_by) if t.decided_by else None,
        "decided_at": t.decided_at.isoformat() if t.decided_at else None,
    }


def detail(ctx: Ctx, topic_id: uuid.UUID) -> dict[str, Any]:
    """Everything needed to decide one topic: each statement with the past answers behind it, what was
    decided earlier on the subject, and what the library already says."""
    db = ctx.db
    t = _topic(db, topic_id)
    members = _members(db, [t.id])[t.id]
    hidden = {p.id for p in members if _hidden(ctx, p)}
    closed = bool(hidden) or _decided_elsewhere(ctx, t)
    shown = [p for p in members if p.id not in hidden]
    people = _names(db, [t.asked_id, t.decided_by])
    out = _row(ctx, t, members, people)
    out["asked_id"] = str(t.asked_id) if t.asked_id else None
    out["decide"] = None if hidden else (t.decide or None)
    out["closed"] = closed
    sources: dict[uuid.UUID, list[ProposalSource]] = defaultdict(list)
    for s in db.scalars(select(ProposalSource).where(ProposalSource.proposal_id.in_([p.id for p in shown]))):
        sources[s.proposal_id].append(s)
    hist = normalize._hist_context(db, list({s.answer_version_id for ss in sources.values() for s in ss}))
    private = (
        set() if restriction.can_see_restricted(ctx) else restriction.restricted_answer_ids(db, list(hist))
    )
    entities = [e for e in db.scalars(select(ScopeEntity).order_by(ScopeEntity.name)) if e.status == "active"]
    items = {
        i.id: i
        for i in db.scalars(
            select(KnowledgeItem).where(
                KnowledgeItem.id.in_([p.knowledge_item_id for p in members if p.knowledge_item_id])
            )
        )
    }
    out["statements"] = [
        {
            "id": str(p.id),
            "display_id": p.display_id,
            "revision": p.revision,
            "status": p.status,
            "route": p.route,
            "hidden": p.id in hidden,
            "flags": sorted(p.flags),
            **(
                {}
                if p.id in hidden
                else {
                    "text": p.edited_statement or p.proposed_statement,
                    "suggested": p.proposed_statement,
                    "notes": [n for n in p.notes or [] if not _SHOWN_BESIDE.match(n)],
                    "reason": p.decision_reason,
                    "reworded": bool(p.details.get("reworded")),
                    "time": p.details.get("time"),
                    "check": p.details.get("check") or None,
                    "scope": _limit(p),
                    "scope_ids": [str(e.id) for e in _matching(_limit(p), entities)],
                    "asked_about": [] if _limit(p) else _asked_about(sources[p.id], hist, entities),
                    "disclosure": _SHARE.get(str(p.details.get("share"))),
                    "wordings": _wordings(sources[p.id], hist, private),
                    "newest": p.priority.get("newest"),
                    "oldest": p.priority.get("oldest"),
                }
            ),
            "questionnaires": int(p.priority.get("questionnaires", 0)),
            "sources": int(p.priority.get("sources", p.priority.get("occurrences", 0))),
            "item": _item(ctx, items.get(p.knowledge_item_id) if p.knowledge_item_id else None),
        }
        for p in members
    ]
    out["earlier"] = _earlier(ctx, t)
    out["library"] = _library(ctx, shown, items) if t.status != "settled" else []
    out["outcome"] = _outcome(ctx, t)
    _, approvals = service.policies(db)
    out["policy"] = {
        "separate_approvers": approvals.separate_approvers,
        "separate_for": sorted(approvals.separate_for_disclosure),
    }
    me = ctx.principal
    out["can"] = {
        "decide": can(me, Action.CANDIDATE_REVIEW) and not closed,
        "add": can(me, Action.KNOWLEDGE_EDIT),
        "approve": can(me, Action.KNOWLEDGE_APPROVE),
        "manage_scopes": can(me, Action.SCOPES_MANAGE),
    }
    return out


def _outcome(ctx: Ctx, t: LibraryTopic) -> dict[str, Any]:
    """What was added, as far as this person can see it in the library."""
    made = t.outcome.get("items", [])
    shown = [x for x in made if service._visible_item(ctx, uuid.UUID(x["id"]))]
    told = {k: v for k, v in t.outcome.items() if k != BEFORE}
    return {**told, "items": shown, "hidden": len(made) - len(shown)} if made else told


def _limit(p: Proposal) -> str | None:
    scope = str(p.details.get("scope") or "").strip()
    words = set(re.findall(r"[^\W_]+", re.sub(r"(?i)\bn/a\b", "na", scope).lower()))
    return None if not words or (words & _EVERYTHING and words <= _EVERYTHING | _PLAIN) else scope


def _matching(scope: str | None, entities: Sequence[ScopeEntity]) -> list[ScopeEntity]:
    """Products and teams the workspace already knows that the suggested limit names."""
    if not scope:
        return []
    return [e for e in entities if re.search(rf"(?<!\w){re.escape(e.name)}(?!\w)", scope, re.I)]


def _asked_about(
    sources: Sequence[ProposalSource], hist: dict[uuid.UUID, dict[str, Any]], entities: Sequence[ScopeEntity]
) -> list[str]:
    """Products the questions named. "Yes, it is encrypted" to a question about one product says nothing
    about the others, so where it applies stays open until a person says so."""
    asked = {str(hist.get(s.answer_version_id, {}).get("question") or "") for s in sources}
    return sorted({e.name for q in asked for e in _matching(q, entities)})


def _wordings(
    sources: Sequence[ProposalSource], hist: dict[uuid.UUID, dict[str, Any]], private: set[uuid.UUID]
) -> list[dict[str, Any]]:
    """Past answers grouped by what they literally say, the most used wording first."""
    by: dict[str, list[ProposalSource]] = defaultdict(list)
    for s in sources:
        by[digest(s.claim_text)].append(s)
    out: list[dict[str, Any]] = []
    for group in by.values():
        group.sort(key=lambda s: str(hist.get(s.answer_version_id, {}).get("date") or ""), reverse=True)
        rows = [(s, hist.get(s.answer_version_id, {})) for s in group]
        answers = {s.answer_version_id for s in group}
        out.append(
            {
                "text": group[0].claim_text,
                "sources": len(answers),
                "questionnaires": len({h.get("family") or h.get("questionnaire") for _, h in rows}),
                "newest": next((h.get("date") for _, h in rows if h.get("date")), None),
                "examples": [
                    {
                        "hist_id": h.get("hist_id"),
                        "questionnaire": h.get("questionnaire"),
                        "title": h.get("questionnaire_title"),
                        "customer": h.get("customer"),
                        "date": h.get("date"),
                        "question": h.get("question"),
                        "answer": None if s.answer_version_id in private else h.get("answer"),
                        "choice": None if s.answer_version_id in private else h.get("choice"),
                        "restricted": s.answer_version_id in private,
                    }
                    for s, h in rows[:EXAMPLES]
                ],
            }
        )
    out.sort(key=lambda w: (-w["sources"], w["text"]))
    return out


def _item(ctx: Ctx, item: KnowledgeItem | None) -> dict[str, Any] | None:
    if item is None or not service._visible_item(ctx, item.id):
        return None
    rev = ctx.db.get(KnowledgeRevision, item.approved_revision_id or item.latest_revision_id)
    return {
        "id": str(item.id),
        "display_id": item.display_id,
        "status": item.status,
        "statement": rev.statement if rev else None,
    }


def _earlier(ctx: Ctx, t: LibraryTopic) -> list[dict[str, Any]]:
    """What was already decided on this subject, so that a new wording is judged beside it."""
    ids = [uuid.UUID(c) for c in t.context]
    if not ids:
        return []
    out = []
    rows = {p.id: p for p in ctx.db.scalars(select(Proposal).where(Proposal.id.in_(ids)))}
    for i in ids:
        p = rows.get(i)
        if p is None or p.status == "superseded" or _hidden(ctx, p):
            continue
        item = ctx.db.get(KnowledgeItem, p.knowledge_item_id) if p.knowledge_item_id else None
        out.append(
            {
                "id": str(p.id),
                "text": p.edited_statement or p.proposed_statement,
                "status": p.status,
                "reason": p.decision_reason,
                "topic_id": str(p.topic_id) if p.topic_id else None,
                "item": _item(ctx, item),
            }
        )
    return out


def _library(
    ctx: Ctx, members: Sequence[Proposal], own: dict[uuid.UUID, KnowledgeItem]
) -> list[dict[str, Any]]:
    """Statements already in the library that say the same or may disagree. Word matching only."""
    found: dict[str, dict[str, Any]] = {}
    held = read.held(ctx) if members else []
    for p in members[:6]:
        for x in read.related(ctx, p.edited_statement or p.proposed_statement, among=held, limit=4)["items"]:
            if x["label"] == "related" or uuid.UUID(x["id"]) in own:
                continue
            if x["id"] not in found or found[x["id"]]["score"] < x["score"]:
                found[x["id"]] = {**x, "about": str(p.id)}
    return sorted(found.values(), key=lambda x: -x["score"])[:5]


# --- Deciding ---------------------------------------------------------------------------------------


def _check_revision(t: LibraryTopic, revision: int) -> None:
    if revision != t.revision:
        raise conflict(
            "stale_topic",
            "This decision changed since you opened it. Here is the current state.",
            {"revision": t.revision},
        )


def _open(ctx: Ctx, t: LibraryTopic) -> list[Proposal]:
    members = [p for p in _members(ctx.db, [t.id])[t.id] if p.status in ("open", "deferred")]
    if any(_hidden(ctx, p) for p in members) or _decided_elsewhere(ctx, t):
        raise ServiceError(
            403, "restricted_content", "Part of this is restricted. Ask someone with restricted access."
        )
    return members


def settle(
    ctx: Ctx, topic_id: uuid.UUID, revision: int, choices: Sequence[Choice], both_hold: bool = False
) -> dict[str, Any]:
    """Record the decision on every open statement of a topic, in one step."""
    return detail(ctx, _settle(ctx, topic_id, revision, choices, both_hold).id)


def _settle(
    ctx: Ctx, topic_id: uuid.UUID, revision: int, choices: Sequence[Choice], both_hold: bool = False
) -> LibraryTopic:
    ctx = history_ctx(ctx)
    db = ctx.db
    t = _topic(db, topic_id, lock=True)
    _check_revision(t, revision)
    if t.status == "settled":
        raise conflict("already_settled", "This was already decided. Undo that first.")
    before = _stand(t)
    members = {p.id: p for p in _open(ctx, t)}
    by = {c.id: c for c in choices}
    if set(by) != set(members) or len(by) != len(choices):
        raise ServiceError(
            422,
            "undecided",
            "Say what happens with each statement.",
            {"statements": [str(i) for i in members]},
        )
    used = [c for c in choices if c.action == "use"]
    if used and not can(ctx.principal, Action.KNOWLEDGE_EDIT):
        raise ServiceError(403, "forbidden", "Your role can't add statements to the library.")
    if any(c.accurate or c.shareable for c in used) and not can(ctx.principal, Action.KNOWLEDGE_APPROVE):
        raise ServiceError(403, "forbidden", "Your role can't approve statements.")
    if not both_hold:
        clash = _same_place(used, db, all(x != t.relation for x in ("conflict", "strength", "time")))
        if clash:
            raise conflict(
                "statements_disagree",
                "These statements disagree and would both apply to the same thing. Limit them to different "
                "products, keep one of them, or confirm that both are true.",
                {"statements": [str(i) for i in clash]},
            )
    for c in choices:
        p = members[c.id]
        if p.status == "deferred":  # settled now, so the earlier deferral no longer holds
            normalize.decide(ctx, p.id, "reopen", revision=c.revision)
            c.revision = p.revision
        if c.action == "use":
            _accept(ctx, p, c)
        else:
            reason = "Replaced by another statement" if c.replaced else None
            normalize.decide(
                ctx,
                p.id,
                "history_only" if c.action == "history" else "reject",
                revision=c.revision,
                reason=reason,
            )
    made = [_add(ctx, members[c.id], c) for c in used]
    kinds = {"scope": "scope_difference", "single": "overlap"}
    # Answers to one question need have nothing in common, so nothing is recorded about those.
    for a, b in combinations(made, 2) if t.relation != "question" else ():
        separate = not _overlap(a.input, b.input)
        kind = "scope_difference" if separate else kinds.get(t.relation, "overlap")
        service.decide_relation(ctx, a.item.id, b.item.id, kind, f"Decided together in {t.display_id}")
    t.status, t.decided_by, t.decided_at = "settled", ctx.principal.person_id, utcnow()
    t.outcome = {
        BEFORE: before,
        DECIDED: [str(c.id) for c in choices],
        "items": [
            {
                "id": str(m.item.id),
                "display_id": m.item.display_id,
                "revision_id": str(m.revision.id),
                "candidate": str(m.proposal.id),
                "accurate": m.accuracy,
                "shareable": m.disclosure,
                "needs_second_person": m.needs_second_person,
            }
            for m in made
        ],
        "both_hold": both_hold,
    }
    t.revision += 1
    _event(ctx, "library.topic_settled", t, {"used": len(made), "of": len(choices), "both_hold": both_hold})
    db.flush()
    return t


def _accept(ctx: Ctx, p: Proposal, c: Choice) -> None:
    assert c.input is not None
    text = c.input.statement.strip()
    edited = text != p.proposed_statement.strip()
    if edited and not restriction.can_see_restricted(ctx):
        added = restriction.text_flags(text, None) - set(p.flags)
        if added:
            # It would be hidden from whoever wrote it, and could not be undone by them.
            what = (
                " and ".join(sorted(_READS_AS[f] for f in added if f in _READS_AS)) or "a restricted answer"
            )
            raise ServiceError(
                422,
                "restricted_wording",
                f"The new wording reads like {what}, which is restricted. Leave that out, or ask someone "
                "with restricted access to add it.",
                {"statements": [str(p.id)]},
            )
    normalize.decide(
        ctx,
        p.id,
        "edit_accept" if edited else "accept",
        revision=c.revision,
        statement=text if edited else None,
        reason="Chosen in review",
    )


def _add(ctx: Ctx, p: Proposal, c: Choice) -> Made:
    """The library statement for an accepted suggestion, with the approvals the person gave."""
    assert c.input is not None
    item = service.create_from_proposal(ctx, p.id, c.input)
    assert item.latest_revision_id is not None
    rev = ctx.db.get(KnowledgeRevision, item.latest_revision_id)
    assert rev is not None
    m = Made(p, item, rev, input=c.input)
    for kind, wanted in (("accuracy", c.accurate), ("disclosure", c.shareable)):
        if not wanted:
            continue
        try:
            service.decide(ctx, item.id, rev.id, kind, "approved", "Approved in review")
        except ServiceError as e:
            if e.code != "separation_required":
                raise
            m.needs_second_person = True
            continue
        if kind == "accuracy":
            m.accuracy = True
        else:
            m.disclosure = True
    return m


def _overlap(a: RevisionInput, b: RevisionInput) -> bool:
    if a.applicability == "scoped" and b.applicability == "scoped":
        return bool(set(a.scope_ids) & set(b.scope_ids))
    if a.applicability == "customer_specific" and b.applicability == "customer_specific":
        return bool({x.lower() for x in a.customer_refs} & {x.lower() for x in b.customer_refs})
    return True


def _same_place(used: Sequence[Choice], db: Session, only_clashing: bool) -> list[uuid.UUID]:
    """Statements that would both apply to the same thing and disagree. Where nobody has said that they do,
    `only_clashing` leaves it to their texts: whatever an analysis called them, two figures for one thing
    need a person who says that both are true."""
    found: set[uuid.UUID] = set()
    pairs = [(a, b) for a, b in combinations(used, 2) if a.input and b.input and _overlap(a.input, b.input)]
    known = [e.lower() for e in db.scalars(select(ScopeEntity.name))] if pairs and only_clashing else []
    for a, b in pairs:
        assert a.input is not None and b.input is not None
        texts = a.input.statement, b.input.statement
        if not only_clashing or wording.clash(*texts, differences.names(texts, known)):
            found |= {a.id, b.id}
    return sorted(found, key=str)


def _stand(t: LibraryTopic) -> dict[str, Any]:
    return {
        "status": t.status,
        "asked_id": str(t.asked_id) if t.asked_id else None,
        "note": t.note,
        "decided_by": str(t.decided_by) if t.decided_by else None,
        "decided_at": t.decided_at.isoformat() if t.decided_at else None,
        "outcome": t.outcome,
    }


def _back(ctx: Ctx, t: LibraryTopic, stood: dict[str, Any]) -> None:
    """Put a decision back where it stood: a question to someone is still a question to them."""

    def person(key: str) -> uuid.UUID | None:
        found = ctx.db.get(Person, uuid.UUID(stood[key])) if stood.get(key) else None
        return found.id if found is not None else None

    if stood.get("status") == "deferred":
        for p in _members(ctx.db, [t.id])[t.id]:
            if p.status == "open":
                normalize.decide(ctx, p.id, "defer", revision=p.revision)
    t.status, t.note = stood.get("status", "open"), stood.get("note", t.note)
    t.asked_id, t.decided_by = person("asked_id"), person("decided_by")
    at = stood.get("decided_at")
    t.decided_at = datetime.fromisoformat(at) if at else None
    t.outcome = stood.get("outcome") or {}


def ask(
    ctx: Ctx, topic_id: uuid.UUID, revision: int, person_id: uuid.UUID | None, note: str | None
) -> dict[str, Any]:
    """Park a decision until someone else has answered. Nothing about its statements changes."""
    db = ctx.db
    t = _topic(db, topic_id, lock=True)
    _check_revision(t, revision)
    if t.status == "settled":
        raise conflict("already_settled", "This was already decided. Undo that first.")
    _open(ctx, t)
    note = (note or "").strip()[:2000] or None
    if person_id is not None:
        person = db.get(Person, person_id)
        if person is None or person.status != "active":
            raise ServiceError(422, "person_not_found", "Choose an active person.")
    if person_id is None and note is None:
        raise ServiceError(422, "ask_whom", "Say whom you are asking, or what you are waiting for.")
    _reopen_deferred(ctx, t)
    t.status, t.asked_id, t.note, t.outcome = "waiting", person_id, note, {}
    t.decided_by, t.decided_at = ctx.principal.person_id, utcnow()
    t.revision += 1
    _event(ctx, "library.topic_waiting", t, {"asked": person_id is not None})
    db.flush()
    return detail(ctx, t.id)


def defer(ctx: Ctx, topic_id: uuid.UUID, revision: int, note: str | None = None) -> dict[str, Any]:
    return detail(ctx, _defer(ctx, topic_id, revision, note).id)


def _defer(ctx: Ctx, topic_id: uuid.UUID, revision: int, note: str | None = None) -> LibraryTopic:
    ctx = history_ctx(ctx)
    t = _topic(ctx.db, topic_id, lock=True)
    _check_revision(t, revision)
    if t.status == "settled":
        raise conflict("already_settled", "This was already decided. Undo that first.")
    stood = _stand(t)
    for p in _open(ctx, t):
        if p.status == "open":
            normalize.decide(ctx, p.id, "defer", revision=p.revision)
    if stood["status"] != "deferred":
        t.outcome = {BEFORE: stood}
    t.status, t.note = "deferred", (note or "").strip()[:2000] or t.note
    t.asked_id = None
    t.decided_by, t.decided_at = ctx.principal.person_id, utcnow()
    t.revision += 1
    _event(ctx, "library.topic_deferred", t, {})
    ctx.db.flush()
    return t


def _reopen_deferred(ctx: Ctx, t: LibraryTopic) -> None:
    hctx = history_ctx(ctx)
    for p in _members(ctx.db, [t.id])[t.id]:
        if p.status == "deferred":
            normalize.decide(hctx, p.id, "reopen", revision=p.revision)


def reopen(ctx: Ctx, topic_id: uuid.UUID, revision: int) -> dict[str, Any]:
    """Undo a decision, back to where it stood before. Statements it added are archived (their history stays);
    one that was changed or approved by someone since keeps the decision, because undoing it would undo their
    work too."""
    return detail(ctx, _reopen(ctx, topic_id, revision).id)


def _reopen(ctx: Ctx, topic_id: uuid.UUID, revision: int) -> LibraryTopic:
    ctx = history_ctx(ctx)
    db = ctx.db
    t = _topic(db, topic_id, lock=True)
    _check_revision(t, revision)
    if t.status == "open":
        raise conflict("already_open", "This is already open.")
    members = _members(db, [t.id])[t.id]
    if any(_hidden(ctx, p) for p in members):
        raise ServiceError(
            403, "restricted_content", "Part of this is restricted. Ask someone with restricted access."
        )
    made = {uuid.UUID(x["id"]): str(x["revision_id"]) for x in t.outcome.get("items", [])}
    # What had been decided by itself, before or beside this decision, is not part of it and stays, with
    # its statement in the library. Asking somebody decides nothing, and "Later" was about what it put off.
    # Older outcomes don't say what they were about.
    if t.status == "waiting":
        mine = set()
    elif t.status == "deferred":
        mine = {str(p.id) for p in members if p.status == "deferred"}
    else:
        mine = set(t.outcome.get(DECIDED) or (str(p.id) for p in members))
    # Drafts written from these suggestions later, outside the review, belong to the decision as well.
    later = [
        p.knowledge_item_id
        for p in members
        if p.knowledge_item_id and p.knowledge_item_id not in made and str(p.id) in mine
    ]
    for item_id, rev_id in db.execute(
        select(KnowledgeRevision.item_id, KnowledgeRevision.id).where(
            KnowledgeRevision.item_id.in_(later), KnowledgeRevision.rev == 1
        )
    ):
        made[item_id] = str(rev_id)
    for item_id, written in made.items():
        item = db.get(KnowledgeItem, item_id, with_for_update=True)
        if item is None or item.status == "archived":
            continue
        if not can(ctx.principal, Action.KNOWLEDGE_RETIRE):
            raise ServiceError(403, "forbidden", "Your role can't take statements out of the library.")
        if str(item.latest_revision_id) != written or _approved_by_others(ctx, item):
            raise conflict(
                "changed_since",
                f"{item.display_id} was changed or approved by someone since. Edit or archive it in the "
                "library instead.",
                {"item_id": str(item.id), "display_id": item.display_id},
            )
        service.archive(ctx, item_id, f"Undone in review ({t.display_id})")
    for p in members:
        if p.knowledge_item_id in made:
            p.knowledge_item_id = None
        if p.status != "open" and str(p.id) in mine:
            normalize.decide(ctx, p.id, "reopen", revision=p.revision)
    before = t.status
    _back(ctx, t, t.outcome.get(BEFORE) or {})
    if before == "waiting":
        topics.sync(db, t.id, ctx.principal.person_id)  # all of it may have been decided elsewhere meanwhile
    t.revision += 1
    _event(ctx, "library.topic_reopened", t, {"was": before, "archived": len(made)})
    db.flush()
    return t


def _approved_by_others(ctx: Ctx, item: KnowledgeItem) -> bool:
    if item.latest_revision_id is None:
        return False
    given = service.approvers(ctx.db, [item.latest_revision_id]).get(item.latest_revision_id, {})
    return any(who != str(ctx.principal.person_id) for people in given.values() for who in people)


def bulk(
    ctx: Ctx, picked: Mapping[uuid.UUID, int], action: Literal["defer", "history", "reopen"]
) -> dict[str, Any]:
    """Only what adds nothing to the library and can be undone. Statements are added one decision at a
    time, by someone who has seen them. `picked` maps each decision to the revision the person saw: one that
    somebody else has dealt with since is left as it is."""
    done: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    held = topics.hold(ctx.db, picked)
    for i, seen in picked.items():
        t = held.get(i)
        if t is None or t.status == "superseded":
            skipped.append({"id": str(i), "reason": "not_found"})
            continue
        try:
            with ctx.db.begin_nested():
                _check_revision(t, seen)
                if action == "defer":
                    _defer(ctx, i, seen)
                elif action == "reopen":
                    _reopen(ctx, i, seen)
                else:
                    if t.relation in ("conflict", "strength"):
                        raise conflict(
                            "needs_decision", "These statements disagree, so decide them one by one."
                        )
                    _settle(ctx, i, seen, [Choice(p.id, "history", p.revision) for p in _open(ctx, t)])
        except ServiceError as e:
            skipped.append({"id": str(i), "display_id": t.display_id, "reason": e.code, "message": e.message})
            continue
        done.append({"id": str(i), "revision": t.revision})
    return {"done": done, "skipped": skipped}


def _topic_id(db: Session, proposal_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(select(Proposal.topic_id).where(Proposal.id == proposal_id))


def _decision(db: Session, proposal_id: uuid.UUID) -> dict[str, str] | None:
    """Where a suggestion is now: marking and clearing move it."""
    own = _topic_id(db, proposal_id)
    t = db.get(LibraryTopic, own) if own else None
    return {"id": str(t.id), "status": t.status} if t is not None else None


def mark_restricted(ctx: Ctx, proposal_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """Marks the suggestion and the answers it rests on, and with them every suggestion that shares one."""
    restriction.lock(ctx.db)
    answers = select(ProposalSource.answer_version_id).where(ProposalSource.proposal_id == proposal_id)
    alike = restriction.saying(ctx.db, proposal_id)
    near = topics.resting_on(ctx.db, [*ctx.db.scalars(answers), *alike])
    held = topics.hold(ctx.db, [*near, _topic_id(ctx.db, proposal_id)])
    out = restriction.mark_candidate(ctx, proposal_id, reason, alike)
    for i in held:
        topics.part(ctx.db, i)
    return {**out, "decision": _decision(ctx.db, proposal_id)}


def mark_answers(ctx: Ctx, answers: Sequence[uuid.UUID], reason: str) -> dict[str, Any]:
    """Marks past answers with the same wording. Returns the state of the first."""
    restriction.lock(ctx.db)
    held = topics.hold(ctx.db, topics.resting_on(ctx.db, answers))
    out = [restriction.mark_answer(ctx, a, reason) for a in answers]
    for i in held:
        topics.part(ctx.db, i)
    return out[0]


def clear_restriction(ctx: Ctx, proposal_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """Lifts it from the suggestion and its answers, and from others that only had it from them."""
    restriction.lock(ctx.db)
    answers = select(ProposalSource.answer_version_id).where(ProposalSource.proposal_id == proposal_id)
    near = topics.resting_on(ctx.db, list(ctx.db.scalars(answers)))
    _hold_with_origins(ctx.db, [*near, _topic_id(ctx.db, proposal_id)])
    out = restriction.clear_candidate(ctx, proposal_id, reason)
    _rejoin(ctx.db, [str(proposal_id), *out["candidates_cleared"]])
    return {**out, "decision": _decision(ctx.db, proposal_id)}


def clear_answers(ctx: Ctx, answers: Sequence[uuid.UUID], reason: str) -> dict[str, Any]:
    """Lifts the restriction from past answers with the same wording. Returns the state of the first."""
    restriction.lock(ctx.db)
    _hold_with_origins(ctx.db, topics.resting_on(ctx.db, answers))
    out = [restriction.clear_answer(ctx, a, reason) for a in answers]
    _rejoin(ctx.db, [p for o in out for p in o["candidates_cleared"]])
    return out[0]


def _hold_with_origins(db: Session, ids: Collection[uuid.UUID | None]) -> None:
    topics.hold(db, [*ids, *(topics.origin(db, i) for i in ids)])


def _rejoin(db: Session, proposals: Sequence[str]) -> None:
    for i in proposals:
        p = db.get(Proposal, uuid.UUID(i))
        if p is not None:
            topics.rejoin(db, p)


def _event(ctx: Ctx, type_: str, t: LibraryTopic, payload: dict[str, Any]) -> None:
    ctx.event(
        type_,
        "library_topic",
        t.id,
        key=f"{type_}:{t.id}:{t.revision}",
        category="audit",
        payload={"topic": t.display_id, "category": t.category, **payload},
    )


__all__ = [
    "Choice",
    "ask",
    "bulk",
    "clear_answers",
    "clear_restriction",
    "counts",
    "defer",
    "detail",
    "listing",
    "mark_answers",
    "mark_restricted",
    "reopen",
    "settle",
]
