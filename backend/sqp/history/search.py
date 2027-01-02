"""Finding past answers.

Reading only: a past answer records what was said, never what is true now. Restricted answers are left out
of the population before anything is matched or counted, for people who may not see them."""

from __future__ import annotations

import math
import re
import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Any, Literal

from sqlalchemy import case, exists, func, literal, select, text, union
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session

from sqp.core.search_terms import Terms, parse
from sqp.history import restriction
from sqp.history.normalize import INACTIVE_STATUSES
from sqp.history.restriction import RESTRICTED_FLAGS
from sqp.models import (
    AnswerVersion,
    Cluster,
    ClusterMember,
    LibraryTopic,
    NormalizationRun,
    Proposal,
    ProposalSource,
    Question,
    Questionnaire,
)
from sqp.questionnaires.common import Ctx, Stopwatch

Near = Literal["never", "otherwise", "always"]


def _vector(table: str) -> str:
    """Written exactly as the indexed expressions of migration 0005, or the index would not be used."""
    return {
        "answer": "to_tsvector('english', coalesce(answer_versions.choice, '')"
        " || ' ' || answer_versions.text)",
        "question": "to_tsvector('english', questions.text)",
    }[table]


def _matching(terms: Terms, can_see: bool) -> Any:
    """Past answers by what they match: one row per answer and group of words, over its question and its
    wording together. Restricted answers are left out *here* for people who may not see them, so that no
    count, order or page can reveal one."""
    parts: list[Any] = []
    queries = (
        [("websearch_to_tsquery", terms.literal)]
        if terms.literal
        else [("to_tsquery", g) for g in terms.groups]
    )
    for n, (fn, q) in enumerate(queries):
        for table in ("answer", "question"):
            stmt = select(
                AnswerVersion.id.label("id"),
                literal(n).label("g"),
                literal(table == "question").label("asked"),
            )
            if table == "question":
                stmt = stmt.join(Question, Question.id == AnswerVersion.question_id)
            parts.append(
                stmt.where(
                    AnswerVersion.origin == "historical",
                    text(f"{_vector(table)} @@ {fn}('english', :{table[0]}{n})").bindparams(
                        **{f"{table[0]}{n}": q}
                    ),
                    *([] if can_see else [AnswerVersion.id.in_(restriction.visible_answers())]),
                )
            )
    return union(*parts).subquery("hits")


def _found(db: Session, query: str, can_see: bool, *, near: Near) -> tuple[Any, bool]:
    """A selectable of (id, score, share) for `query`, and whether it holds only the closest matches.
    `share` is how much of what was asked about an answer has, the rarer words counting for more.

    An answer that has everything asked about is a match. The closest ones share the
    rarer half of the words: they stand in when there is no match, or are asked for (`always`) when a whole
    question is looked up."""
    by_id = re.fullmatch(r"(?i)hist-\d+", query.strip())
    if by_id:
        stmt = select(
            AnswerVersion.id.label("id"), literal(1.0).label("score"), literal(1.0).label("share")
        ).where(AnswerVersion.origin == "historical", AnswerVersion.display_id == query.strip().upper())
        return (stmt if can_see else stmt.where(AnswerVersion.id.in_(restriction.visible_answers()))), False
    terms = parse(query)
    hits = _matching(terms, can_see)
    wanted = 1 if terms.literal else len(terms.groups)
    every = (
        select(hits.c.id.label("id"), literal(1.0).label("score"), literal(1.0).label("share"))
        .group_by(hits.c.id)
        .having(func.count(func.distinct(hits.c.g)) == wanted)
    )
    if near == "never" or (
        near == "otherwise" and (wanted == 1 or db.scalar(select(exists(every.correlate(None)))))
    ):
        return every, False
    held: dict[int, int] = dict(
        db.execute(select(hits.c.g, func.count(func.distinct(hits.c.id))).group_by(hits.c.g)).tuples().all()
    )
    if not held:
        return every, False
    population = int(
        db.scalar(select(func.count()).select_from(AnswerVersion).where(AnswerVersion.origin == "historical"))
        or 1
    )
    weight = {g: round(math.log(1 + population / n), 4) for g, n in held.items()}
    # A word that no past answer has is the rarest there is. It never hides a match: that would lose more
    # right answers to reworded questions than wrong ones. It only tells "asked before" from "the nearest".
    unheard = math.log(1 + population) * (wanted - len(held))
    shared = (
        select(hits.c.id, hits.c.g, func.bool_or(hits.c.asked).label("asked"))
        .group_by(hits.c.id, hits.c.g)
        .subquery("shared")
    )
    rare = case(weight, value=shared.c.g, else_=0.0)
    # Being asked about the same thing says more than mentioning it, and a short answer that shares the
    # words is about them more than a long one that happens to.
    length = func.length(Question.text) + func.length(AnswerVersion.text)
    score = func.sum(rare * case((shared.c.asked, 1.0), else_=0.5)) / (1.0 + func.max(length) / 300.0)
    return (
        select(
            shared.c.id.label("id"),
            score.label("score"),
            (func.sum(rare) / (sum(weight.values()) + unheard)).label("share"),
        )
        .join(AnswerVersion, AnswerVersion.id == shared.c.id)
        .join(Question, Question.id == AnswerVersion.question_id)
        .group_by(shared.c.id)
        .having(func.sum(rare) >= 0.5 * sum(weight.values())),
        True,
    )


