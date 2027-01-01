"""Governed knowledge (M4; docs/03 §2 "Knowledge", docs/13-knowledge-lifecycle.md).

Four kinds of information stay distinct:
- historical answers and candidates (`answer_versions` with origin historical, `proposals`): never
  authoritative;
- case-specific live answers (`answer_versions` with origin live): approved for one questionnaire only;
- knowledge items and their revisions (here): reusable statements, authoritative only once a person has
  approved a specific revision for factual accuracy **and** disclosure;
- processing authorization (`processing_*`, D27): independent of everything above.

Revisions and approvals are append-only. Approvals bind to one immutable revision, so an edit can never
inherit approval from a materially different earlier revision. Freshness ("stale") is derived from
`last_verified_at` and the applicable interval; it is never stored.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sqp.db import Base
from sqp.models._types import OptTimestamp, Timestamp, UUIDPk

ITEM_STATUSES = ("draft", "approved", "suspended", "archived", "rejected")
MAINTENANCE = ("on_demand", "maintained")
APPLICABILITY = ("unknown", "general", "scoped", "customer_specific")
DISCLOSURE = ("unknown", "external", "nda", "internal", "restricted")
NDA_AUTHORIZATION = ("unknown", "any_customer_with_nda", "listed_customers", "case_by_case")
APPROVAL_KINDS = ("accuracy", "disclosure")
SOURCE_TYPES = ("historical_answer", "live_answer", "proposal", "knowledge_item", "note")
FLAG_TRIGGERS = ("source_conflict", "owner_correction", "scope_changed", "renewed_demand", "manual")
FLAG_RESOLUTIONS = ("verified", "revised", "suspended", "dismissed")
RELATION_KINDS = ("contradiction", "overlap", "scope_difference", "historical_change", "duplicate")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


class KnowledgeItem(Base):
    """A reusable statement's identity and its non-material, item-level metadata.

    Owner, maintenance, review interval and topic do not create revisions: changing them never touches
    approvals. `version` is the optimistic-concurrency token for item-level changes."""

    __tablename__ = "knowledge_items"
    __table_args__ = (
        CheckConstraint(_in("status", ITEM_STATUSES), name="status"),
        CheckConstraint(_in("maintenance", MAINTENANCE), name="maintenance"),
        CheckConstraint("review_interval_days is null or review_interval_days > 0", name="interval"),
        Index("ix_knowledge_items_status", "status"),
    )

    id: Mapped[UUIDPk]
    display_id: Mapped[str] = mapped_column(String(20), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    maintenance: Mapped[str] = mapped_column(String(20), default="on_demand")
    latest_revision_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # The revision in force for external use. Editing an approved item leaves this in place until the new
    # revision is approved, so an edit never leaves a gap.
    approved_revision_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"), nullable=True)
    topic: Mapped[str | None] = mapped_column(String(120))
    # Only a verification event sets this (approval of accuracy, reconfirmation, verified flag). Retrieval
    # and reuse never do.
    last_verified_at: Mapped[OptTimestamp]
    review_interval_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    consolidated_into_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("knowledge_items.id"), nullable=True
    )
    status_reason: Mapped[str | None] = mapped_column(Text)
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp]


class KnowledgeRevision(Base):
    """One immutable version of everything material to accuracy, applicability and disclosure."""

    __tablename__ = "knowledge_revisions"
    __table_args__ = (
        CheckConstraint(_in("applicability", APPLICABILITY), name="applicability"),
        CheckConstraint(_in("disclosure", DISCLOSURE), name="disclosure"),
        CheckConstraint(_in("nda_authorization", NDA_AUTHORIZATION), name="nda_authorization"),
        UniqueConstraint("item_id", "rev", name="item_rev"),
    )

    id: Mapped[UUIDPk]
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_items.id"))
    rev: Mapped[int] = mapped_column(Integer)
    parent_rev_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    statement: Mapped[str] = mapped_column(Text)
    assertion_kind: Mapped[str | None] = mapped_column(String(40))
    applicability: Mapped[str] = mapped_column(String(20), default="unknown")
    scope_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), default=list)
    # Normalized customer keys for `customer_specific` applicability.
    customer_refs: Mapped[list[str]] = mapped_column(ARRAY(String(200)), default=list)
    disclosure: Mapped[str] = mapped_column(String(20), default="unknown")
    nda_authorization: Mapped[str] = mapped_column(String(30), default="unknown")
    nda_customer_refs: Mapped[list[str]] = mapped_column(ARRAY(String(200)), default=list)
    # Free text. When present, each use needs a per-questionnaire disclosure grant.
    disclosure_restrictions: Mapped[str | None] = mapped_column(Text)
    limitations: Mapped[str | None] = mapped_column(Text)
    change_reason: Mapped[str | None] = mapped_column(Text)
    author_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]


class KnowledgeEmbedding(Base):
    """A derived vector for one revision's statement (semantic retrieval, D5). Rebuilt on demand.

    As sensitive as the statement it was computed from: it never leaves the database, and it is deleted
    with its revision. `text_hash` covers the exact text embedded, so a stale vector is never used.
    """

    __tablename__ = "knowledge_embeddings"

    revision_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_revisions.id", ondelete="CASCADE"), primary_key=True
    )
    model: Mapped[str] = mapped_column(String(80))
    text_hash: Mapped[str] = mapped_column(String(64))
    vector: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[Timestamp]


class KnowledgeApproval(Base):
    """A factual-accuracy or disclosure decision on one revision. Append-only.

    `carried_from_id` is set only when an accuracy approval is carried to a revision that changed nothing
    accuracy-relevant (disclosure fields only); the carried row names the original decision."""

    __tablename__ = "knowledge_approvals"
    __table_args__ = (
        CheckConstraint(_in("kind", APPROVAL_KINDS), name="kind"),
        CheckConstraint(_in("decision", ("approved", "rejected")), name="decision"),
        Index("ix_knowledge_approvals_revision", "revision_id"),
    )

    id: Mapped[UUIDPk]
    revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_revisions.id"))
    kind: Mapped[str] = mapped_column(String(20))
    decision: Mapped[str] = mapped_column(String(20))
    approver_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    comment: Mapped[str | None] = mapped_column(Text)
    carried_from_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[Timestamp]


class KnowledgeSource(Base):
    """Provenance of an item. Rows are never removed; consolidation copies them to the target."""

    __tablename__ = "knowledge_sources"
    __table_args__ = (
        CheckConstraint(_in("source_type", SOURCE_TYPES), name="source_type"),
        Index("ix_knowledge_sources_item", "item_id"),
        Index("ix_knowledge_sources_source", "source_type", "source_id"),
    )

    id: Mapped[UUIDPk]
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_items.id"))
    revision_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)  # revision it was added in
    source_type: Mapped[str] = mapped_column(String(30))
    source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    note: Mapped[str | None] = mapped_column(Text)
    via_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)  # copied by consolidation
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]


class DisclosureGrant(Base):
    """A per-questionnaire authorization for a `case_by_case` NDA record or a record with restrictions.
    It never carries over to another questionnaire or customer."""

    __tablename__ = "disclosure_grants"
    __table_args__ = (Index("ix_disclosure_grants_rev_qn", "revision_id", "questionnaire_id"),)

    id: Mapped[UUIDPk]
    revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_revisions.id"))
    questionnaire_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("questionnaires.id"))
    granted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    reason: Mapped[str | None] = mapped_column(Text)
    revoked_at: Mapped[OptTimestamp]
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"), nullable=True)
    created_at: Mapped[Timestamp]


class ReverificationFlag(Base):
    """An open question about an item's currency. Open flags make the item ineligible for external use.
    Staleness by age is *not* a flag: it is derived (docs/03 §4)."""

    __tablename__ = "reverification_flags"
    __table_args__ = (
        CheckConstraint(_in("trigger", FLAG_TRIGGERS), name="trigger"),
        CheckConstraint(f"resolution is null or {_in('resolution', FLAG_RESOLUTIONS)}", name="resolution"),
        Index("ix_reverification_flags_item_open", "item_id", "resolved_at"),
    )

    id: Mapped[UUIDPk]
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_items.id"))
    trigger: Mapped[str] = mapped_column(String(30))
    note: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    opened_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    opened_at: Mapped[Timestamp]
    resolved_at: Mapped[OptTimestamp]
    resolution: Mapped[str | None] = mapped_column(String(20))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"), nullable=True)


class KnowledgeRelation(Base):
    """A person's decision about two items: a confirmed contradiction, an overlap, a scope difference, a
    historical change or a duplicate. Heuristic "potential conflicts" are computed, never stored here.

    A confirmed contradiction stops both items being approved at once for overlapping scopes."""

    __tablename__ = "knowledge_relations"
    __table_args__ = (
        CheckConstraint(_in("kind", RELATION_KINDS), name="kind"),
        CheckConstraint("item_a_id < item_b_id", name="ordered"),
        Index("ix_knowledge_relations_a", "item_a_id"),
        Index("ix_knowledge_relations_b", "item_b_id"),
    )

    id: Mapped[UUIDPk]
    item_a_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_items.id"))
    item_b_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_items.id"))
    kind: Mapped[str] = mapped_column(String(30))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("people.id"))
    created_at: Mapped[Timestamp]


class AnswerCitation(Base):
    """A live answer version cites a knowledge revision. Answer text never contains citation markers."""

    __tablename__ = "answer_citations"
    __table_args__ = (
        UniqueConstraint("answer_version_id", "knowledge_revision_id", name="answer_revision"),
        Index("ix_answer_citations_item", "knowledge_item_id"),
    )

    id: Mapped[UUIDPk]
    answer_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("answer_versions.id"))
    knowledge_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_items.id"))
    knowledge_revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_revisions.id"))
    created_at: Mapped[Timestamp]


__all__ = [
    "AnswerCitation",
    "DisclosureGrant",
    "KnowledgeApproval",
    "KnowledgeItem",
    "KnowledgeRelation",
    "KnowledgeRevision",
    "KnowledgeSource",
    "ReverificationFlag",
]
