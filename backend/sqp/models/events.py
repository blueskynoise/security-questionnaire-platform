from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sqp.db import Base
from sqp.models._types import Timestamp, UUIDPk


class Event(Base):
    """Append-only event envelope (06 §2). Payloads carry IDs and computed values, never content."""

    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("origin in ('live', 'historical_import', 'system')", name="origin"),
        CheckConstraint("actor_type in ('user', 'sme', 'system', 'ai', 'slack')", name="actor_type"),
        CheckConstraint("category in ('operational', 'audit')", name="category"),
        Index("ix_events_type_recorded", "type", "recorded_at"),
        Index("ix_events_subject", "subject_type", "subject_id"),
        Index("ix_events_correlation", "correlation_id"),
    )

    id: Mapped[UUIDPk]
    type: Mapped[str] = mapped_column(String(100))
    schema_version: Mapped[int] = mapped_column(Integer, default=1)
    category: Mapped[str] = mapped_column(String(20), default="operational")
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[Timestamp]
    origin: Mapped[str] = mapped_column(String(20), default="live")
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    subject_type: Mapped[str] = mapped_column(String(50))
    subject_id: Mapped[str] = mapped_column(String(64))
    correlation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    causation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(300), unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class IdempotencyRecord(Base):
    """Stored responses for client-supplied Idempotency-Key headers (02 §9)."""

    __tablename__ = "idempotency_records"

    key: Mapped[str] = mapped_column(String(300), primary_key=True)
    person_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    request_fingerprint: Mapped[str] = mapped_column(String(128))
    status_code: Mapped[int] = mapped_column(Integer)
    response_body: Mapped[dict[str, Any] | list[Any]] = mapped_column(JSONB)
    created_at: Mapped[Timestamp]
