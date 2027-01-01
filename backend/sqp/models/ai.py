"""M5: AI usage ledger and answer-generation runs.

`ai_usage` is the spending ledger. Every provider attempt reserves its worst-case cost *before* the call
(under a lock, so concurrent jobs cannot overshoot a limit together) and is settled afterwards with the
provider-reported usage. Usage the provider did not report stays counted at the reserved maximum and is
marked `usage_reported = false`: unknown usage is never reported as zero. No table here stores prompt,
question, knowledge or answer text.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sqp.db import Base
from sqp.models._types import OptTimestamp, Timestamp, UUIDPk

USAGE_STATUSES = ("reserved", "settled", "unknown", "not_billed")
RUN_STATUSES = ("queued", "running", "cancelling", "cancelled", "completed", "failed")
RESULT_OUTCOMES = (
    "pending",
    "drafted",
    "suggested",
    "insufficient",
    "skipped",
    "not_authorized",
    "refused",
    "failed",
    "budget",
    "cancelled",
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


class AIUsage(Base):
    __tablename__ = "ai_usage"
    __table_args__ = (
        CheckConstraint(_in("status", USAGE_STATUSES), name="status"),
        Index("ix_ai_usage_created", "created_at"),
    )

    id: Mapped[UUIDPk]
    decision_id: Mapped[uuid.UUID] = mapped_column(Uuid)  # processing_decisions.id of the attempt
    workload: Mapped[str] = mapped_column(String(40))
    provider: Mapped[str] = mapped_column(String(60))
    model: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="reserved")
    # Micro-dollars (1e-6 USD). `reserved_micros` is the worst case; `cost_micros` what counts now.
    reserved_micros: Mapped[int] = mapped_column(BigInteger)
    cost_micros: Mapped[int] = mapped_column(BigInteger)
    cost_basis: Mapped[str] = mapped_column(String(20), default="reserved")  # reserved|reported_usage|none
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    usage_reported: Mapped[bool] = mapped_column(Boolean, default=False)
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(60))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[Timestamp]
    settled_at: Mapped[OptTimestamp]


class GenerationRun(Base):
    __tablename__ = "generation_runs"
    __table_args__ = (CheckConstraint(_in("status", RUN_STATUSES), name="status"),)

    id: Mapped[UUIDPk]
    questionnaire_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("questionnaires.id"), index=True)
    requested_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("people.id"))
    scope: Mapped[str] = mapped_column(String(20))  # one|selected|unresolved
    status: Mapped[str] = mapped_column(String(20), default="queued")
    destination_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    model: Mapped[str] = mapped_column(String(200))
    total: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[int] = mapped_column(Integer, default=0)
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[Timestamp]
    started_at: Mapped[OptTimestamp]
    finished_at: Mapped[OptTimestamp]


class GenerationResult(Base):
    """One question's outcome in one run. `explanation` is a short, user-facing sentence written by the
    pipeline or the model (never chain-of-thought); `flags` are deterministic validation findings."""

    __tablename__ = "generation_results"
    __table_args__ = (
        CheckConstraint(_in("outcome", RESULT_OUTCOMES), name="outcome"),
        Index("ix_generation_results_question", "question_id", "created_at"),
    )

    id: Mapped[UUIDPk]
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("generation_runs.id", ondelete="CASCADE"))
    question_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("questions.id", ondelete="CASCADE"))
    ordinal: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(20), default="pending")
    reason: Mapped[str | None] = mapped_column(String(60))
    explanation: Mapped[str | None] = mapped_column(Text)
    # The generated answer when it was not applied (a suggestion beside an existing answer).
    suggested_choice: Mapped[str | None] = mapped_column(Text)
    suggested_text: Mapped[str | None] = mapped_column(Text)
    answer_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    base_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    cited_revision_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), default=list)
    considered_revision_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), default=list)
    flags: Mapped[list[str]] = mapped_column(ARRAY(String(60)), default=list)
    retrieval: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    model_status: Mapped[str | None] = mapped_column(String(30))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    applied_at: Mapped[OptTimestamp]
    created_at: Mapped[Timestamp]
    updated_at: Mapped[OptTimestamp]
