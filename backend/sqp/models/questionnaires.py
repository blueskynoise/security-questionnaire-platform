"""M2: documents, templates and mappings, questionnaires, questions, answers, approvals, exports (03 §2).

Nothing here knows about file formats. `format_profile`, `source_ref` and `targets` are opaque JSON
written by an adapter and handed back to it unchanged.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sqp.db import Base
from sqp.models._types import OptTimestamp, Timestamp, UUIDPk

QUESTION_STATUSES = ("open", "drafted", "in_review", "approved", "not_applicable", "restricted")
RESOLVED_STATUSES = frozenset({"approved", "not_applicable", "restricted"})
ANSWER_ORIGINS = (
    "historical",
    "prefilled",
    "manual",
    "ai_draft",
    "ai_draft_edited",
    "knowledge_insert",
    "sme_derived",
)
PERSISTENCE_DECISIONS = ("archive_only", "reuse_on_demand", "promote", "update_existing")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


class Document(Base):
    """An uploaded file. Its bytes live in the content-addressed blob store and are never modified."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(_in("origin", ("live", "historical")), name="origin"),
        CheckConstraint(
            _in(
                "parse_status",
                ("detected", "awaiting_mapping", "parsed", "failed", "unsupported_format"),
            ),
            name="parse_status",
        ),
        CheckConstraint(
            "ingest_state is null or "
            + _in(
                "ingest_state",
                (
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
                ),
            ),
            name="ingest_state",
        ),
        Index("ix_documents_sha256", "sha256"),
    )

    id: Mapped[UUIDPk]
    origin: Mapped[str] = mapped_column(String(20), default="live")
    sha256: Mapped[str] = mapped_column(String(64))
    filename: Mapped[str | None] = mapped_column(String(300))
    media_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    blob_key: Mapped[str | None] = mapped_column(String(100))
    adapter: Mapped[str | None] = mapped_column(String(20))
    detected_type: Mapped[str | None] = mapped_column(String(40))
    parse_status: Mapped[str] = mapped_column(String(30))
    parse_error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    format_profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    template_mapping_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("template_mappings.id"), nullable=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]
    deleted_at: Mapped[OptTimestamp]
    # M3 historical ingestion. Re-uploads are linked to the first copy, never rejected.
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("import_batches.id"), nullable=True, index=True
    )
    parent_document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("documents.id"), nullable=True
    )
    entry_name: Mapped[str | None] = mapped_column(Text)  # path inside the archive, as written there
    duplicate_of: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ingest_state: Mapped[str | None] = mapped_column(String(30))
    # Who left the file out of its import, when, why and from which state: {reason, note, by, at, from}.
    exclusion: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Each value is {"value": ..., "source": "operator" | "file_name" | "archive_path"}; absent = unknown.
    detected_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class FormatTemplate(Base):
    __tablename__ = "format_templates"
    __table_args__ = (
        CheckConstraint(_in("compatibility", ("structural", "platform_verified")), name="compatibility"),
    )

    id: Mapped[UUIDPk]
    adapter: Mapped[str] = mapped_column(String(20))
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(300))
    header_row: Mapped[int] = mapped_column(Integer)
    header: Mapped[list[str]] = mapped_column(JSONB)
    platform_label: Mapped[str | None] = mapped_column(String(200))
    compatibility: Mapped[str] = mapped_column(String(30), default="structural")
    verification_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[Timestamp]


class TemplateMapping(Base):
    """A versioned mapping. `mapping` holds header_row, roles, write_authorized and constraints."""

    __tablename__ = "template_mappings"
    __table_args__ = (
        CheckConstraint(_in("status", ("draft", "approved", "superseded")), name="status"),
        UniqueConstraint("template_id", "version", name="template_version"),
    )

    id: Mapped[UUIDPk]
    template_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("format_templates.id"))
    version: Mapped[int] = mapped_column(Integer)
    mapping: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20))
    # Roles the operator changed from the proposal, for F4 (corrected share). Counts only.
    proposal_stats: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    approved_at: Mapped[OptTimestamp]
    created_at: Mapped[Timestamp]


