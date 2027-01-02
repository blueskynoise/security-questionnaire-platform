"""Building the answer library from past answers (X4).

One action, whether AI is on or not. With AI, past answers are read in small groups and arranged into
topics; without it, recurring answers are grouped by subject. Either way the result is a list of
decisions for a person, and running it again asks only about what is new."""

from __future__ import annotations

import itertools
import logging
import math
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import numpy as np
from sqlalchemy import case, delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from sqp.ai.access import gateway_for
from sqp.ai.gateway import AIGateway, Cancelled
from sqp.ai.pricing import micros, price
from sqp.ai.readiness import assess
from sqp.auth.sessions import principal_of
from sqp.config import Settings, get_settings
from sqp.core.authz import Action, can
from sqp.history import normalize, restriction
from sqp.history import topics as decisions
from sqp.history.ingest import history_ctx, refresh_families
from sqp.history.jobs import again, system_ctx
from sqp.knowledge import semantic
from sqp.library import review
from sqp.library.prompts import ARRANGE
from sqp.library.reading import Reader
from sqp.models import (
    AnswerRestriction,
    AnswerVersion,
    LibraryResult,
    NormalizationRun,
    Questionnaire,
    Workspace,
)
from sqp.models._types import utcnow
from sqp.normalization import engine, topics
from sqp.processing.eligibility import Workload
from sqp.questionnaires.common import Ctx, conflict, not_found

logger = logging.getLogger(__name__)
ENGINE_VERSION = "topics-1"
# What one request about a full group uses, from the synthetic evaluation (docs/evidence/X4-library.md).
# For an estimate shown to people only; the usage ledger reserves and records the real figures.
TOKENS_IN, TOKENS_OUT, WORDINGS_PER_REQUEST = 4_500, 8_000, 24

STOP_MESSAGES = {
    "monthly_limit": "The monthly AI spending limit was reached.",
    "daily_limit": "The daily AI spending limit was reached.",
    "daily_requests": "The daily limit on AI requests was reached.",
    "price_unknown": "The selected model has no known price, so its cost cannot be limited.",
    "credential_missing": "The server has no API key for the AI connection.",
    "auth_failed": "The AI provider rejected the API key.",
    "permission_denied": "The API key may not use this model.",
    "model_not_found": "The AI provider does not offer the selected model.",
    "bad_request": "The AI provider did not accept the request.",
    "provider_unavailable": "The AI connection is not available on this server.",
    "repeated_failures": "The AI provider failed several times in a row.",
    "requester_not_authorized": "The person who started this no longer has access, so AI was not asked.",
}


# --- What there is, and what building would do --------------------------------------------------------


def state(ctx: Ctx, settings: Settings) -> dict[str, Any]:
    db = ctx.db
    ai = assess(db, settings, Workload.NORMALIZATION)
    answers, distinct, newest = db.execute(
        select(
            func.count(AnswerVersion.id),
            func.count(
                func.distinct(case((AnswerRestriction.restricted.is_(False), func.md5(AnswerVersion.text))))
            ),
            func.max(AnswerVersion.created_at),
        )
        .join(AnswerRestriction, AnswerRestriction.answer_version_id == AnswerVersion.id, isouter=True)
        .where(AnswerVersion.origin == "historical")
    ).one()
    last = db.scalars(
        select(NormalizationRun)
        .where(NormalizationRun.status == "completed")
        .order_by(NormalizationRun.created_at.desc())
    ).first()
    active = normalize.active_run(db)
    if active is not None and normalize.stalled(active):
        active = None  # its worker is gone; building again ends it
    latest = db.scalars(select(NormalizationRun).order_by(NormalizationRun.created_at.desc())).first()
    counts = review.tally(ctx)
    todo = sum(n for (s, c), n in counts.items() if s == "open" and c != "kept_out")
    # Analysed before wordings were grouped into decisions: each is one of its own until the next analysis.
    older = last is not None and "topics_new" not in last.stats
    return {
        "answers": answers,
        "questionnaires": db.scalar(
            select(func.count()).select_from(Questionnaire).where(Questionnaire.origin == "historical")
        ),
        # Something was imported, or left out, after the last analysis, or that was done the earlier way.
        "behind": bool(answers)
        and (
            last is None
            or older
            or last.input_count != answers
            or (newest is not None and newest > last.created_at)
        ),
        "older": older,
        "ai": {**ai, "estimate": _estimate(db, ai["model"], distinct, last)},
        "active": normalize.run_out(active) if active else None,
        "last": normalize.run_out(last) if last else None,
        "failed": normalize.run_out(latest) if latest is not None and latest.status == "failed" else None,
        "decisions": {
            "open": todo,
            "waiting": sum(n for (s, _), n in counts.items() if s == "waiting"),
            "deferred": sum(n for (s, _), n in counts.items() if s == "deferred"),
            "settled": sum(n for (s, _), n in counts.items() if s == "settled"),
            "kept_out": sum(n for (s, c), n in counts.items() if s == "open" and c == "kept_out"),
            "by_category": {c: n for (s, c), n in counts.items() if s == "open" and c != "kept_out"},
        },
    }