def _searched(
    ctx: Ctx, q: str, *, coverage: str | None, questionnaire: str | None, near: Near
) -> tuple[Any, bool]:
    """The ids a search is about, as a subquery of (id, score, share), after filters and restrictions."""
    db = ctx.db
    can_see = restriction.can_see_restricted(ctx)
    query = q.strip()[:1000]
    closest = False
    if query and (parse(query) or query.upper().startswith("HIST-")):
        found, closest = _found(db, query, can_see, near=near)
        ids = found.subquery("found")
        stmt = select(AnswerVersion.id, ids.c.score, ids.c.share).join(ids, ids.c.id == AnswerVersion.id)
    else:
        stmt = select(AnswerVersion.id, literal(0.0).label("score"), literal(1.0).label("share")).where(
            AnswerVersion.origin == "historical"
        )
        if not can_see:
            # The searchable population excludes restricted and unclassified answers *before* matching,
            # counting and paging, so totals, pages and ids reveal nothing about restricted wording.
            stmt = stmt.where(AnswerVersion.id.in_(restriction.visible_answers()))
    if questionnaire:
        stmt = (
            stmt.join(Question, Question.id == AnswerVersion.question_id)
            .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
            .where(Questionnaire.origin == "historical", Questionnaire.display_id == questionnaire.upper())
        )
    latest = coverage and db.scalar(
        select(NormalizationRun.id)
        .where(NormalizationRun.status == "completed")
        .order_by(NormalizationRun.finished_at.desc())
    )
    if coverage and latest:
        in_run = (
            select(ClusterMember.answer_version_id)
            .join(Cluster, Cluster.id == ClusterMember.cluster_id)
            .where(Cluster.run_id == latest)
        )
        if coverage == "history_only":
            stmt = stmt.where(
                AnswerVersion.id.in_(in_run.where(Cluster.proposed.is_(False), Cluster.attention.is_(False)))
            )
        elif coverage == "candidate":
            stmt = stmt.where(
                AnswerVersion.id.in_(
                    select(ProposalSource.answer_version_id)
                    .join(Proposal)
                    .where(Proposal.status.notin_(INACTIVE_STATUSES))
                )
            )
        elif coverage == "excluded":
            stmt = stmt.where(AnswerVersion.id.notin_(in_run))
    return stmt.subquery("searched"), closest


# Two answers say the same when only capitals, spacing or the closing full stop differ.
_SAME_WORDS = func.md5(
    func.regexp_replace(
        func.lower(
            func.regexp_replace(
                func.coalesce(AnswerVersion.choice, "") + " " + AnswerVersion.text, r"\s+", " ", "g"
            )
        ),
        r"^\s+|[\s.!]+$",
        "",
        "g",
    )
)


