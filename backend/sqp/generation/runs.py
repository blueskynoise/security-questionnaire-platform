"""Generation runs: start (one, selected or all unresolved questions), progress, cancel, apply.

A run is executed by the worker one question at a time, each in its own transactions, so progress is
visible as it happens and a cancellation takes effect before the next question (an in-flight provider
request finishes or times out first; nothing further is sent). Only one run per questionnaire is active
at a time.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from sqp.ai.budget import ai_settings
from sqp.ai.gateway import AIGateway
from sqp.ai.readiness import readiness
from sqp.auth.sessions import principal_of
from sqp.config import Settings
from sqp.core.events import record_event
from sqp.generation.outcomes import category
from sqp.generation.pipeline import Outcome, StopRun, generate_question, record
from sqp.models import AIDestination, GenerationResult, GenerationRun, Question, Questionnaire
from sqp.models._types import utcnow
from sqp.models.questionnaires import RESOLVED_STATUSES
from sqp.processing.eligibility import Workload
from sqp.questionnaires import answers
from sqp.questionnaires.common import Ctx, ServiceError, conflict, not_found

logger = logging.getLogger(__name__)
ACTIVE = ("queued", "running", "cancelling")
MAX_CONSECUTIVE_FAILURES = 3
CLOSEST = 3
# One question takes at most a few minutes (bounded attempts, each with a timeout). An active run with no
# progress for this long lost its worker (crash, redeploy) and is finished as interrupted.
STALE_AFTER = timedelta(minutes=15)

STOP_MESSAGES = {
    "monthly_limit": "Stopped: the monthly AI spending limit was reached.",
    "daily_limit": "Stopped: the daily AI spending limit was reached.",
    "daily_requests": "Stopped: the daily AI request limit was reached.",
    "price_unknown": "Stopped: the selected model has no known price, so its cost cannot be limited.",
    "credential_missing": "Stopped: the provider credential is not configured on the server.",
    "auth_failed": "Stopped: the provider rejected the credential.",
    "permission_denied": "Stopped: the provider credential lacks permission for this model.",
    "model_not_found": "Stopped: the provider does not offer the selected model.",
    "provider_unavailable": "Stopped: the provider is unavailable.",
    "repeated_failures": "Stopped after repeated provider failures.",
    "requester_inactive": "Stopped: the person who started the run no longer has access.",
    "requester_not_authorized": "Stopped: the person who started the run can no longer read this.",
    "worker_interrupted": "Stopped: the background worker was interrupted. Start the run again.",
}


def _last_activity(db: Session, run: GenerationRun) -> Any:
    latest = db.scalar(select(func.max(GenerationResult.updated_at)).where(GenerationResult.run_id == run.id))
    return max(t for t in (run.created_at, run.started_at, latest) if t is not None)


def is_stale(db: Session, run: GenerationRun) -> bool:
    from sqp.jobs.enqueue import waiting
    from sqp.jobs.tasks import generate_answers

    if run.status not in ACTIVE or utcnow() - _last_activity(db, run) < STALE_AFTER:
        return False
    # Not begun: it waits behind other work, such as a long update of the library, unless its job is gone.
    return run.status != "queued" or not waiting(db, generate_answers, run_id=str(run.id))


def finish_if_stale(db: Session, run: GenerationRun) -> bool:
    """Finish an active run whose worker stopped making progress (crash or redeploy), so the
    questionnaire is not blocked by a run that will never end. Unattempted questions are marked
    cancelled with the reason. Returns True if the run was finished here."""
    if not is_stale(db, run):
        return False
    pending = list(
        db.scalars(
            select(GenerationResult).where(
                GenerationResult.run_id == run.id, GenerationResult.outcome == "pending"
            )
        )
    )
    for res in pending:
        record(db, res, Outcome("cancelled", "worker_interrupted", STOP_MESSAGES["worker_interrupted"]))
    db.flush()
    _count(db, run)
    run.status, run.error_code, run.finished_at = "failed", "worker_interrupted", utcnow()
    _event(
        db,
        "generation.run_finished",
        run,
        {"status": run.status, "counts": run.counts, "error": run.error_code},
    )
    db.flush()
    return True


def _load_qn(ctx: Ctx, questionnaire_id: uuid.UUID) -> Questionnaire:
    qn = ctx.db.get(Questionnaire, questionnaire_id)
    if qn is None or qn.origin != "live":
        raise not_found("Questionnaire")
    return qn


def start(
    ctx: Ctx,
    settings: Settings,
    questionnaire_id: uuid.UUID,
    *,
    scope: str,
    question_ids: list[uuid.UUID] | None,
    destination_id: uuid.UUID,
) -> GenerationRun:
    from sqp.jobs.enqueue import defer
    from sqp.jobs.tasks import generate_answers

    qn = _load_qn(ctx, questionnaire_id)
    if qn.status != "open":
        raise conflict("questionnaire_closed", "Reopen the questionnaire to generate drafts.")
    if scope not in ("one", "selected", "unresolved"):
        raise ServiceError(422, "invalid_scope", "Scope is one, selected or unresolved.")
    dest = ctx.db.get(AIDestination, destination_id)
    if dest is None:
        raise not_found("AI destination")
    blocking = readiness(ctx.db, settings, dest, Workload.GENERATION)
    if blocking:
        raise conflict(
            "ai_not_ready",
            "AI drafting isn't ready here: " + " ".join(b["message"] for b in blocking),
            {"blocking": blocking},
        )
    ctx.db.execute(select(Questionnaire.id).where(Questionnaire.id == qn.id).with_for_update())
    for stale in ctx.db.scalars(
        select(GenerationRun)
        .where(GenerationRun.questionnaire_id == qn.id, GenerationRun.status.in_(ACTIVE))
        .with_for_update()
    ):
        finish_if_stale(ctx.db, stale)
    active = ctx.db.scalar(
        select(GenerationRun.id).where(
            GenerationRun.questionnaire_id == qn.id, GenerationRun.status.in_(ACTIVE)
        )
    )
    if active is not None:
        raise conflict("run_in_progress", "A generation run is already in progress.", {"run_id": str(active)})
    stmt = select(Question).where(Question.questionnaire_id == qn.id).order_by(Question.ordinal)
    if scope == "unresolved":
        stmt = stmt.where(
            Question.status.not_in(RESOLVED_STATUSES), Question.current_answer_version_id.is_(None)
        )
        questions = list(ctx.db.scalars(stmt))
    else:
        ids = list(dict.fromkeys(question_ids or []))
        if not ids or (scope == "one" and len(ids) != 1):
            raise ServiceError(422, "invalid_selection", "Select the questions to draft.")
        questions = list(ctx.db.scalars(stmt.where(Question.id.in_(ids))))
        if len(questions) != len(ids):
            raise not_found("Question")
    limit = ai_settings(ctx.db).max_questions_per_run
    if not questions:
        raise conflict("nothing_to_generate", "There are no unanswered, unresolved questions to draft.")
    if len(questions) > limit:
        raise conflict(
            "too_many_questions",
            f"A run is limited to {limit} questions. Select fewer, or raise the limit in AI settings.",
            {"limit": limit, "requested": len(questions)},
        )
    run = GenerationRun(
        questionnaire_id=qn.id,
        requested_by=ctx.principal.person_id,
        scope=scope,
        status="queued",
        destination_id=dest.id,
        model=dest.model,
        total=len(questions),
        done=0,
        counts={},
    )
    ctx.db.add(run)
    ctx.db.flush()
    for i, q in enumerate(questions):
        ctx.db.add(GenerationResult(run_id=run.id, question_id=q.id, ordinal=i, outcome="pending"))
    ctx.db.flush()
    defer(ctx.db, generate_answers, run_id=str(run.id))
    ctx.event(
        "generation.run_started",
        "generation_run",
        run.id,
        key=f"generation.run_started:{run.id}",
        correlation_id=qn.id,
        payload={
            "scope": scope,
            "total": len(questions),
            "model": dest.model,
            "destination_id": str(dest.id),
        },
    )
    return run


def cancel(ctx: Ctx, run_id: uuid.UUID) -> GenerationRun:
    run = ctx.db.get(GenerationRun, run_id, with_for_update=True)
    if run is None:
        raise not_found("Generation run")
    _load_qn(ctx, run.questionnaire_id)
    if finish_if_stale(ctx.db, run) or run.status not in ("queued", "running"):
        return run
    run.status = "cancelling"
    ctx.event(
        "generation.run_cancel_requested",
        "generation_run",
        run.id,
        correlation_id=run.questionnaire_id,
        payload={"done": run.done, "total": run.total},
    )
    return run


def _count(db: Session, run: GenerationRun) -> None:
    """From the results themselves, so that a question saved just before a worker died counts once."""
    outcomes = db.scalars(select(GenerationResult.outcome).where(GenerationResult.run_id == run.id))
    counts = Counter(o for o in outcomes if o != "pending")
    run.counts, run.done = dict(counts), counts.total()


def _stop_kind(code: str) -> str:
    """Outcome of the questions not attempted after a run stopped."""
    if code in ("monthly_limit", "daily_limit", "daily_requests", "price_unknown"):
        return "budget"
    return "cancelled"


def _status(sessions: sessionmaker[Session], run_id: uuid.UUID) -> str | None:
    with sessions() as db:
        return db.scalar(select(GenerationRun.status).where(GenerationRun.id == run_id))


def _event(db: Session, type_: str, run: GenerationRun, payload: dict[str, Any]) -> None:
    record_event(
        db,
        type=type_,
        subject_type="generation_run",
        subject_id=run.id,
        idempotency_key=f"{type_}:{run.id}:{payload.get('question_id', '')}",
        actor_type="system",
        actor_id=run.requested_by,
        correlation_id=run.questionnaire_id,
        payload=payload,
    )


@contextmanager
def _alone(sessions: sessionmaker[Session], run_id: uuid.UUID) -> Iterator[bool]:
    """Whether this is the only worker on a run. The database forgets it when the worker's connection ends,
    so a run whose worker died can be taken over, and one whose worker is only slow can't."""
    key = int.from_bytes(run_id.bytes[-8:], signed=True)
    with sessions.kw["bind"].connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        mine = bool(conn.scalar(select(func.pg_try_advisory_lock(key))))
        try:
            yield mine
        finally:
            if mine:
                conn.execute(select(func.pg_advisory_unlock(key)))


