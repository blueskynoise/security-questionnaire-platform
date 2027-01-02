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
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from sqp.history import keys
from sqp.history.restriction import RESTRICTED_FLAGS, text_flags
from sqp.ids import uuid7
from sqp.models import (
    AnswerVersion,
    LibraryTopic,
    Person,
    Proposal,
    ProposalSource,
    Question,
    Questionnaire,
)
from sqp.models._types import utcnow
from sqp.normalization import engine, topics
from sqp.normalization.text import as_sentence, content_stems, digest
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
# Where a restricted suggestion stood before it was set apart, so that clearing it puts it back beside what it
# disagrees with. Kept in the decision's measures.
APART = "apart"
# The relation that needs the most care comes first.
_RELATIONS = ("conflict", "strength", "time", "scope", "question", "similar", "single")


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
    apart_from: Group | None = None  # the decision this restricted wording would belong to
    apart_relation: str = "single"


@dataclass
class Decided:
    """A candidate that must not be asked about again."""

    id: uuid.UUID
    statement: str
    digests: set[str]
    closed: bool = False  # restricted: nothing written with it in view may show on the other statements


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


def _score(relation: str, area: str, questionnaires: int) -> int:
    """How much deciding this helps: how many customers ask, and what a wrong answer could cost."""
    return 10 * questionnaires + 15 * (relation in ("conflict", "strength")) + 10 * (area in HIGH_RISK)


def _still_asked(question: str, asked: Counter[str]) -> str:
    """The question of a decision after restricted wording left it: the same one when what is left was said in
    answer to it too, otherwise the one asked most. It never comes from the restricted wording alone."""
    return question if question in asked or not asked else min(asked, key=lambda q: (-asked[q], q))


def _without_closed(g: Group, drafts: list[Draft], questions: Mapping[str, str]) -> Group:
    """The decision on `drafts` alone, without anything written while restricted wording was in view: the
    question to settle and what to check can tell what that wording says."""
    for d in drafts:
        if d.details.get("check") not in (None, "", topics.ONLY_NO):
            d.details = {**d.details, "check": ""}
    asked = Counter(questions.get(c.record, "") for d in drafts for c in d.claims)
    return replace(
        g,
        question=_still_asked(g.question, asked),
        drafts=drafts,
        relation="single" if len(drafts) == 1 else g.relation,
        decide="",
    )


def set_apart(groups: Sequence[Group], questions: Mapping[str, str]) -> list[Group]:
    """Wording that someone marked as restricted stands alone, like wording the engine recognizes. What was
    written about all statements of a decision goes with it, because it can tell what the wording says."""
    out: list[Group] = []
    for g in groups:
        closed = [d for d in g.drafts if d.flags & KEPT_OUT]
        rest = [d for d in g.drafts if not d.flags & KEPT_OUT]
        if g.kept_out or not closed:
            out.append(g)
            continue
        home = None
        if rest:
            home = _without_closed(g, rest, questions)
            out.append(home)
        for d in closed:
            out.append(replace(g, drafts=[d], relation="single", kept_out=True, apart_from=home))
            out[-1].apart_relation = g.relation
    return out


# --- Without AI -------------------------------------------------------------------------------------


def by_subject(drafts: list[Draft], result: engine.Result, questions: Mapping[str, str]) -> list[Group]:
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
    questions: Mapping[str, str],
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
        closed = False
        for s in t.statements:
            hits = earlier(s)
            if hits:
                closed = closed or any(d.closed for d in hits)
                first = Counter(d.id for d in hits).most_common(1)[0][0]
                known = next(d for d in hits if d.id == first)
                new = {ws[i].key for i in s.members if uses[i] == 1} - known.digests
                new -= {k for k in new if k in by_digest}
                at = [i for i in s.members if ws[i].key in new]
                if at and not known.closed:
                    # Each is remembered with the decision it repeats, so that what happens to that one later,
                    # a restriction above all, reaches it too.
                    made = sorted(
                        {d.id: d for d in hits}.values(), key=lambda d: (not d.closed, d.id != first)
                    )
                    fresh, relate, repeats = topics.later(ws, at, [d.statement for d in made])
                    for i, same in repeats.items():
                        new.discard(ws[i].key)
                        out.absorbed[made[same].id].add(ws[i].key)
                    if len(fresh) > 1:
                        g.relation = next((r for r in _WORST if r in {g.relation, *relate}), g.relation)
                    for x in fresh:
                        new -= {ws[i].key for i in x.members}
                        g.drafts.append(_draft(result, ws, clusters, x, t, claims_of(x.members), used_keys))
                if new:
                    out.absorbed[first] |= new
                g.context = list(dict.fromkeys([*g.context, *(d.id for d in hits)]))
                continue
            g.drafts.append(_draft(result, ws, clusters, s, t, claims_of(s.members), used_keys))
        if g.drafts:
            out.groups.append(_without_closed(g, g.drafts, questions) if closed else g)
        else:
            out.settled += 1
    return out