def _estimate(
    db: Session, model: str | None, distinct: int, last: NormalizationRun | None
) -> dict[str, Any] | None:
    if not model or not distinct:
        return None
    read = 0
    if last is not None and last.mode == "ai_assisted" and last.config.get("model") == model:
        read = sum(len(b) for b in last.blocks)
    new = max(0, distinct - read)
    requests = math.ceil(new / WORDINGS_PER_REQUEST)
    p = price(model)
    return {
        "wordings": new,
        "requests": requests,
        "usd": None if p is None else round(requests * micros(p, TOKENS_IN, TOKENS_OUT) / 1_000_000, 2),
    }


# --- Starting and stopping ----------------------------------------------------------------------------


def start(ctx: Ctx, settings: Settings, *, with_ai: bool | None = None) -> dict[str, Any]:
    """Start an analysis. Without a choice, AI is used when it is set up for this."""
    db = ctx.db
    ai = assess(db, settings, Workload.NORMALIZATION)
    if with_ai and not ai["ready"]:
        raise conflict(
            "ai_not_ready",
            "AI can't read past answers yet: " + " ".join(p["message"] for p in ai["problems"]),
            {"blocking": ai["problems"]},
        )
    if with_ai if with_ai is not None else ai["ready"]:
        config: dict[str, Any] = {"send": True, "destination_id": ai["destination_id"], "model": ai["model"]}
    elif db.scalar(select(LibraryResult.id).where(LibraryResult.prompt_digest == ARRANGE.digest).limit(1)):
        # AI arranged these answers before. What it returned is kept, and nothing new is sent.
        config = {"send": False}
    else:
        return normalize.start_run(ctx)
    return normalize.start_run(ctx, mode="ai_assisted", engine=ENGINE_VERSION, extra=config)


def cancel(ctx: Ctx, run_id: uuid.UUID) -> dict[str, Any]:
    ctx = history_ctx(ctx)
    run = ctx.db.get(NormalizationRun, run_id, with_for_update=True)
    if run is None:
        raise not_found("Analysis")
    if run.status == "queued":  # nothing has begun, so nothing has to be wound down
        normalize.end_cancelled(ctx, run)
    elif run.status == "running":
        run.status = "cancelling"
        ctx.event("normalization.run_cancel_requested", "normalization_run", run.id)
    return normalize.run_out(run)


# --- The job ------------------------------------------------------------------------------------------