class Questionnaire(Base):
    __tablename__ = "questionnaires"
    __table_args__ = (
        CheckConstraint(_in("origin", ("live", "historical")), name="origin"),
        CheckConstraint(_in("status", ("open", "completed", "archived")), name="status"),
        CheckConstraint(_in("nda_in_place", ("yes", "no", "unknown")), name="nda_in_place"),
    )

    id: Mapped[UUIDPk]
    display_id: Mapped[str] = mapped_column(String(20), unique=True)
    origin: Mapped[str] = mapped_column(String(20), default="live")
    title: Mapped[str] = mapped_column(String(300))
    customer_name: Mapped[str | None] = mapped_column(String(300))
    customer_ref: Mapped[str | None] = mapped_column(String(200))
    received_at: Mapped[OptTimestamp]
    due_at: Mapped[OptTimestamp]
    completed_at: Mapped[OptTimestamp]
    status: Mapped[str] = mapped_column(String(20), default="open")
    nda_in_place: Mapped[str] = mapped_column(String(10), default="unknown")
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("documents.id"))
    template_mapping_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("template_mappings.id"))
    scope_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), default=list)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp]
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("import_batches.id"), nullable=True, index=True
    )
    # The earliest questionnaire of its copy/revision family (historical only); itself when alone.
    family_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # Where each metadata value came from: {"customer_name": "operator", "received_at": "file_name"}.
    metadata_basis: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class SourceRecord(Base):
    """Every record of a source, kept with its classification and an opaque locator (11 §3.4)."""

    __tablename__ = "source_records"
    __table_args__ = (
        UniqueConstraint("document_id", "ordinal", name="document_ordinal"),
        CheckConstraint(
            _in("kind", ("preamble", "header", "question", "section", "blank", "instruction", "unknown")),
            name="kind",
        ),
        CheckConstraint(_in("status", ("extracted", "failed", "needs_mapping", "n/a")), name="status"),
    )

    id: Mapped[UUIDPk]
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("documents.id", ondelete="CASCADE"))
    ordinal: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(60))
    source_ref: Mapped[dict[str, Any]] = mapped_column(JSONB)
    record_fingerprint: Mapped[str] = mapped_column(String(64))
    question_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[Timestamp]


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (
        CheckConstraint(_in("status", QUESTION_STATUSES), name="status"),
        UniqueConstraint("questionnaire_id", "ordinal", name="questionnaire_ordinal"),
    )

    id: Mapped[UUIDPk]
    display_id: Mapped[str] = mapped_column(String(20), unique=True)
    questionnaire_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("questionnaires.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    guidance: Mapped[str | None] = mapped_column(Text)
    vendor_question_id: Mapped[str | None] = mapped_column(String(200))
    constraints: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Opaque write targets per slot from the adapter; empty for questions without a source document.
    targets: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    source_record_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("source_records.id"))
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    status: Mapped[str] = mapped_column(String(20), default="open")
    is_follow_up: Mapped[bool] = mapped_column(Boolean, default=False)
    current_answer_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    approved_answer_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # Bumped by every state change: the optimistic-concurrency token for status actions.
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp]


class AnswerVersion(Base):
    """Append-only. Text never contains citation markers (11 §5.6)."""

    __tablename__ = "answer_versions"
    __table_args__ = (
        CheckConstraint(_in("origin", ANSWER_ORIGINS), name="origin"),
        CheckConstraint(
            "persistence_decision is null or " + _in("persistence_decision", PERSISTENCE_DECISIONS),
            name="persistence_decision",
        ),
        UniqueConstraint("question_id", "version", name="question_version"),
    )

    id: Mapped[UUIDPk]
    question_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("questions.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    parent_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("answer_versions.id"))
    choice: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text, default="")
    origin: Mapped[str] = mapped_column(String(20))
    author_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    persistence_decision: Mapped[str | None] = mapped_column(String(20))
    display_id: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[Timestamp]


class AnswerApproval(Base):
    __tablename__ = "answer_approvals"
    __table_args__ = (
        CheckConstraint(_in("decision", ("approved", "rejected", "reopened")), name="decision"),
    )

    id: Mapped[UUIDPk]
    answer_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("answer_versions.id"), index=True)
    approver_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("people.id"))
    decision: Mapped[str] = mapped_column(String(20))
    reason_code: Mapped[str | None] = mapped_column(String(40))
    comment: Mapped[str | None] = mapped_column(Text)
    bulk: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[Timestamp]


class ValueAcknowledgment(Base):
    """An authorized decision about one approved value before export (11 §5.5, R1; V8 overrides).

    Bound to the answer version: editing the answer voids it.
    """

    __tablename__ = "value_acknowledgments"
    __table_args__ = (
        CheckConstraint(_in("kind", ("formula", "internal_reference", "not_exported")), name="kind"),
        UniqueConstraint("answer_version_id", "slot", "kind", name="version_slot_kind"),
    )

    id: Mapped[UUIDPk]
    question_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("questions.id", ondelete="CASCADE"))
    answer_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("answer_versions.id"))
    slot: Mapped[str] = mapped_column(String(10))
    kind: Mapped[str] = mapped_column(String(30))
    reason: Mapped[str] = mapped_column(Text)
    person_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]


class Export(Base):
    __tablename__ = "exports"
    __table_args__ = (CheckConstraint(_in("kind", ("working", "completed")), name="kind"),)

    id: Mapped[UUIDPk]
    questionnaire_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("questionnaires.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    template_mapping_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("template_mappings.id"))
    source_document_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("documents.id"))
    blob_key: Mapped[str] = mapped_column(String(100))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    filename: Mapped[str] = mapped_column(String(300))
    writes_count: Mapped[int] = mapped_column(Integer)
    structural_extensions: Mapped[int] = mapped_column(Integer, default=0)
    byte_identical_to_original: Mapped[bool] = mapped_column(Boolean)
    validation_report: Mapped[dict[str, Any]] = mapped_column(JSONB)  # internal only
    acknowledgments: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]


class ReimportOutcome(Base):
    __tablename__ = "reimport_outcomes"
    __table_args__ = (CheckConstraint(_in("outcome", ("accepted", "rejected", "partial")), name="outcome"),)

    id: Mapped[UUIDPk]
    export_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("exports.id"), index=True)
    outcome: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    recorded_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]


__all__ = [
    "AnswerApproval",
    "AnswerVersion",
    "Document",
    "Export",
    "FormatTemplate",
    "Question",
    "Questionnaire",
    "ReimportOutcome",
    "SourceRecord",
    "TemplateMapping",
    "ValueAcknowledgment",
]