def still_open(
    db: Session,
    result: engine.Result,
    groups: Sequence[Group],
    replaced: Mapping[uuid.UUID, Sequence[set[str]]],
    decided: Collection[str],
) -> list[Group]:
    """Statements that an analysis no longer proposes, because a model set them aside or they are rarely said,
    although a person is looking at them: somebody was asked about them, or they disagree with others. Such a
    decision stands until it is taken, so they are proposed again as past answers say them: beside what is
    left of it, or else by themselves (returned). One whose past answers are all gone is not. `replaced`
    holds, per decision, what each of its open statements covered."""
    rows = db.scalars(
        select(LibraryTopic)
        .where(LibraryTopic.id.in_(replaced), LibraryTopic.status.in_(("open", "waiting")))
        .order_by(LibraryTopic.id)
    )
    home = {k: g for g in groups for d in g.drafts for k in d.digests}
    covered = home.keys() | set(decided)
    said = {k: c for c in result.clusters for k in c.digests}
    out: list[Group] = []
    for t in rows:
        # Without a model everything stands beside everything, and sorting that out is what a model is for.
        if t.status != "waiting" and (t.origin != "ai" or t.relation not in ("conflict", "strength", "time")):
            continue
        lost = [x for x in replaced[t.id] if not x & covered]
        clusters = {c.id: c for x in lost for k in sorted(x) if (c := said.get(k)) is not None}
        if not clusters:
            continue
        drafts = [_as_said(result, c) for c in clusters.values()]
        covered |= {k for d in drafts for k in d.digests}
        near = [home[k] for x in replaced[t.id] for k in sorted(x) if k in home and not home[k].kept_out]
        if near:
            at = max(near, key=lambda g: sum(g is x for x in near))
            at.drafts += drafts
            at.relation = next((r for r in _WORST if r in (at.relation, t.relation)), "similar")
        else:
            relation = t.relation if len(drafts) > 1 else "single"
            out.append(Group(t.question, drafts, t.area, relation, t.decide or "", t.origin))
    return out


_WORST = ("conflict", "strength", "time", "scope", "question", "similar")


def _as_said(result: engine.Result, c: engine.Cluster) -> Draft:
    claims = [result.claims[i] for i in c.claims]
    return Draft(
        key=c.key,
        route="recurrence",
        statement=as_sentence(claims[0].text),
        wording=claims[0],
        claims=claims,
        cluster=c.id,
        representatives=engine._representatives(claims),
        flags=set(c.features.flags),
        priority={**_measure(claims), "contradictions": 0, "flags": sorted(c.features.flags)},
        digests=list(c.digests),
        details=rules_details(claims),
    )


def rules_details(claims: Sequence[engine.Claim]) -> dict[str, Any]:
    """What a person has to check on a statement taken from past answers as they are."""
    bare = all(c.derived and c.digest.endswith("|no") for c in claims)
    return {"check": topics.ONLY_NO} if bare else {}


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
        notes=list(s.differs),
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
    rows = db.execute(
        select(
            Proposal.id,
            Proposal.proposed_statement,
            Proposal.edited_statement,
            Proposal.digests,
            Proposal.flags,
        )
        .where(Proposal.status != "superseded")
        .where((Proposal.status != "open") | Proposal.run_id.is_(None))
    ).all()
    bare = keys.sources(db, [r.id for r in rows if not r.digests])  # stored before they were recorded
    return [
        Decided(
            r.id,
            r.edited_statement or r.proposed_statement,
            set(r.digests) or {k for s in bare.get(r.id, ()) for k in (s.key, *s.now)},
            bool(KEPT_OUT & set(r.flags)),
        )
        for r in rows
    ]