def execute(
    run_id: uuid.UUID, sessions: sessionmaker[Session], settings: Settings, gateway: AIGateway
) -> str:
    with _alone(sessions, run_id) as mine:
        if not mine:
            return _status(sessions, run_id) or "missing"
        return _execute(run_id, sessions, settings, gateway)


def _execute(
    run_id: uuid.UUID, sessions: sessionmaker[Session], settings: Settings, gateway: AIGateway
) -> str:
    with sessions() as db:
        run = db.get(GenerationRun, run_id, with_for_update=True)
        if run is None:
            return "missing"
        if run.status not in ACTIVE:
            return run.status  # already executed (a retried job)
        # A run whose worker died goes on with the questions that are left.
        if run.status == "queued":
            run.status, run.started_at = "running", utcnow()
        db.commit()
    stop: str | None = None
    failures = 0
    with sessions() as db:
        pending = list(
            db.scalars(
                select(GenerationResult.id)
                .where(GenerationResult.run_id == run_id, GenerationResult.outcome == "pending")
                .order_by(GenerationResult.ordinal)
            )
        )
    for rid in pending:
        if stop is None:
            now = _status(sessions, run_id)
            if now not in ACTIVE:  # ended meanwhile, because this worker seemed to be gone
                return now or "missing"
            stop = "cancelled" if now == "cancelling" else None
        if stop is not None:
            message = "Cancelled." if stop == "cancelled" else STOP_MESSAGES.get(stop, "Stopped.")
            out = Outcome(_stop_kind(stop), stop, message)
        else:
            try:
                out = generate_question(sessions, settings, gateway, run_id, rid)
            except StopRun as exc:
                stop = exc.code
                out = Outcome(
                    "budget" if _stop_kind(exc.code) == "budget" else "failed",
                    exc.code,
                    STOP_MESSAGES.get(exc.code, "Stopped."),
                )
            except Exception as exc:  # an unexpected error fails one question, never the whole worker
                logger.exception("generation failed for one question", extra={"run_id": str(run_id)})
                out = Outcome(
                    "failed",
                    type(exc).__name__[:60],
                    "Drafting failed unexpectedly. Retry or answer manually.",
                )
            # A draft that broke a rule says nothing about the provider, so it never stops the run.
            failed = out.outcome == "failed" and out.reason != "validation_failed"
            failures = failures + 1 if failed else 0
            if failures >= MAX_CONSECUTIVE_FAILURES and stop is None:
                stop = "repeated_failures"
        with sessions() as db:
            run = db.get(GenerationRun, run_id, with_for_update=True)
            res = db.get(GenerationResult, rid)
            assert run is not None and res is not None
            record(db, res, out)
            db.flush()
            _count(db, run)
            _event(
                db,
                "generation.question_completed",
                run,
                {
                    "question_id": str(res.question_id),
                    "outcome": out.outcome,
                    "reason": out.reason,
                    "flags": res.flags,
                    "considered": len(res.considered_revision_ids or []),
                    "cited": len(res.cited_revision_ids or []),
                    "retrieval_eligible": (res.retrieval or {}).get("eligible"),
                    "retrieval_ineligible": (res.retrieval or {}).get("ineligible"),
                    "input_tokens": res.input_tokens,
                    "output_tokens": res.output_tokens,
                    "usage_reported": res.input_tokens is not None and res.output_tokens is not None,
                    "duration_ms": res.duration_ms,
                    "model": run.model,
                },
            )
            db.commit()
    with sessions() as db:
        run = db.get(GenerationRun, run_id, with_for_update=True)
        assert run is not None
        if run.status not in ACTIVE:
            return run.status
        _count(db, run)
        if stop == "cancelled":
            run.status = "cancelled"
        elif stop is not None:
            run.status, run.error_code = "failed", stop
        else:
            run.status = "completed"
        run.finished_at = utcnow()
        _event(
            db, "generation.run_finished", run, {"status": run.status, "counts": run.counts, "error": stop}
        )
        db.commit()
        return run.status


