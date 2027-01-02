"""One search over everything a person may open (X6).

Approved statements, past answers, questionnaires, questions in progress and open decisions are different
things: each keeps its own section, its own label and the rules of its own reader. A section this person
has no right to is absent, not empty, and no count hints at what was left out."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select

from sqp.core.authz import Action, can
from sqp.core.search_terms import Terms, parse
from sqp.history import search as history_search
from sqp.knowledge import read
from sqp.library import review
from sqp.models import AnswerVersion, Question, Questionnaire
from sqp.questionnaires.common import Ctx, Stopwatch


def everything(ctx: Ctx, q: str, limit: int = 5) -> dict[str, Any]:
    watch = Stopwatch()
    q = q.strip()
    out: dict[str, Any] = {"q": q}
    if parse(q):
        me = ctx.principal
        history = can(me, Action.HISTORY_READ)
        if can(me, Action.KNOWLEDGE_READ):
            out["statements"] = _statements(ctx, q, limit)
        if history:
            out["past"] = history_search.search_grouped(ctx, q, limit=limit)
            found = review.listing(ctx, "open", None, q, limit)
            out["decisions"] = {"total": found["total"], "items": found["items"]}
        if can(me, Action.QUESTIONNAIRE_READ):
            out["questions"] = _questions(ctx, parse(q), limit)
            out["questionnaires"] = _questionnaires(ctx, q, limit, history)
    out["duration_ms"] = watch.ms()
    return out


def _statements(ctx: Ctx, q: str, limit: int) -> dict[str, Any]:
    found = read.list_items(ctx, q=q, sort="relevance", limit=limit)
    closest = not found["total"] and len(parse(q).groups) > 1
    if closest:
        found = read.list_items(ctx, q=q, sort="relevance", limit=limit, closest=True)
    return {"total": found["total"], "items": found["items"], "closest": bool(closest and found["total"])}


def _questions(ctx: Ctx, terms: Terms, limit: int) -> dict[str, Any]:
    """Questions of questionnaires being worked on, found by what they ask."""
    tsq = (
        func.websearch_to_tsquery("english", terms.literal)
        if terms.literal
        else func.to_tsquery("english", terms.every)
    )
    stmt = (
        select(Question, Questionnaire.title, Questionnaire.status, AnswerVersion.choice, AnswerVersion.text)
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
        .outerjoin(AnswerVersion, AnswerVersion.id == Question.current_answer_version_id)
        .where(
            Questionnaire.origin == "live",
            Questionnaire.status != "archived",
            func.to_tsvector("english", Question.text).op("@@")(tsq),
        )
    )
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = ctx.db.execute(
        stmt.order_by(
            Questionnaire.status == "completed", Questionnaire.created_at.desc(), Question.ordinal
        ).limit(limit)
    ).all()
    return {
        "total": int(total),
        "items": [
            {
                "id": str(x.id),
                "questionnaire_id": str(x.questionnaire_id),
                "questionnaire": title,
                "text": x.text,
                "status": x.status,
                # A question marked restricted keeps its wording out of a list of results.
                "answer": None
                if x.status == "restricted"
                else " ".join(p for p in (choice and f"{choice}.", text) if p) or None,
                "completed": status == "completed",
            }
            for x, title, status, choice, text in rows
        ],
    }


def _questionnaires(ctx: Ctx, q: str, limit: int, history: bool) -> dict[str, Any]:
    """By title, customer or number. Imported ones only for people who may read past answers."""
    stmt = select(Questionnaire).where(Questionnaire.status != "archived")
    if not history:
        stmt = stmt.where(Questionnaire.origin == "live")
    for w in q.split()[:8]:
        stmt = stmt.where(
            or_(
                *(
                    c.icontains(w, autoescape=True)
                    for c in (Questionnaire.title, Questionnaire.customer_name, Questionnaire.display_id)
                )
            )
        )
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = ctx.db.scalars(
        stmt.order_by(
            Questionnaire.origin.desc(),  # live before historical
            Questionnaire.status.desc(),
            func.coalesce(Questionnaire.received_at, Questionnaire.created_at).desc(),
        ).limit(limit)
    )
    return {
        "total": int(total),
        "items": [
            {
                "id": str(x.id),
                "display_id": x.display_id,
                "title": x.title,
                "customer": x.customer_name,
                "origin": x.origin,
                "status": x.status,
                "date": x.received_at.date().isoformat() if x.received_at else None,
            }
            for x in rows
        ],
    }