def absorb(db: Session, found: dict[uuid.UUID, set[str]]) -> list[dict[str, Any]]:
    """Remember that new wordings say what a decided candidate already says. Nothing is added to its
    sources or to any statement made from it; the analysis details list them."""
    out = []
    for pid, more in sorted(found.items(), key=lambda x: str(x[0])):
        p = db.get(Proposal, pid)
        if p is not None:
            p.digests = sorted(set(p.digests) | more)
            out.append({"candidate": p.display_id, "wordings": len(more)})
    return out


# --- Storing ----------------------------------------------------------------------------------------


def hold(db: Session, ids: Collection[uuid.UUID | None]) -> dict[uuid.UUID, LibraryTopic]:
    """Lock some decisions, in the one order everything uses, before anything about their suggestions."""
    db.flush()  # reading them again must not undo what this request has changed
    rows = db.scalars(
        select(LibraryTopic)
        .where(LibraryTopic.id.in_([i for i in ids if i]))
        .order_by(LibraryTopic.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return {t.id: t for t in rows}


def lock(db: Session) -> None:
    """Hold every live decision while an analysis replaces suggestions. Deciding locks a decision first and
    its suggestions second; doing it the other way round here would let the two wait for each other."""
    db.execute(
        select(LibraryTopic.id)
        .where(LibraryTopic.status != "superseded")
        .order_by(LibraryTopic.id)
        .with_for_update()
    ).all()


def reconcile(db: Session) -> dict[uuid.UUID, set[str]]:
    """Put decisions and suggestions back in step where another version of the application worked on the same
    database, which knows suggestions and no decisions: after it was rolled back for a while, or while an
    update replaces it. Returns the open decisions whose suggestions it replaced, and what they covered; an
    analysis treats them like those it replaces itself. The caller holds the decisions."""
    for p in db.scalars(
        select(Proposal)
        .where(Proposal.topic_id.is_(None), Proposal.status.notin_(("superseded", "merged")))
        .where((Proposal.status != "open") | Proposal.run_id.is_(None) | (Proposal.route == "explicit"))
        .order_by(Proposal.id)
    ).all():
        question = db.scalar(
            select(Question.text)
            .join(AnswerVersion, AnswerVersion.question_id == Question.id)
            .where(AnswerVersion.id == p.wording_source_id)
        )
        attach(db, p, question or p.proposed_statement)
        sync(db, p.topic_id, p.decided_by)
    live = defaultdict(set)
    for tid, status in db.execute(
        select(Proposal.topic_id, Proposal.status)
        .where(Proposal.topic_id.is_not(None), Proposal.status.notin_(("superseded", "merged")))
        .distinct()
    ):
        live[tid].add(status)
    out: dict[uuid.UUID, set[str]] = {}
    lost = []
    for t in db.scalars(select(LibraryTopic).where(LibraryTopic.status != "superseded")).all():
        states = live.get(t.id)
        if states is None:
            if t.status in ("open", "waiting"):
                lost.append(t.id)
        elif ("open" in states) != (t.status in ("open", "waiting")):
            sync(db, t.id, None)
    if lost:
        was = defaultdict(list)
        for p in db.scalars(select(Proposal).where(Proposal.topic_id.in_(lost)).order_by(Proposal.id)):
            was[p.topic_id].append(p)
        for tid in lost:
            last = [p for p in was[tid] if p.run_id == was[tid][-1].run_id]
            out[tid] = set().union(*(keys.of(db, p) for p in last))
    return out


def store(
    db: Session,
    run_id: uuid.UUID,
    groups: Sequence[Group],
    latest: date | None,
    replaced: dict[uuid.UUID, set[str]],
) -> tuple[list[uuid.UUID], dict[str, int]]:
    """Write the topics and return the topic of each group. `replaced` maps topics that lost open
    candidates to this analysis to the wordings they covered: the topic that now holds most of them keeps
    its number, its note and whoever was asked, however much has been added to it. A question to someone is
    never dropped while any of its wordings is still to decide."""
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
            if share >= 0.5 or tid in asked:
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
    place = {id(g): i for g, i in zip(groups, ids, strict=True)}
    rows: list[LibraryTopic] = []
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
            other = asked[tid]
            row.note = _joined(row.note, _also_asked(db, row, other), other.note)
            row.asked_id = row.asked_id or other.asked_id
        row.run_id = run_id
        row.key = stable_key(sizes[n])
        row.question, row.area, row.relation = g.question[:500], g.area, g.relation
        row.decide, row.origin = g.decide, g.origin
        row.category = category(g, newest, latest)
        row.score = _score(g.relation, g.area, m["questionnaires"])
        row.priority = {**m, "statements": len(g.drafts)}
        if g.apart_from is not None:
            row.priority[APART] = {"from": str(place[id(g.apart_from)]), "relation": g.apart_relation}
        row.context = [str(c) for c in g.context]
        rows.append(row)
    # A note about wording that has since been recognized as restricted goes where that wording went.
    closed = {k: n for n, g in enumerate(groups) if g.kept_out for k in sizes[n]}
    for row, g in zip(rows, groups, strict=True):
        went = {closed[k] for k in replaced.get(row.id, ()) if k in closed}
        if row.note and went and not g.kept_out:
            for n in went:
                rows[n].note = _joined(rows[n].note, row.note)
            row.note = None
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


def _joined(*notes: str | None) -> str | None:
    return "\n\n".join(dict.fromkeys(x for x in notes if x)) or None


def _also_asked(db: Session, row: LibraryTopic, other: LibraryTopic) -> str | None:
    """Two questions to two people can turn out to be one decision, which names one of them."""
    if not row.asked_id or not other.asked_id or row.asked_id == other.asked_id:
        return None
    person = db.get(Person, other.asked_id)
    return f"Also put to {person.display_name}." if person else None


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


def resting_on(db: Session, answers: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """The decisions with a suggestion that rests on one of these past answers."""
    rows = db.scalars(
        select(Proposal.topic_id)
        .join(ProposalSource, ProposalSource.proposal_id == Proposal.id)
        .where(
            ProposalSource.answer_version_id.in_(answers), Proposal.status.notin_(("superseded", "merged"))
        )
        .distinct()
    )
    return {i for i in rows if i is not None}


def _live(db: Session, topic_id: uuid.UUID) -> list[Proposal]:
    return list(
        db.scalars(
            select(Proposal)
            .where(Proposal.topic_id == topic_id, Proposal.status.notin_(("superseded", "merged")))
            .order_by(Proposal.display_id)
        )
    )


def _remeasure(db: Session, row: LibraryTopic, members: Sequence[Proposal]) -> None:
    """Count again what a decision rests on, after a suggestion joined or left it."""
    found = db.execute(
        select(
            ProposalSource.claim_text,
            ProposalSource.answer_version_id,
            Question.text,
            func.coalesce(Questionnaire.family_id, Questionnaire.id),
            Questionnaire.received_at,
        )
        .join(AnswerVersion, AnswerVersion.id == ProposalSource.answer_version_id)
        .join(Question, Question.id == AnswerVersion.question_id)
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
        .where(ProposalSource.proposal_id.in_([p.id for p in members]))
    ).all()
    dates = [r[4].date() for r in found if r[4]]
    row.priority = {
        **{k: v for k, v in row.priority.items() if k == APART},
        "occurrences": len({(r[3], digest(r[2]), digest(r[0])) for r in found}),
        "questionnaires": len({r[3] for r in found}),
        "sources": len({r[1] for r in found}),
        "distinct_wordings": len({digest(r[0]) for r in found}),
        "newest": max(dates).isoformat() if dates else None,
        "oldest": min(dates).isoformat() if dates else None,
        "statements": len(members),
    }
    row.score = _score(row.relation, row.area, row.priority["questionnaires"])


def _kind(relation: str, statements: int, before: str) -> str:
    """The kind of a decision after a suggestion joined or left it."""
    if relation in ("conflict", "strength"):
        return "conflict"
    if relation in ("time", "scope"):
        return "outdated" if relation == "time" else "scope"
    if before in ("outdated", "expert"):
        return before
    return "choice" if statements > 1 else "ready"


def part(db: Session, topic_id: uuid.UUID) -> None:
    """After someone marked suggestions as restricted: each of them stands alone, listed with the restricted
    ones, and the others stay a decision for everyone. The note and the question to settle go with the
    restricted ones, because they can tell what was marked. The caller holds the decision."""
    row = db.get(LibraryTopic, topic_id)
    if row is None or row.status not in ACTIVE:
        return
    db.flush()
    members = _live(db, row.id)
    closed = [p for p in members if KEPT_OUT & set(p.flags) and p.status in ("open", "deferred")]
    rest = [p for p in members if p not in closed]
    if not closed:
        return
    if not rest:
        row.category = "kept_out"
        row.revision += 1
        db.flush()
        return
    for p in closed:
        attach(db, p, row.question)
        own = db.get(LibraryTopic, p.topic_id)
        assert own is not None
        own.priority = {**own.priority, APART: {"from": str(row.id), "relation": row.relation}}
        own.area, own.decide, own.note, own.context = row.area, row.decide, row.note, list(row.context)
        if p.status == "deferred":
            own.status, own.decided_by, own.decided_at = "deferred", row.decided_by, row.decided_at
    row.note, row.decide = None, ""
    for p in rest:
        if p.details.get("check") not in (None, "", topics.ONLY_NO):
            p.details = {**p.details, "check": ""}
    asked = Counter(
        q[:500]
        for q in db.scalars(
            select(Question.text)
            .join(AnswerVersion, AnswerVersion.question_id == Question.id)
            .join(ProposalSource, ProposalSource.answer_version_id == AnswerVersion.id)
            .where(ProposalSource.proposal_id.in_([p.id for p in rest]))
        )
    )
    row.question = _still_asked(row.question, asked)
    row.relation = "single" if len(rest) == 1 else row.relation
    row.category = _kind(row.relation, len(rest), row.category)
    _remeasure(db, row, rest)
    row.revision += 1
    db.flush()


def origin(db: Session, topic_id: uuid.UUID | None) -> uuid.UUID | None:
    """The decision a restricted suggestion was set apart from."""
    row = db.get(LibraryTopic, topic_id) if topic_id else None
    apart = row.priority.get(APART) if row is not None else None
    return uuid.UUID(apart["from"]) if apart else None


def rejoin(db: Session, p: Proposal) -> None:
    """After a restriction was cleared as incorrect: the suggestion goes back to the decision it came from, so
    that nobody approves it without seeing what it disagrees with. The caller holds both decisions."""
    own = db.get(LibraryTopic, p.topic_id) if p.topic_id else None
    if own is None or own.status not in ACTIVE or KEPT_OUT & set(p.flags):
        return
    apart = own.priority.get(APART)
    home = db.get(LibraryTopic, uuid.UUID(apart["from"])) if apart else None
    own.priority = {k: v for k, v in own.priority.items() if k != APART}
    own.revision += 1
    alone = len(_live(db, own.id)) == 1
    if not apart or home is None or home.status == "superseded" or not alone:
        own.category = _kind(own.relation, own.priority.get("statements", 1), "ready")
        part(db, own.id)  # others in it may still be restricted
    elif home.status == "settled":
        # Decided without it. It is judged beside what was decided.
        own.relation = apart["relation"]
        own.category = _kind(own.relation, 1, "ready")
        own.context = list(dict.fromkeys([*own.context, *(str(x.id) for x in _live(db, home.id))]))
    else:
        p.topic_id = home.id
        was_asked = own.status == "waiting"
        own.status = "superseded"
        db.flush()
        home.relation = min(home.relation, apart["relation"], key=_RELATIONS.index)
        others = _apart_from(db, home.id)
        if others:  # what was written about all of them can tell what the one still restricted says
            for x in others:
                x.note, x.decide = _joined(x.note, own.note), x.decide or own.decide
        else:
            home.note, home.decide = _joined(home.note, own.note), home.decide or own.decide
        if home.status == "deferred" and p.status == "open":
            home.status, home.decided_by, home.decided_at = "open", None, None
        if was_asked:
            home.note = _joined(home.note, _also_asked(db, home, own))
            home.asked_id = home.asked_id or own.asked_id
            if home.status != "waiting":
                home.status, home.decided_by, home.decided_at = "waiting", own.decided_by, own.decided_at
        members = _live(db, home.id)
        home.category = _kind(home.relation, len(members), home.category)
        _remeasure(db, home, members)
        home.revision += 1
    db.flush()


def _apart_from(db: Session, home: uuid.UUID) -> list[LibraryTopic]:
    """The restricted statements still set apart from a decision."""
    return list(
        db.scalars(
            select(LibraryTopic)
            .where(
                LibraryTopic.priority[APART]["from"].astext == str(home), LibraryTopic.status != "superseded"
            )
            .order_by(LibraryTopic.id)
        )
    )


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