def apply_suggestion(ctx: Ctx, result_id: uuid.UUID, base_version_id: uuid.UUID | None) -> dict[str, Any]:
    """A person deliberately replaces the current answer with a generated suggestion. The suggestion
    applies only on top of the answer it was generated beside (or the version the person confirms), and
    the cited statements are rechecked now."""
    res = ctx.db.get(GenerationResult, result_id, with_for_update=True)
    if res is None or res.outcome != "suggested" or not res.suggested_text:
        raise not_found("Suggestion")
    run = ctx.db.get(GenerationRun, res.run_id)
    assert run is not None
    _load_qn(ctx, run.questionnaire_id)
    if res.applied_at is not None:
        raise conflict("already_applied", "This suggestion was already applied.")
    out = answers.save_generated(
        ctx,
        res.question_id,
        base_version_id,
        res.suggested_choice,
        res.suggested_text,
        list(res.cited_revision_ids or []),
        run_id=run.id,
    )
    res.applied_at, res.answer_version_id = utcnow(), uuid.UUID(out["question"]["current"]["id"])
    ctx.event(
        "generation.suggestion_applied",
        "question",
        res.question_id,
        correlation_id=run.questionnaire_id,
        payload={
            "result_id": str(res.id),
            "run_id": str(run.id),
            "replaced_version_id": str(base_version_id),
        },
    )
    return out