def execute(
    run_id: uuid.UUID, sessions: sessionmaker[Session], settings: Settings, gateway: AIGateway | None
) -> str:
    """Read past answers in groups, then store the result in one transaction. Nothing is stored before the
    end. Each step with the database is repeated by itself when someone else was in its way, so that nothing
    is ever read, or paid for, twice."""

    def begin() -> tuple[uuid.UUID | None, dict[str, Any], list[list[str]], list[str]] | str:
        with sessions() as db:
            run = db.get(NormalizationRun, run_id, with_for_update=True)
            if run is None:
                return "missing"
            if run.status not in normalize.ACTIVE_RUNS:
                return run.status
            owner, config = run.requested_by, dict(run.config)
            if run.status == "queued":
                run.status, run.started_at = "running", utcnow()
            ctx = system_ctx(db, settings, owner)
            restriction.classify_answers(db)  # first, as an import does: both take a lock
            refresh_families(ctx)
            if config.get("send") and owner is not None:
                who = principal_of(db, owner)
                if who is None or not can(who, Action.HISTORY_IMPORT):
                    # Nothing more is sent for them. What was read before is still arranged.
                    config.update(send=False, stopped="requester_not_authorized")
            previous = _previous_blocks(db)
            called = list(db.scalars(select(Workspace.name)))
            db.commit()
            return owner, config, previous, called

    begun = _repeated(begin, run_id)
    if isinstance(begun, str):
        return begun
    owner, config, previous, called = begun

    def note(stage: str, done: int = 0, total: int = 0) -> None:
        with sessions() as own:
            row = own.get(NormalizationRun, run_id)
            if row is not None:
                row.progress = {"stage": stage, "done": done, "total": total, "at": utcnow().isoformat()}
                own.commit()

    def cancelled() -> bool:
        with sessions() as own:
            return own.scalar(select(NormalizationRun.status).where(NormalizationRun.id == run_id)) in (
                "cancelling",
                "cancelled",
                "failed",
            )

    send = bool(config.get("send"))
    reader = Reader(
        sessions,
        settings,
        gateway if send else None,
        run_id,
        uuid.UUID(config["destination_id"]) if send else None,
        str(config.get("model") or ""),
        cancelled,
        lambda done, total: note("reading", done, total),
        own=called,
    )
    reader.stopped = config.get("stopped")
    place = _Places(settings)  # remembers vectors, so arranging twice computes them once
    try:
        note("sorting")
        with sessions() as db:
            records = normalize.load_records(db)
            result = engine.run(records, normalize.engine_config(config))
            questions = {r.id: r.question for r in records}
            ws, clusters = topics.from_result(result, questions, decisions.KEPT_OUT)
            reader.prepare(db, result, ws, clusters)
            place.names = [r.customer for r in records]
        if cancelled():
            raise Cancelled()
        topics.arrange(ws, place.wordings(ws), reader.ask(ws), previous, place.embed)
    except Cancelled:
        return _cancelled(sessions, settings, run_id, owner)

    made: list[topics.Arrangement] = []
    found: list[dict[str, Any]] = []
    asked = dict(reader.stats)

    def plan(
        db: Session, result: engine.Result, questions: dict[str, str], decided: Any
    ) -> decisions.Arranged:
        """The same arrangement again, from stored results, over the history as it is at this moment."""
        stored = Reader(sessions, settings, None, run_id, None, "", own=called)
        stored._known = reader._known
        ws, clusters = topics.from_result(result, questions, decisions.KEPT_OUT)
        arrangement = topics.arrange(ws, place.wordings(ws), stored.ask(ws), previous, place.embed)
        made.append(arrangement)
        found.append(
            {
                "wordings": len(ws),
                "used": stored.used,
                "blocks": [[ws[i].key for i in b] for b in arrangement.blocks],
            }
        )
        return decisions.arranged(result, ws, clusters, arrangement, decided, questions)

    def store() -> str:
        made.clear()
        found.clear()
        with sessions() as db:
            status = normalize.execute_run(system_ctx(db, settings, owner), run_id, plan)
            run = db.get(NormalizationRun, run_id)
            if status != "completed" or run is None or not made:
                db.rollback()
                return _cancelled(sessions, settings, run_id, owner) if status == "cancelling" else status
            a = made[0]
            run.blocks = found[0]["blocks"]
            run.stats = {
                **run.stats,
                "model_calls": asked.get("requests", 0),
                "ai": {
                    "wordings": found[0]["wordings"],
                    "wordings_not_readable": asked.get("wordings_not_readable", 0),
                    "groups": a.asked,
                    "groups_without_result": a.unanswered,
                    "groups_reused": asked.get("groups_reused", 0),
                    "requests": asked.get("requests", 0),
                    "input_tokens": asked.get("input_tokens", 0),
                    "output_tokens": asked.get("output_tokens", 0),
                    "corrections": dict(a.corrections),
                    "set_aside": len(a.set_aside),
                    "stopped": reader.stopped,
                    "stopped_message": STOP_MESSAGES.get(reader.stopped or ""),
                },
            }
            if not a.unanswered:  # results for groups that no longer exist are of no further use
                db.execute(
                    delete(LibraryResult).where(
                        LibraryResult.key.notin_(found[0]["used"]),
                        LibraryResult.created_at < utcnow() - timedelta(days=30),
                    )
                )
            db.commit()
            return status

    note("storing")
    return _repeated(store, run_id)


