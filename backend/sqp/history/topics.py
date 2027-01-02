"""Storing an analysis as decisions for a person (X4).

A candidate is one statement; a topic is the question it answers, with every statement past answers give
to it. This module turns an analysis into topics, keeps a topic's identity from one analysis to the next,
and never asks again about a wording someone has already decided.

Two sources lead here. Without AI, the engine's candidates are grouped by subject and nothing is merged.
With AI, `arrangement` holds what the model proposed after `sqp.normalization.topics.check`. Both only
propose: topics hold open candidates, and approving is a separate step.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from sqp.history.restriction import RESTRICTED_FLAGS, text_flags
from sqp.ids import uuid7
from sqp.models import LibraryTopic, Proposal, ProposalSource
from sqp.models._types import utcnow
from sqp.normalization import engine, topics
from sqp.normalization.text import content_stems, digest
from sqp.questionnaires.common import next_display_ids

ACTIVE = ("open", "waiting", "deferred")
# A topic whose newest source is this much older than the newest questionnaire may be out of date.
OLD_AFTER = timedelta(days=540)
# Areas where a wrong or missing answer does the most harm. Only the order of work depends on this.
HIGH_RISK = frozenset(
    {"access", "encryption", "incident_response", "compliance", "privacy", "data_protection", "vulnerability"}
)


# Wordings kept out of the library unless someone decides otherwise.
KEPT_OUT = RESTRICTED_FLAGS | {"embedded_instructions"}


@dataclass
class Draft:
    """One statement to propose, and the past answers it rests on."""

    key: str
    route: str
    statement: str
    wording: engine.Claim  # the past answer whose wording it uses, or stays closest to
    claims: list[engine.Claim]
    cluster: int
    representatives: list[str]
    flags: set[str]
    priority: dict[str, Any]
    digests: list[str]
    notes: list[str] = field(default_factory=list)
    kind: str = "new_item"
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class Group:
    """One decision: a topic and the statements still to decide in it."""

    question: str
    drafts: list[Draft]
    area: str = "other"
    relation: str = "single"
    decide: str = ""
    origin: str = "rules"
    kept_out: bool = False
    context: list[uuid.UUID] = field(default_factory=list)  # candidates already decided on this subject


@dataclass
class Decided:
    """A candidate that must not be asked about again."""

    id: uuid.UUID
    statement: str
    digests: set[str]


@dataclass
class Arranged:
    groups: list[Group]
    rare: int = 0  # topics below the recurrence threshold: they stay in past answers
    settled: int = 0  # topics where nothing is left to decide
    # Wordings that say what an already decided candidate says: candidate -> wording keys.
    absorbed: dict[uuid.UUID, set[str]] = field(default_factory=lambda: defaultdict(set))


def stable_key(digests: Collection[str]) -> str:
    return hashlib.sha256("\n".join(sorted(set(digests))).encode()).hexdigest()[:20]


# --- Measures of a set of sources -------------------------------------------------------------------


def _measure(claims: Sequence[engine.Claim]) -> dict[str, Any]:
    dates = [c.answered_on for c in claims if c.answered_on]
    return {
        "occurrences": len({(c.family, c.question_digest, c.digest) for c in claims}),
        "questionnaires": len({c.family for c in claims}),
        "sources": len({c.id for c in claims}),
        "distinct_wordings": len({c.digest for c in claims}),
        "newest": max(dates).isoformat() if dates else None,
        "oldest": min(dates).isoformat() if dates else None,
    }


def category(g: Group, newest: date | None, latest: date | None) -> str:
    if g.kept_out:
        return "kept_out"
    if g.relation in ("conflict", "strength"):
        return "conflict"
    times = {d.details.get("time", "current") for d in g.drafts}
    if g.relation == "time" or (len(g.drafts) == 1 and times & {"past", "dated"}):
        return "outdated"
    if g.relation == "scope":
        return "scope"
    if newest and latest and latest - newest > OLD_AFTER:
        return "outdated"
    if any(d.details.get("check") for d in g.drafts):
        return "expert"
    return "choice" if len(g.drafts) > 1 else "ready"


def _score(g: Group, questionnaires: int) -> int:
    """How much deciding this helps: how many customers ask, and what a wrong answer could cost."""
    return 10 * questionnaires + 15 * (g.relation in ("conflict", "strength")) + 10 * (g.area in HIGH_RISK)


# --- Without AI -------------------------------------------------------------------------------------


def by_subject(drafts: list[Draft], result: engine.Result, questions: dict[str, str]) -> list[Group]:
    """Group the engine's candidates by subject. Restricted ones stand alone: they are kept out of the
    library unless someone with restricted access decides otherwise."""
    groups = [
        Group(questions.get(d.wording.record, ""), [d], kept_out=True) for d in drafts if d.flags & KEPT_OUT
    ]
    rest = [d for d in drafts if not d.flags & KEPT_OUT]
    ws = [
        topics.Wording(
            d.key,
            d.statement,
            questions.get(d.wording.record, ""),
            result.clusters[d.cluster].features,
            result.clusters[d.cluster].questionnaires,
        )
        for d in rest
    ]
    for t in topics.by_rules(ws):
        members = [rest[s.members[0]] for s in t.statements]
        groups.append(Group(t.question, members, relation=t.relation))
    return groups


# --- With AI ----------------------------------------------------------------------------------------


def arranged(
    result: engine.Result,
    ws: Sequence[topics.Wording],
    clusters: Sequence[int],
    arrangement: topics.Arrangement,
    decided: Sequence[Decided],
) -> Arranged:
    """Turn arranged wordings into groups of candidates, leaving out what was already decided."""
    cfg = result.config
    out = Arranged([])
    uses = Counter(
        i for t in arrangement.topics for s in t.statements for i in s.members
    )  # a sentence stating two facts is used twice
    by_digest: dict[str, list[Decided]] = defaultdict(list)
    for d in decided:
        for k in d.digests:
            by_digest[k].append(d)

    def claims_of(members: Sequence[int]) -> list[engine.Claim]:
        return [result.claims[k] for i in members for k in result.clusters[clusters[i]].claims]

    def earlier(s: topics.Statement) -> list[Decided]:
        """Decisions on this statement. A sentence that appears in other statements too says nothing on
        its own about which of them was decided, so then the texts have to be alike."""
        own = [i for i in s.members if uses[i] == 1]
        if own:
            return [d for i in own for d in by_digest.get(ws[i].key, ())]
        return [d for i in s.members for d in by_digest.get(ws[i].key, ()) if _alike(s.text, d.statement)]

    used_keys: Counter[str] = Counter()
    for n, t in enumerate(arrangement.topics):
        m = _measure(claims_of(sorted({i for s in t.statements for i in s.members})))
        if m["occurrences"] < cfg.min_occurrences or m["questionnaires"] < cfg.min_questionnaires:
            out.rare += 1
            continue
        g = Group(
            t.question,
            [],
            area=t.area,
            relation=t.relation,
            decide=t.decide,
            origin="rules" if n in arrangement.by_rules else "ai",
        )
        for s in t.statements:
            hits = earlier(s)
            if hits:
                first = Counter(d.id for d in hits).most_common(1)[0][0]
                known = next(d for d in hits if d.id == first)
                new = {ws[i].key for i in s.members if uses[i] == 1} - known.digests
                new -= {k for k in new if k in by_digest}
                if new:
                    out.absorbed[first] |= new
                g.context = list(dict.fromkeys([*g.context, *(d.id for d in hits)]))
                continue
            g.drafts.append(_draft(result, ws, clusters, s, t, claims_of(s.members), used_keys))
        if g.drafts:
            out.groups.append(g)
        else:
            out.settled += 1
    return out


def _alike(a: str, b: str) -> bool:
    x, y = set(content_stems(a)), set(content_stems(b))
    return bool(x and y) and len(x & y) >= 0.5 * len(x | y)


def _draft(
    result: engine.Result,
    ws: Sequence[topics.Wording],
    clusters: Sequence[int],
    s: topics.Statement,
    t: topics.Topic,
    claims: list[engine.Claim],
    used_keys: Counter[str],
) -> Draft:
    claims = list({c.id: c for c in claims}.values())
    spoken = [i for i in s.members if ws[i].choice is None] or s.members
    best = next((i for i in spoken if ws[i].text == s.text), None)
    if best is None:
        best = max(spoken, key=lambda i: (ws[i].weight, -i))
    key = stable_key([ws[i].key for i in s.members])
    used_keys[key] += 1
    if used_keys[key] > 1:  # the same sentence states another fact in another topic
        key = f"{key}-{used_keys[key]}"
    flags = set().union(*(ws[i].features.flags for i in s.members)) | text_flags(s.text, None)
    rivals = len(t.statements) - 1 if t.relation in ("conflict", "strength") else 0
    return Draft(
        key=key,
        route="recurrence",
        statement=s.text,
        wording=result.claims[result.clusters[clusters[best]].claims[0]],
        claims=claims,
        cluster=clusters[best],
        representatives=engine._representatives(claims),
        flags=flags,
        priority={**_measure(claims), "contradictions": rivals, "flags": sorted(flags)},
        digests=sorted({ws[i].key for i in s.members}),
        details={
            "scope": s.scope,
            "time": s.time,
            "share": s.share,
            "check": s.check,
            "reworded": s.reworded,
        },
    )


def load_decided(db: Session) -> list[Decided]:
    """Candidates a person has dealt with: decided, deferred, or reshaped by hand (split, merged or picked
    out of past answers) and still open."""
    rows = list(
        db.execute(
            select(Proposal.id, Proposal.proposed_statement, Proposal.edited_statement, Proposal.digests)
            .where(Proposal.status != "superseded")
            .where((Proposal.status != "open") | Proposal.run_id.is_(None))
        )
    )
    bare = [r.id for r in rows if not r.digests]  # stored before wordings were recorded
    texts: dict[uuid.UUID, set[str]] = defaultdict(set)
    if bare:
        for pid, claim in db.execute(
            select(ProposalSource.proposal_id, ProposalSource.claim_text)
            .where(ProposalSource.proposal_id.in_(bare))
            .distinct()
        ):
            texts[pid].add(digest(claim))
    return [
        Decided(r.id, r.edited_statement or r.proposed_statement, set(r.digests) or texts[r.id]) for r in rows
    ]


def absorb(db: Session, found: dict[uuid.UUID, set[str]]) -> list[dict[str, Any]]:
    """Remember that new wordings say what a decided candidate already says. Nothing is added to its
    sources or to any statement made from it; the analysis details list them."""
    out = []
    for pid, keys in sorted(found.items(), key=lambda x: str(x[0])):
        p = db.get(Proposal, pid)
        if p is not None:
            p.digests = sorted(set(p.digests) | keys)
            out.append({"candidate": p.display_id, "wordings": len(keys)})
    return out


# --- Storing ----------------------------------------------------------------------------------------


def lock(db: Session) -> None:
    """Hold every live decision while an analysis replaces suggestions. Deciding locks a decision first and
    its suggestions second; doing it the other way round here would let the two wait for each other."""
    db.execute(
        select(LibraryTopic.id)
        .where(LibraryTopic.status != "superseded")
        .order_by(LibraryTopic.id)
        .with_for_update()
    ).all()


def store(
    db: Session,
    run_id: uuid.UUID,
    groups: Sequence[Group],
    latest: date | None,
    replaced: dict[uuid.UUID, set[str]],
) -> tuple[list[uuid.UUID], dict[str, int]]:
    """Write the topics and return the topic of each group. `replaced` maps topics that lost open
    candidates to this analysis to the wordings they covered: the topic that now holds most of them keeps
    its number, its note and whoever was asked, however much has been added to it."""
    sizes = [set().union(*(d.digests for d in g.drafts)) for g in groups]
    asked = {
        t.id: t
        for t in db.scalars(
            select(LibraryTopic).where(LibraryTopic.id.in_(replaced), LibraryTopic.status == "waiting")
        )
    }
    pairs = []
    holders: dict[str, list[uuid.UUID]] = defaultdict(list)
    for tid, old in replaced.items():
        for k in old:
            holders[k].append(tid)
    for n, have in enumerate(sizes):
        near = Counter(t for k in have for t in holders.get(k, ()))
        for tid, both in near.items():
            share = both / len(replaced[tid])
            if share >= 0.5:
                pairs.append((tid not in asked, -share, -both / len(have), n, str(tid), tid))
    same: dict[int, uuid.UUID] = {}
    taken: set[uuid.UUID] = set()
    joins: dict[int, list[uuid.UUID]] = defaultdict(list)  # questions to someone that now share a decision
    for *_, n, _, tid in sorted(pairs):
        if tid in taken:
            continue
        if n not in same:
            same[n] = tid
        elif tid in asked:
            joins[n].append(tid)
        else:
            continue
        taken.add(tid)
    ids = [same.get(n) or uuid7() for n in range(len(groups))]
    fresh = iter(next_display_ids(db, "topic_display_seq", "T", len(groups) - len(same)))
    kept = {t.id: t for t in db.scalars(select(LibraryTopic).where(LibraryTopic.id.in_(taken)))}
    for n, g in enumerate(groups):
        m = _measure([c for d in g.drafts for c in d.claims])
        newest = date.fromisoformat(m["newest"]) if m["newest"] else None
        row = kept.get(ids[n])
        if row is None:
            row = LibraryTopic(id=ids[n], display_id=next(fresh), status="open", revision=0)
            db.add(row)
        else:
            row.revision += 1
        for tid in joins[n]:
            row.note = "\n\n".join(x for x in (row.note, asked[tid].note) if x) or None
            row.asked_id = row.asked_id or asked[tid].asked_id
        row.run_id = run_id
        row.key = stable_key(sizes[n])
        row.question, row.area, row.relation = g.question[:500], g.area, g.relation
        row.decide, row.origin = g.decide, g.origin
        row.category = category(g, newest, latest)
        row.score = _score(g, m["questionnaires"])
        row.priority = {**m, "statements": len(g.drafts)}
        row.context = [str(c) for c in g.context]
    db.flush()
    gone = set(replaced) - set(same.values())
    dropped = 0
    if gone:
        busy = select(Proposal.topic_id).where(Proposal.status == "open", Proposal.topic_id.in_(gone))
        dropped = len(
            db.execute(
                update(LibraryTopic)
                .where(
                    LibraryTopic.id.in_(gone),
                    LibraryTopic.status.in_(("open", "waiting")),
                    LibraryTopic.id.notin_(busy),
                )
                .values(status="superseded")
                .returning(LibraryTopic.id)
            ).all()
        )
    counts = Counter(t.category for t in db.scalars(select(LibraryTopic).where(LibraryTopic.id.in_(ids))))
    return ids, {
        "topics_new": len(groups) - len(same),
        "topics_kept": len(same),
        "topics_replaced": dropped,
        **{f"topics_{k}": v for k, v in counts.items()},
    }


def attach(db: Session, p: Proposal, question: str, beside: uuid.UUID | None = None) -> None:
    """Give a candidate made by hand a topic: the one it came from, or one of its own."""
    row = db.get(LibraryTopic, beside, with_for_update=True) if beside else None
    if row is None:
        row = LibraryTopic(
            display_id=next_display_ids(db, "topic_display_seq", "T", 1)[0],
            key=p.key,
            question=question[:500],
            category="kept_out" if KEPT_OUT & set(p.flags) else "ready",
            score=10 * int(p.priority.get("questionnaires", 1) or 1),
            priority={**p.priority, "statements": 1},
        )
        db.add(row)
        db.flush()
    else:
        row.relation = "similar" if row.relation == "single" else row.relation
        row.category = "choice" if row.category == "ready" else row.category
        row.priority = {**row.priority, "statements": int(row.priority.get("statements", 1)) + 1}
        row.revision += 1
        if row.status not in ACTIVE:
            row.status = "open"
    p.topic_id = row.id
    db.flush()


def rehouse(db: Session, proposal_id: uuid.UUID) -> None:
    """After someone marked or cleared a suggestion: restricted wording stands alone, and its decision is
    listed with the restricted ones. What is no longer restricted is an ordinary decision again."""
    p = db.get(Proposal, proposal_id)
    if p is None or p.topic_id is None or p.status not in ("open", "deferred"):
        return
    row = db.get(LibraryTopic, p.topic_id, with_for_update=True)
    if row is None:
        return
    closed = bool(KEPT_OUT & set(p.flags))
    others = list(
        db.scalars(
            select(Proposal).where(
                Proposal.topic_id == row.id,
                Proposal.id != p.id,
                Proposal.status.notin_(("superseded", "merged")),
            )
        )
    )
    if closed and others:
        attach(db, p, row.question)
        row.priority = {**row.priority, "statements": len(others)}
        if len(others) == 1:
            row.relation = "single"
            row.category = "ready" if row.category == "choice" else row.category
    elif closed:
        row.category = "kept_out"
    elif row.category == "kept_out":
        row.category = "ready"
    row.revision += 1
    db.flush()


def sync(db: Session, topic_id: uuid.UUID | None, actor: uuid.UUID | None) -> None:
    """Bring a topic's status in line with its candidates after one of them was decided on its own."""
    if topic_id is None:
        return
    row = db.get(LibraryTopic, topic_id, with_for_update=True)
    if row is None:
        return
    db.flush()
    states = Counter(
        db.scalars(
            select(Proposal.status).where(
                Proposal.topic_id == topic_id, Proposal.status.notin_(("superseded", "merged"))
            )
        )
    )
    if states["open"]:
        status = row.status if row.status == "waiting" else "open"
    elif not states:
        status = "superseded"
    else:
        status = "deferred" if set(states) == {"deferred"} else "settled"
    if status == row.status:
        return
    row.status = status
    row.decided_by, row.decided_at = (None, None) if status == "open" else (actor, utcnow())
    row.revision += 1


Plan = Callable[[Session, engine.Result, dict[str, str], Sequence[Decided]], Arranged]