def dismiss_suggestion(ctx: Ctx, result_id: uuid.UUID) -> None:
    res = ctx.db.get(GenerationResult, result_id, with_for_update=True)
    if res is None or res.outcome != "suggested":
        raise not_found("Suggestion")
    run = ctx.db.get(GenerationRun, res.run_id)
    assert run is not None
    _load_qn(ctx, run.questionnaire_id)
    res.suggested_text, res.suggested_choice = None, None
    res.outcome, res.reason = "skipped", "suggestion_dismissed"
    res.updated_at = utcnow()
    ctx.event(
        "generation.suggestion_dismissed",
        "question",
        res.question_id,
        correlation_id=run.questionnaire_id,
        payload={"result_id": str(res.id), "run_id": str(run.id)},
    )


def run_out(run: GenerationRun, *, interrupted: bool = False) -> dict[str, Any]:
    """`interrupted`: its worker is gone (`is_stale`), and the next action on it will record that."""
    error = "worker_interrupted" if interrupted else run.error_code
    return {
        "id": str(run.id),
        "questionnaire_id": str(run.questionnaire_id),
        "scope": run.scope,
        "status": "failed" if interrupted else run.status,
        "model": run.model,
        "total": run.total,
        "done": run.done,
        "counts": run.counts or {},
        "error_code": error,
        "error_message": STOP_MESSAGES.get(error) if error else None,
        "created_at": run.created_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def closest_ids(res: GenerationResult) -> list[uuid.UUID]:
    """The best-matching statements the AI read, for a question it left unanswered: the reviewer starts
    from them instead of searching again."""
    if res.outcome not in ("insufficient", "failed", "refused", "not_authorized"):
        return []
    cited = set(res.cited_revision_ids or [])
    return [r for r in res.considered_revision_ids or [] if r not in cited][:CLOSEST]


def result_out(res: GenerationResult, statements: dict[uuid.UUID, dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": str(res.id),
        "run_id": str(res.run_id),
        "question_id": str(res.question_id),
        "outcome": res.outcome,
        "reason": res.reason,
        "category": category(res.outcome, res.reason, res.retrieval),
        "explanation": res.explanation,
        "flags": list(res.flags or []),
        "model_status": res.model_status,
        "retrieval": res.retrieval or {},
        "cited": [statements[r] for r in res.cited_revision_ids or [] if r in statements],
        "closest": [statements[r] for r in closest_ids(res) if r in statements],
        "considered_count": len(res.considered_revision_ids or []),
        "suggestion": {
            "choice": res.suggested_choice,
            "text": res.suggested_text,
            "base_version_id": str(res.base_version_id) if res.base_version_id else None,
        }
        if res.outcome == "suggested" and res.suggested_text
        else None,
        "answer_version_id": str(res.answer_version_id) if res.answer_version_id else None,
        "applied": res.applied_at is not None,
        "input_tokens": res.input_tokens,
        "output_tokens": res.output_tokens,
        "updated_at": (res.updated_at or res.created_at).isoformat(),
    }


def latest_results(db: Session, questionnaire_id: uuid.UUID) -> list[GenerationResult]:
    """The most recent finished result per question of this questionnaire."""
    sub = (
        select(
            GenerationResult.id,
            func.row_number()
            .over(partition_by=GenerationResult.question_id, order_by=GenerationResult.created_at.desc())
            .label("rn"),
        )
        .join(GenerationRun, GenerationRun.id == GenerationResult.run_id)
        .where(GenerationRun.questionnaire_id == questionnaire_id, GenerationResult.outcome != "pending")
        .subquery()
    )
    ids = db.scalars(select(sub.c.id).where(sub.c.rn == 1))
    return list(db.scalars(select(GenerationResult).where(GenerationResult.id.in_(ids))))


def pending_questions(db: Session, questionnaire_id: uuid.UUID) -> list[uuid.UUID]:
    """Questions an active run has still to draft. Their previous result is out of date, not current."""
    return list(
        db.scalars(
            select(GenerationResult.question_id)
            .join(GenerationRun, GenerationRun.id == GenerationResult.run_id)
            .where(
                GenerationRun.questionnaire_id == questionnaire_id,
                GenerationRun.status.in_(ACTIVE),
                GenerationResult.outcome == "pending",
            )
        )
    )


def principal_ok(db: Session, run: GenerationRun) -> bool:
    return principal_of(db, run.requested_by) is not None
