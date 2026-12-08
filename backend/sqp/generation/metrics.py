"""M5 metrics: what happened, counted from records (deterministic observations).

Everything under `observed` is a count or sum of stored facts. `derived` holds simple ratios of those
counts; they describe the workflow, not the quality or truth of any answer, and no judgment inferred by
a model is mixed in. No time tracking: durations are machine-measured request times only.
"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any

from sqlalchemy import false, func, or_, select
from sqlalchemy.orm import Session

from sqp.models import (
    AIUsage,
    AnswerVersion,
    GenerationResult,
    GenerationRun,
    ProcessingDecision,
    Question,
    Questionnaire,
)
from sqp.models.questionnaires import RESOLVED_STATUSES


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


def compute(db: Session, questionnaire_id: uuid.UUID | None = None) -> dict[str, Any]:
    runs_q = select(GenerationRun)
    if questionnaire_id is not None:
        runs_q = runs_q.where(GenerationRun.questionnaire_id == questionnaire_id)
    run_rows = list(db.scalars(runs_q))
    run_ids = [r.id for r in run_rows]
    results = (
        list(db.scalars(select(GenerationResult).where(GenerationResult.run_id.in_(run_ids))))
        if run_ids
        else []
    )
    outcomes = Counter(r.outcome for r in results if r.outcome != "pending")
    insufficient = Counter(r.reason or "unknown" for r in results if r.outcome == "insufficient")
    failures = Counter(r.reason or "unknown" for r in results if r.outcome in ("failed", "refused"))
    flags = Counter(f for r in results for f in (r.flags or []))
    with_retrieval = [r for r in results if r.retrieval]
    eligible_counts = [int((r.retrieval or {}).get("eligible") or 0) for r in with_retrieval]
    cited = {rid for r in results for rid in (r.cited_revision_ids or [])}

    usage_q = select(AIUsage)
    if questionnaire_id is not None:
        usage_q = usage_q.where(AIUsage.run_id.in_(run_ids)) if run_ids else usage_q.where(false())
    usage = list(db.scalars(usage_q))
    usage_status = Counter(u.status for u in usage)
    usage_errors = Counter(u.error_code for u in usage if u.error_code)
    reported = [u for u in usage if u.usage_reported]
    durations = [u.duration_ms for u in usage if u.duration_ms is not None]

    qfilter = [Questionnaire.origin == "live"]
    if questionnaire_id is not None:
        qfilter.append(Questionnaire.id == questionnaire_id)
    questions = list(
        db.execute(
            select(Question.status, Question.approved_answer_version_id, Question.current_answer_version_id)
            .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
            .where(*qfilter)
        )
    )
    approved_ids = [q[1] for q in questions if q[0] == "approved" and q[1]]
    origins = (
        dict(
            db.execute(
                select(AnswerVersion.id, AnswerVersion.origin).where(AnswerVersion.id.in_(approved_ids))
            ).all()
        )
        if approved_ids
        else {}
    )
    approved_by_origin = Counter(origins.get(i, "unknown") for i in approved_ids)

    def versions(origin: str) -> int:
        return int(
            db.scalar(
                select(func.count())
                .select_from(AnswerVersion)
                .join(Question, Question.id == AnswerVersion.question_id)
                .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
                .where(*qfilter, AnswerVersion.origin == origin)
            )
            or 0
        )

    draft_versions, edited_versions = versions("ai_draft"), versions("ai_draft_edited")
    denied_q = (
        select(func.count())
        .select_from(ProcessingDecision)
        .where(ProcessingDecision.workload == "generation", ProcessingDecision.outcome == "denied")
    )
    if questionnaire_id is not None:
        denied_q = denied_q.where(
            or_(*[ProcessingDecision.caller_ref.like(f"generation:{r}:%") for r in run_ids])
            if run_ids
            else ProcessingDecision.id.is_(None)
        )
    denied = int(db.scalar(denied_q) or 0)
    unresolved = sum(1 for q in questions if q[0] not in RESOLVED_STATUSES)
    manual_resolution = sum(
        n for o, n in approved_by_origin.items() if o not in ("ai_draft", "ai_draft_edited")
    ) + sum(1 for q in questions if q[0] in ("not_applicable", "restricted"))
    attempted = sum(outcomes.values())
    observed = {
        "runs": len(run_rows),
        "runs_by_status": dict(Counter(r.status for r in run_rows)),
        "questions_attempted": attempted,
        "outcomes": dict(outcomes),
        "insufficient_by_reason": dict(insufficient),
        "failures_by_reason": dict(failures),
        "validation_flags": dict(flags),
        "retrieval_attempts": len(with_retrieval),
        "retrieval_with_eligible_knowledge": sum(1 for n in eligible_counts if n > 0),
        "retrieval_eligible_statements_total": sum(eligible_counts),
        "knowledge_statements_cited_distinct": len(cited),
        "model_requests": len(usage),
        "model_requests_by_status": dict(usage_status),
        "model_errors": dict(usage_errors),
        "reported_input_tokens": sum(u.input_tokens or 0 for u in reported),
        "reported_output_tokens": sum(u.output_tokens or 0 for u in reported),
        "requests_with_unknown_usage": sum(1 for u in usage if u.status in ("unknown", "reserved")),
        "estimated_cost_usd": round(sum(u.cost_micros for u in usage) / 1_000_000, 6),
        "request_duration_ms_total": sum(durations),
        "ai_draft_versions": draft_versions,
        "ai_draft_edited_versions": edited_versions,
        "approved_by_answer_origin": dict(approved_by_origin),
        "approved_unedited_ai_drafts": approved_by_origin.get("ai_draft", 0),
        "approved_edited_ai_drafts": approved_by_origin.get("ai_draft_edited", 0),
        "resolved_manually": manual_resolution,
        "unresolved_questions": unresolved,
        "authorization_denials": denied,
    }
    derived = {
        "drafted_share_of_attempted": _ratio(
            outcomes.get("drafted", 0) + outcomes.get("suggested", 0), attempted
        ),
        "insufficient_share_of_attempted": _ratio(outcomes.get("insufficient", 0), attempted),
        "unedited_share_of_approved_ai_drafts": _ratio(
            approved_by_origin.get("ai_draft", 0),
            approved_by_origin.get("ai_draft", 0) + approved_by_origin.get("ai_draft_edited", 0),
        ),
        "mean_request_ms": round(sum(durations) / len(durations)) if durations else None,
    }
    return {
        "scope": {"questionnaire_id": str(questionnaire_id) if questionnaire_id else None},
        "observed": observed,
        "derived": derived,
        "notes": [
            "Observed values are counts of stored records. Derived values are ratios of them and say nothing "
            "about answer quality.",
            "Estimated cost uses list prices and provider-reported tokens; requests with unknown usage "
            "count at their reserved maximum. The provider's billing is authoritative.",
        ],
    }
