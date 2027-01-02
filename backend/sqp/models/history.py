"""M3: historical import batches, questionnaire families, normalization runs and proposals (03 §2).

Historical answers themselves are `answer_versions` with origin `historical` on questionnaires with
origin `historical`; nothing here duplicates their wording. Proposals are candidates only: nothing in
M3 creates knowledge, authorizes disclosure or makes a candidate usable for generation (INV-5).
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sqp.db import Base
from sqp.models._types import OptTimestamp, Timestamp, UUIDPk

BATCH_STATUSES = ("open", "processing", "completed", "completed_with_issues")
INGEST_STATES = (
    "queued",
    "processing",
    "extracted",
    "awaiting_mapping",
    "duplicate",
    "expanded",
    "unsupported",
    "failed",
    "rejected",
    "excluded",
)
RUN_STATUSES = ("queued", "running", "cancelling", "cancelled", "completed", "failed")
PROPOSAL_STATUSES = (
    "open",
    "accepted",
    "edited_accepted",
    "rejected",
    "deferred",
    "history_only",
    "superseded",
    "merged",
)
PROPOSAL_ROUTES = ("recurrence", "explicit", "live_demand", "attention")
CONFLICT_KINDS = (
    "contradiction",
    "value_conflict",
    "overstatement",
    "stronger_weaker",
    "outdated",
    "scope_variant",
)
TOPIC_STATUSES = ("open", "waiting", "deferred", "settled", "superseded")
TOPIC_CATEGORIES = ("ready", "choice", "conflict", "outdated", "scope", "expert", "kept_out")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


class ImportBatch(Base):
    __tablename__ = "import_batches"
    __table_args__ = (
        CheckConstraint(_in("kind", ("historical", "live")), name="kind"),
        CheckConstraint(_in("status", BATCH_STATUSES), name="status"),
    )

    id: Mapped[UUIDPk]
    display_id: Mapped[str] = mapped_column(String(20), unique=True)
    kind: Mapped[str] = mapped_column(String(20), default="historical")
    label: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(30), default="open")
    # Operator-supplied defaults for every file of the batch; each value is optional and stays unknown
    # when not given.
    defaults: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp]


class QuestionnaireRelation(Base):
    """A detected copy or revision between two historical questionnaires (02 §5 step 2)."""

    __tablename__ = "questionnaire_relations"
    __table_args__ = (
        CheckConstraint(_in("kind", ("copy", "revision")), name="kind"),
        UniqueConstraint("older_id", "newer_id", name="pair"),
    )

    id: Mapped[UUIDPk]
    older_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("questionnaires.id", ondelete="CASCADE"))
    newer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("questionnaires.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    overlap: Mapped[float] = mapped_column(Float)
    created_at: Mapped[Timestamp]


class NormalizationRun(Base):
    __tablename__ = "normalization_runs"
    __table_args__ = (
        CheckConstraint(_in("status", RUN_STATUSES), name="status"),
        CheckConstraint(_in("mode", ("deterministic", "ai_assisted")), name="mode"),
    )

    id: Mapped[UUIDPk]
    display_id: Mapped[str] = mapped_column(String(20), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    mode: Mapped[str] = mapped_column(String(20), default="deterministic")
    engine_version: Mapped[str] = mapped_column(String(40))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    input_count: Mapped[int] = mapped_column(Integer, default=0)
    input_fingerprint: Mapped[str | None] = mapped_column(String(64))
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    # X4: how the wordings were divided for a model (their keys, group by group), so that the next run
    # asks only about groups that changed; and how far a run in progress has come.
    blocks: Mapped[list[list[str]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb"), deferred=True
    )
    progress: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    started_at: Mapped[OptTimestamp]
    finished_at: Mapped[OptTimestamp]
    created_at: Mapped[Timestamp]


class Cluster(Base):
    __tablename__ = "clusters"
    __table_args__ = (UniqueConstraint("run_id", "ordinal", name="run_ordinal"),)

    id: Mapped[UUIDPk]
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("normalization_runs.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(40))
    feature_vector: Mapped[dict[str, Any]] = mapped_column(JSONB)
    cues: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    member_count: Mapped[int] = mapped_column(Integer)
    distinct_wordings: Mapped[int] = mapped_column(Integer)
    occurrences: Mapped[int] = mapped_column(Integer)
    questionnaire_family_count: Mapped[int] = mapped_column(Integer)
    newest_source_date: Mapped[date | None] = mapped_column(Date)
    oldest_source_date: Mapped[date | None] = mapped_column(Date)
    flags: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    proposed: Mapped[bool] = mapped_column(Boolean, default=False)
    attention: Mapped[bool] = mapped_column(Boolean, default=False)
    attention_reasons: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    leader_text: Mapped[str] = mapped_column(Text)


class ClusterMember(Base):
    """One claim of one historical answer. The claim text is a span of the answer, kept for review."""

    __tablename__ = "cluster_members"
    __table_args__ = (
        UniqueConstraint("cluster_id", "answer_version_id", "sentence_index", name="member"),
        Index("ix_cluster_members_answer_version_id", "answer_version_id"),
    )

    id: Mapped[UUIDPk]
    cluster_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("clusters.id", ondelete="CASCADE"))
    answer_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("answer_versions.id"))
    sentence_index: Mapped[int] = mapped_column(Integer)
    claim_text: Mapped[str] = mapped_column(Text)
    derived: Mapped[bool] = mapped_column(Boolean, default=False)


class ClusterConflict(Base):
    __tablename__ = "cluster_conflicts"
    __table_args__ = (CheckConstraint(_in("kind", CONFLICT_KINDS), name="kind"),)

    id: Mapped[UUIDPk]
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("normalization_runs.id", ondelete="CASCADE"), index=True
    )
    cluster_a_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("clusters.id", ondelete="CASCADE"))
    cluster_b_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("clusters.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(30))
    detail: Mapped[str] = mapped_column(Text)
    surfaced: Mapped[bool] = mapped_column(Boolean)
    stronger_cluster_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class Proposal(Base):
    """A candidate for reusable knowledge, or an item needing attention. Never knowledge itself (INV-5).

    `status` accepted means "accepted as a candidate": not verified, not authorized for disclosure and
    not usable for generation. M4 turns accepted candidates into knowledge drafts.
    """

    __tablename__ = "proposals"
    __table_args__ = (
        CheckConstraint(_in("status", PROPOSAL_STATUSES), name="status"),
        CheckConstraint(_in("route", PROPOSAL_ROUTES), name="route"),
        CheckConstraint(_in("kind", ("new_item", "conflict")), name="kind"),
        UniqueConstraint("run_id", "key", name="run_key"),
        Index("ix_proposals_status_route", "status", "route"),
    )

    id: Mapped[UUIDPk]
    display_id: Mapped[str] = mapped_column(String(20), unique=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("normalization_runs.id", ondelete="SET NULL"), nullable=True
    )
    cluster_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("clusters.id", ondelete="SET NULL"), nullable=True
    )
    key: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(20), default="new_item")
    route: Mapped[str] = mapped_column(String(20))
    explicit_reason: Mapped[str | None] = mapped_column(Text)
    proposed_statement: Mapped[str] = mapped_column(Text)
    edited_statement: Mapped[str | None] = mapped_column(Text)
    wording_source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    notes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    priority: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    flags: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    # Restriction flags an authorized person cleared as incorrect; a later run never re-adds these.
    cleared_flags: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    # Classifier version whose verdict on the source claims is already in `flags` (skip re-reading).
    classifier_version: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="open")
    decision_reason: Mapped[str | None] = mapped_column(Text)
    derived_from: Mapped[list[str]] = mapped_column(JSONB, default=list)  # split/merge parents
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    decided_at: Mapped[OptTimestamp]
    revision: Mapped[int] = mapped_column(Integer, default=0)
    # M4: the knowledge item drafted from this candidate. Drafting is not approval (INV-5 still holds).
    knowledge_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[Timestamp]
    # X4: the decision this statement is part of; what a model or the rules said about it (scope, time,
    # who could receive it, what to check; suggestions only); and the wordings it stands for.
    topic_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("library_topics.id", ondelete="SET NULL"), index=True
    )
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    digests: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))


class LibraryTopic(Base):
    """One decision for a person: a question, and the statements past answers give to it (X4).

    A topic holds no permission and no truth. Settling it turns chosen statements into drafts, and those
    are approved separately, as any other statement is."""

    __tablename__ = "library_topics"
    __table_args__ = (
        CheckConstraint(_in("status", TOPIC_STATUSES), name="status"),
        CheckConstraint(_in("category", TOPIC_CATEGORIES), name="category"),
        CheckConstraint(_in("origin", ("rules", "ai")), name="origin"),
        Index("ix_library_topics_queue", "status", "category", "score"),
        Index("ix_library_topics_key", "key"),
    )

    id: Mapped[UUIDPk]
    display_id: Mapped[str] = mapped_column(String(20), unique=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("normalization_runs.id", ondelete="SET NULL"), nullable=True
    )
    key: Mapped[str] = mapped_column(String(40))  # stable: hash of every wording it covers
    question: Mapped[str] = mapped_column(Text)
    area: Mapped[str] = mapped_column(String(30), default="other", server_default="other")
    relation: Mapped[str] = mapped_column(String(20), default="single", server_default="single")
    decide: Mapped[str] = mapped_column(Text, default="", server_default="")
    origin: Mapped[str] = mapped_column(String(10), default="rules", server_default="rules")
    category: Mapped[str] = mapped_column(String(20), default="ready", server_default="ready")
    score: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    priority: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    # Earlier decisions on the same subject (candidate ids), shown beside what is new.
    context: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(String(20), default="open", server_default="open")
    note: Mapped[str | None] = mapped_column(Text)
    asked_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    outcome: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    decided_at: Mapped[OptTimestamp]
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[Timestamp]


class LibraryResult(Base):
    """What a model returned for one group of wordings. Reused while those wordings and the prompt stay
    the same, so a repeated analysis sends nothing twice. Internal working data, never shown as fact."""

    __tablename__ = "library_results"
    __table_args__ = (UniqueConstraint("key", "prompt_digest", "model", name="library_result"),)

    id: Mapped[UUIDPk]
    key: Mapped[str] = mapped_column(String(64))
    prompt_id: Mapped[str] = mapped_column(String(60))
    prompt_digest: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(80))
    items: Mapped[list[str | None]] = mapped_column(JSONB)  # wording key per item number; None: a question
    output: Mapped[Any] = mapped_column(JSONB)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("normalization_runs.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[Timestamp]


class AnswerRestriction(Base):
    """Stored, authorization-relevant restriction state of one historical answer (M3.1 completion).

    Search, source views and candidates read this instead of re-running the classifier. An answer with
    no row has not been classified yet and is treated as restricted: unknown never broadens access.
    Classifier flags are sticky: a newer classifier that no longer recognizes the wording does not clear
    them. Only an authorized person clears flags (recorded in `cleared_flags`), and a manual mark
    restricts whatever the classifier says.
    """

    __tablename__ = "answer_restrictions"
    __table_args__ = (
        CheckConstraint("manual is null or manual = 'restricted'", name="manual"),
        Index("ix_answer_restrictions_restricted", "restricted"),
    )

    answer_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("answer_versions.id", ondelete="CASCADE"), primary_key=True
    )
    flags: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    cleared_flags: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    manual: Mapped[str | None] = mapped_column(String(20))
    restricted: Mapped[bool] = mapped_column(Boolean, default=True)
    classifier_version: Mapped[str | None] = mapped_column(String(40))
    content_digest: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text)
    log: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    updated_at: Mapped[Timestamp]


class ProposalSource(Base):
    """Every historical claim a proposal rests on (all of them, not a sample)."""

    __tablename__ = "proposal_sources"
    __table_args__ = (
        UniqueConstraint("proposal_id", "answer_version_id", "sentence_index", name="source"),
        Index("ix_proposal_sources_answer_version_id", "answer_version_id"),
    )

    id: Mapped[UUIDPk]
    proposal_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("proposals.id", ondelete="CASCADE"))
    answer_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("answer_versions.id"))
    sentence_index: Mapped[int] = mapped_column(Integer)
    claim_text: Mapped[str] = mapped_column(Text)
    representative: Mapped[bool] = mapped_column(Boolean, default=False)


__all__ = [
    "AnswerRestriction",
    "Cluster",
    "ClusterConflict",
    "ClusterMember",
    "ImportBatch",
    "LibraryResult",
    "LibraryTopic",
    "NormalizationRun",
    "Proposal",
    "ProposalSource",
    "QuestionnaireRelation",
]
