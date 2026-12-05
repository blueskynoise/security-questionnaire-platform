"""Event writer. Events commit in the same transaction as the state change (06 §1.2).

Replays with the same idempotency key are dropped by the unique constraint (INV-7 pattern).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from sqp.ids import uuid7
from sqp.models import Event

Origin = Literal["live", "historical_import", "system"]
ActorType = Literal["user", "sme", "system", "ai", "slack"]
Category = Literal["operational", "audit"]

# Payload keys that must never appear: content belongs in records, not events (A10, 06 §7).
FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {"text", "body", "statement", "question_text", "answer_text", "email", "customer_name", "password"}
)


class EventPayloadError(ValueError):
    pass


def record_event(
    session: Session,
    *,
    type: str,
    subject_type: str,
    subject_id: str | uuid.UUID | int,
    idempotency_key: str,
    actor_type: ActorType,
    actor_id: uuid.UUID | None = None,
    origin: Origin = "live",
    category: Category = "operational",
    payload: dict[str, Any] | None = None,
    correlation_id: uuid.UUID | None = None,
    causation_id: uuid.UUID | None = None,
    occurred_at: datetime | None = None,
    schema_version: int = 1,
) -> uuid.UUID | None:
    """Insert an event; return its id, or None if this idempotency key was already recorded."""
    payload = payload or {}
    bad = FORBIDDEN_PAYLOAD_KEYS.intersection(payload)
    if bad:
        raise EventPayloadError(f"event payload must not contain content keys: {sorted(bad)}")
    now = datetime.now(UTC)
    event_id = uuid7()
    stmt = (
        insert(Event)
        .values(
            id=event_id,
            type=type,
            schema_version=schema_version,
            category=category,
            occurred_at=occurred_at or now,
            recorded_at=now,
            origin=origin,
            actor_type=actor_type,
            actor_id=actor_id,
            subject_type=subject_type,
            subject_id=str(subject_id),
            correlation_id=correlation_id,
            causation_id=causation_id,
            idempotency_key=idempotency_key,
            payload=payload,
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
        .returning(Event.id)
    )
    return session.execute(stmt).scalar_one_or_none()


def events_of_type(session: Session, type: str) -> list[Event]:
    return list(session.scalars(select(Event).where(Event.type == type).order_by(Event.id)))


def load_events(session: Session) -> list[dict[str, object]]:
    """Every event as a plain mapping, for the pure metric functions in `sqp.analytics`."""
    cols = (
        "id",
        "type",
        "origin",
        "recorded_at",
        "subject_id",
        "idempotency_key",
        "actor_id",
        "correlation_id",
        "payload",
    )
    rows = session.execute(select(*(getattr(Event, c) for c in cols)).order_by(Event.id))
    return [dict(zip(cols, r, strict=True)) for r in rows]