def search_history(
    ctx: Ctx,
    q: str,
    *,
    limit: int = 50,
    offset: int = 0,
    customer: str | None = None,
    coverage: str | None = None,
    questionnaire: str | None = None,
    same_as: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Every single past answer that matches, newest first. The long tail stays findable here.

    `same_as` narrows it to the answers worded like that one; `questionnaire` reads one import in order."""
    db = ctx.db
    watch = Stopwatch()
    ids, _ = _searched(ctx, q, coverage=coverage, questionnaire=questionnaire, near="never")
    stmt = (
        select(
            AnswerVersion.id,
            AnswerVersion.display_id,
            AnswerVersion.choice,
            AnswerVersion.text,
            Question.text,
            Questionnaire.display_id,
            Questionnaire.title,
            Questionnaire.customer_name,
            Questionnaire.received_at,
        )
        .join(ids, ids.c.id == AnswerVersion.id)
        .join(Question, Question.id == AnswerVersion.question_id)
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
    )
    if same_as:
        words = db.scalar(select(_SAME_WORDS).where(AnswerVersion.id == same_as))
        stmt = stmt.where(_SAME_WORDS.op("=")(words))
    if customer:
        stmt = stmt.where(Questionnaire.customer_name.ilike(f"%{customer[:100]}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    order: list[Any] = [Questionnaire.received_at.desc().nulls_last(), AnswerVersion.display_id]
    if questionnaire:
        order = [Question.ordinal]
    rows = db.execute(stmt.order_by(*order).limit(min(limit, 200)).offset(offset)).all()
    av_ids = [r[0] for r in rows]
    cand = _suggested(ctx, av_ids)
    restricted_ids = _restricted(ctx, av_ids)
    items = []
    for av_id, hist, choice, atext, qtext, qn_disp, title, cust, received in rows:
        items.append(
            {
                "answer_version_id": str(av_id),
                "hist_id": hist,
                "question": qtext,
                "choice": choice,
                "answer": atext,
                # Only restricted viewers ever receive restricted rows; the marker tells them which.
                "restricted": av_id in restricted_ids,
                "redacted": False,
                "questionnaire": qn_disp,
                "questionnaire_title": title,
                "customer": cust,
                "date": received.date().isoformat() if received else None,
                "candidates": cand.get(av_id, []),
            }
        )
    return {
        "total": int(total or 0),
        "items": items,
        "duration_ms": watch.ms(),
        "unverified": True,
    }


def same_wording(ctx: Ctx, answer_version_id: uuid.UUID) -> list[uuid.UUID]:
    """Every past answer worded like this one that this person can see, itself included."""
    stmt = select(AnswerVersion.id).where(
        AnswerVersion.origin == "historical",
        _SAME_WORDS.in_(select(_SAME_WORDS).where(AnswerVersion.id == answer_version_id)),
    )
    if not restriction.can_see_restricted(ctx):
        stmt = stmt.where(AnswerVersion.id.in_(restriction.visible_answers()))
    return list(ctx.db.scalars(stmt.order_by(AnswerVersion.id)))


def _restricted(ctx: Ctx, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """Which of these are restricted, for the marker. Nobody else ever receives a restricted answer."""
    return restriction.restricted_answer_ids(ctx.db, ids) if restriction.can_see_restricted(ctx) else set()


def _suggested(ctx: Ctx, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[dict[str, str]]]:
    can_see = restriction.can_see_restricted(ctx)
    cand: dict[uuid.UUID, list[dict[str, str]]] = defaultdict(list)
    if ids:
        for av_id, disp, status, pflags in ctx.db.execute(
            select(ProposalSource.answer_version_id, Proposal.display_id, Proposal.status, Proposal.flags)
            .join(Proposal, Proposal.id == ProposalSource.proposal_id)
            .where(ProposalSource.answer_version_id.in_(ids), Proposal.status.notin_(INACTIVE_STATUSES))
        ):
            if not can_see and RESTRICTED_FLAGS & set(pflags):
                continue  # a restricted candidate's existence is not shown to non-restricted viewers
            cand[av_id].append({"display_id": disp, "status": status})
    return cand


def search_grouped(
    ctx: Ctx,
    q: str,
    *,
    limit: int = 20,
    offset: int = 0,
    coverage: str | None = None,
    questionnaire: str | None = None,
    closest: bool = False,
) -> dict[str, Any]:
    """The same search with equal wordings shown once: how often each was said, to whom, and since when.

    Counts describe the past. Nothing here says which wording is true."""
    db = ctx.db
    watch = Stopwatch()
    ids, near = _searched(
        ctx, q, coverage=coverage, questionnaire=questionnaire, near="always" if closest else "otherwise"
    )
    newest = Questionnaire.received_at.desc().nulls_last()
    groups = (
        select(
            _SAME_WORDS.label("key"),
            func.max(ids.c.score).label("score"),
            func.max(ids.c.share).label("share"),
            func.count().label("times"),
            func.count(func.distinct(func.coalesce(Questionnaire.family_id, Questionnaire.id))).label("qns"),
            func.count(func.distinct(Questionnaire.customer_name)).label("customers"),
            func.max(Questionnaire.received_at).label("last"),
            func.min(Questionnaire.received_at).label("first"),
            func.min(Question.ordinal).label("ordinal"),
            func.array_agg(aggregate_order_by(AnswerVersion.id, ids.c.score.desc(), newest)).label("ids"),
        )
        .select_from(AnswerVersion)
        .join(ids, ids.c.id == AnswerVersion.id)
        .join(Question, Question.id == AnswerVersion.question_id)
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
        .group_by(_SAME_WORDS)
    ).subquery("said")
    total, answers = db.execute(select(func.count(), func.coalesce(func.sum(groups.c.times), 0))).one()
    if questionnaire:
        order: list[Any] = [groups.c.ordinal]
    elif q.strip():
        often = 1 + 0.2 * func.ln(groups.c.qns)
        order = [(groups.c.score * often).desc(), groups.c.last.desc().nulls_last()]
    else:
        order = [groups.c.last.desc().nulls_last(), groups.c.qns.desc()]
    rows = db.execute(select(groups).order_by(*order, groups.c.key).limit(limit).offset(offset)).all()
    shown = {r.ids[0] for r in rows}
    about = {
        r[0]: r
        for r in db.execute(
            select(
                AnswerVersion.id,
                AnswerVersion.display_id,
                AnswerVersion.choice,
                AnswerVersion.text,
                Question.text,
                Questionnaire.display_id,
                Questionnaire.title,
                Questionnaire.customer_name,
            )
            .join(Question, Question.id == AnswerVersion.question_id)
            .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
            .where(AnswerVersion.id.in_(shown))
        )
    }
    every = [i for r in rows for i in r.ids]
    decisions = _decisions(ctx, every)
    restricted_ids = _restricted(ctx, every)
    items = []
    for r in rows:
        av_id, hist, choice, atext, qtext, qn_disp, title, cust = about[r.ids[0]]
        found = [decisions[i] for i in r.ids if i in decisions]
        items.append(
            {
                "answer_version_id": str(av_id),
                "hist_id": hist,
                "question": qtext,
                "choice": choice,
                "answer": atext,
                "restricted": any(i in restricted_ids for i in r.ids),
                "questionnaire": qn_disp,
                "questionnaire_title": title,
                "customer": cust,
                "times": r.times,
                "questionnaires": r.qns,
                "customers": r.customers,
                "date": r.last.date().isoformat() if r.last else None,
                "since": r.first.date().isoformat() if r.first else None,
                # What was, or has to be, decided about it. An open decision comes first.
                "decision": min(found, key=_open_first) if found else None,
            }
        )
    return {
        "total": int(total),
        "answers": int(answers),
        "items": items,
        "closest": near,
        # Whether the best of them has at least half of what was asked about.
        "asked_before": bool(rows) and float(rows[0].share) >= 0.5,
        "duration_ms": watch.ms(),
        "unverified": True,
    }


def _open_first(d: dict[str, Any]) -> tuple[bool, str]:
    return d["status"] != "open", str(d["display_id"])


def _decisions(ctx: Ctx, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    """The decision each past answer is part of, unless it concerns something this person may not see."""
    out: dict[uuid.UUID, dict[str, Any]] = {}
    if not ids:
        return out
    can_see = restriction.can_see_restricted(ctx)
    for av_id, pflags, t in ctx.db.execute(
        select(ProposalSource.answer_version_id, Proposal.flags, LibraryTopic)
        .join(Proposal, Proposal.id == ProposalSource.proposal_id)
        .join(LibraryTopic, LibraryTopic.id == Proposal.topic_id)
        .where(
            ProposalSource.answer_version_id.in_(ids),
            Proposal.status.notin_(INACTIVE_STATUSES),
            LibraryTopic.status != "superseded",
        )
    ):
        if not can_see and RESTRICTED_FLAGS & set(pflags):
            continue
        if av_id not in out or (t.status == "open" and out[av_id]["status"] != "open"):
            out[av_id] = {
                "topic_id": str(t.id),
                "display_id": t.display_id,
                "category": t.category,
                "status": t.status,
            }
    return out