def _repeated[T](step: Callable[[], T], run_id: uuid.UUID) -> T:
    for attempt in itertools.count(1):
        try:
            return step()
        except Exception as exc:
            if not again(exc, attempt, "building the library", str(run_id)):
                raise
    raise AssertionError("unreachable")


def _cancelled(
    sessions: sessionmaker[Session], settings: Settings, run_id: uuid.UUID, owner: uuid.UUID | None
) -> str:
    with sessions() as db:
        run = db.get(NormalizationRun, run_id, with_for_update=True)
        if run is None or run.status not in normalize.ACTIVE_RUNS:
            return run.status if run else "missing"
        normalize.end_cancelled(system_ctx(db, settings, owner), run)
        db.commit()
        return run.status


def _previous_blocks(db: Session) -> list[list[str]]:
    run = db.scalars(
        select(NormalizationRun)
        .where(NormalizationRun.status == "completed", NormalizationRun.mode == "ai_assisted")
        .order_by(NormalizationRun.created_at.desc())
    ).first()
    return list(run.blocks) if run else []


class _Places:
    """Where wordings lie relative to each other: with the local embedding model when it is installed, by
    shared words otherwise. Used only to put related wordings into one request. Customer names are left
    out, as in every other use of the embedding model."""

    def __init__(self, settings: Settings) -> None:
        ranker = semantic.ranker(settings)
        self._embedder = ranker.embedder if ranker else None
        self._known: dict[str, Any] = {}
        self.names: list[str | None] = []

    def embed(self, texts: list[str]) -> topics.Vectors:
        if self._embedder is None:
            return topics.vectors(texts)
        new = [t for t in dict.fromkeys(texts) if t not in self._known]
        if new:
            hidden = semantic.neutral(new, self.names)
            self._known.update(zip(new, self._embedder.embed(hidden), strict=True))
        return np.stack([self._known[t] for t in texts])

    def wordings(self, ws: list[topics.Wording]) -> topics.Vectors:
        if not ws:
            return np.zeros((0, 1), dtype=np.float32)
        if self._embedder is None:
            return topics.vectors([f"{w.about or w.text} {w.question}" for w in ws])
        said = self.embed([w.about or w.text for w in ws])
        return topics.unit(said + 0.5 * self.embed([w.question for w in ws]))


def run_build_job(
    run_id: str,
    factory: sessionmaker[Session] | None = None,
    settings: Settings | None = None,
    gateway: AIGateway | None = None,
) -> str:
    from sqp.history.jobs import _factory, _sqlstate

    make = factory or _factory()
    cfg = settings or get_settings()
    rid = uuid.UUID(run_id)
    try:
        return execute(rid, make, cfg, gateway or gateway_for(make, cfg))
    except Exception as exc:
        # Type and SQLSTATE only: exception text can quote answers.
        error_type = type(exc).__name__
        logger.error(
            "building the library failed: %s %s", error_type, _sqlstate(exc), extra={"run_id": run_id}
        )
    with make() as db:
        run = db.get(NormalizationRun, rid)
        normalize.mark_run_failed(system_ctx(db, cfg, run.requested_by if run else None), rid, error_type)
        db.commit()
    return "failed"
