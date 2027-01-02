"""External AI processing authorization (D27, docs/12-data-processing-policy.md).

Every table here is append-only: the application only inserts. The current state of a subject is its
latest row. None of these tables stores record text.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sqp.db import Base
from sqp.models._types import OptTimestamp, Timestamp, UUIDPk

MODES = ("disabled", "explicit_records", "authorized_sources")
POLICY_STATUSES = ("active", "pending", "rejected", "stale")
STANDING_KINDS = ("knowledge", "questionnaire", "import_batch")
SOURCE_KINDS = ("import_batch", "questionnaire")
RECORD_KINDS = ("question", "answer_version", "questionnaire", "knowledge_revision")
HOLD_KINDS = (
    "import_batch",
    "questionnaire",
    "question",
    "answer_version",
    "proposal",
    "cluster",
    "knowledge_item",
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


class AIDestination(Base):
    """Where requests would go. Configuration only: a destination, or its credential, authorizes nothing."""

    __tablename__ = "ai_destinations"
    __table_args__ = (CheckConstraint(_in("status", ("enabled", "disabled")), name="status"),)

    id: Mapped[UUIDPk]
    name: Mapped[str] = mapped_column(String(200), unique=True)
    provider: Mapped[str] = mapped_column(String(60))
    model: Mapped[str] = mapped_column(String(200))
    region: Mapped[str | None] = mapped_column(String(100))
    retention_terms: Mapped[str | None] = mapped_column(Text)
    # A reference to where the credential lives (environment variable name, secret id). Never the secret.
    credential_ref: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="enabled")
    # Digest of the processing-relevant configuration. The policy pins it: any change lapses authorization.
    config_digest: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp]


class ProcessingPolicy(Base):
    """One version of the workspace processing policy. No active row means processing is disabled."""

    __tablename__ = "processing_policies"
    __table_args__ = (
        CheckConstraint(_in("mode", MODES), name="mode"),
        CheckConstraint(_in("status", POLICY_STATUSES), name="status"),
        CheckConstraint(_in("sensitivity", ("withhold_flagged", "not_applied")), name="sensitivity"),
        CheckConstraint(_in("identifiers", ("pseudonymize", "original")), name="identifiers"),
        CheckConstraint(
            _in("change", ("initial", "expansion", "restriction", "mixed", "unchanged")), name="change"
        ),
        Index("ix_processing_policies_status_version", "status", "version"),
    )

    version: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    previous_version: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    mode: Mapped[str] = mapped_column(String(30))
    sensitivity: Mapped[str] = mapped_column(String(30), default="withhold_flagged")
    identifiers: Mapped[str] = mapped_column(String(30), default="pseudonymize")
    dual_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    # {destination_id: {"workloads": [...], "config_digest": "..."}}
    destinations: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # {"knowledge" | "questionnaire" | "import_batch": [workloads]}: a standing authorization for every
    # record of that kind, present and future. Individual revocations and holds always win over it.
    standing: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # Approved statements the standing authorization leaves out, by who may see them ("nda", "internal").
    # Restricted and undecided ones are always left out. One statement can be stopped or allowed on its own.
    knowledge_excluded: Mapped[list[str]] = mapped_column(
        JSONB, default=lambda: ["internal"], server_default='["internal"]'
    )
    change: Mapped[str] = mapped_column(String(20))
    # {"expansions": [...], "restrictions": [...]}: human-readable codes, no content.
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]
    effective_at: Mapped[OptTimestamp]


class ProcessingSourceAuthorization(Base):
    """Batch- or questionnaire-level processing authorization. The latest row per subject is in force."""

    __tablename__ = "processing_source_authorizations"
    __table_args__ = (
        CheckConstraint(_in("subject_kind", SOURCE_KINDS), name="subject_kind"),
        CheckConstraint(_in("status", ("authorized", "revoked")), name="status"),
        Index("ix_processing_source_auth_subject", "subject_kind", "subject_id", "created_at"),
    )

    id: Mapped[UUIDPk]
    # Database-assigned order: "latest row wins" never depends on application clocks.
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    subject_kind: Mapped[str] = mapped_column(String(30))
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(20))
    # None: every workload the policy authorizes.
    workloads: Mapped[list[str] | None] = mapped_column(ARRAY(String(40)), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]


class ProcessingRecordAuthorization(Base):
    """Individual record authorization (explicit_records mode), bound to the record's content digest."""

    __tablename__ = "processing_record_authorizations"
    __table_args__ = (
        CheckConstraint(_in("subject_kind", RECORD_KINDS), name="subject_kind"),
        CheckConstraint(_in("status", ("authorized", "revoked")), name="status"),
        Index("ix_processing_record_auth_subject", "subject_kind", "subject_id", "created_at"),
    )

    id: Mapped[UUIDPk]
    # Database-assigned order: "latest row wins" never depends on application clocks.
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    subject_kind: Mapped[str] = mapped_column(String(30))
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    content_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]


class ProcessingHold(Base):
    """An explicit processing restriction on a record or any ancestor. Always overrides authorization."""

    __tablename__ = "processing_holds"
    __table_args__ = (
        CheckConstraint(_in("subject_kind", HOLD_KINDS), name="subject_kind"),
        Index("ix_processing_holds_subject", "subject_kind", "subject_id", "created_at"),
    )

    id: Mapped[UUIDPk]
    # Database-assigned order: "latest row wins" never depends on application clocks.
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    subject_kind: Mapped[str] = mapped_column(String(30))
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    active: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]


class ProcessingDecision(Base):
    """One eligibility decision. Identifiers, digests, versions and reason codes only: never text."""

    __tablename__ = "processing_decisions"
    __table_args__ = (
        CheckConstraint(_in("outcome", ("allowed", "denied")), name="outcome"),
        Index("ix_processing_decisions_decided_at", "decided_at"),
    )

    id: Mapped[UUIDPk]
    workload: Mapped[str] = mapped_column(String(40))
    destination_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    policy_version: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(20))
    reasons: Mapped[list[str]] = mapped_column(ARRAY(String(60)), default=list)
    # [{"kind": ..., "id": ..., "digest": ..., "reasons": [...]}]
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    caller_ref: Mapped[str | None] = mapped_column(String(200))
    # The registered prompt the request used, and the digest of its text and schema (docs/12 §5.5).
    prompt_id: Mapped[str | None] = mapped_column(String(100))
    prompt_digest: Mapped[str | None] = mapped_column(String(64))
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


__all__ = [
    "AIDestination",
    "ProcessingDecision",
    "ProcessingHold",
    "ProcessingPolicy",
    "ProcessingRecordAuthorization",
    "ProcessingSourceAuthorization",
]
