"""Shared pieces of the questionnaire services. Nothing here imports `sqp.formats` (11 §2)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from sqp.config import Settings
from sqp.core.authz import Principal
from sqp.core.blobs import BlobStore, blob_store
from sqp.core.events import ActorType, Origin, record_event
from sqp.core.format_port import Limits
from sqp.ids import uuid7


class ServiceError(Exception):
    """A refusal the API reports as-is (status, stable code, message, optional details)."""

    def __init__(self, status: int, code: str, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def conflict(code: str, message: str, details: Any = None) -> ServiceError:
    return ServiceError(409, code, message, details)


def not_found(what: str) -> ServiceError:
    return ServiceError(404, "not_found", f"{what} not found.")


@dataclass(frozen=True)
class Ctx:
    db: Session
    principal: Principal
    blobs: BlobStore
    limits: Limits
    origin: Origin = "live"  # events of historical ingestion carry historical_import (06 §1)
    actor_type: ActorType = "user"  # background jobs act as "system" on behalf of the requester

    @classmethod
    def build(cls, db: Session, principal: Principal, settings: Settings) -> Ctx:
        return cls(
            db,
            principal,
            blob_store(settings.blob_backend, settings.blob_path, db),
            Limits(settings.import_max_bytes, settings.import_max_records, settings.import_max_field_chars),
        )

    def event(
        self,
        type: str,
        subject_type: str,
        subject_id: str | uuid.UUID,
        *,
        key: str | None = None,
        correlation_id: uuid.UUID | None = None,
        payload: dict[str, Any] | None = None,
        category: str = "operational",
    ) -> uuid.UUID | None:
        return record_event(
            self.db,
            type=type,
            subject_type=subject_type,
            subject_id=subject_id,
            idempotency_key=key or f"{type}:{subject_id}:{uuid7()}",
            actor_type=self.actor_type,
            actor_id=self.principal.person_id,
            origin=self.origin,
            category=category,  # type: ignore[arg-type]
            correlation_id=correlation_id,
            payload=payload or {},
        )


def next_display_ids(db: Session, sequence: str, prefix: str, count: int) -> list[str]:
    if sequence not in (
        "questionnaire_display_seq",
        "question_display_seq",
        "batch_display_seq",
        "run_display_seq",
        "proposal_display_seq",
        "hist_display_seq",
        "knowledge_display_seq",
        "topic_display_seq",
    ):
        raise ValueError("unknown sequence")
    if count == 0:
        return []
    rows = db.execute(
        text(f"select nextval('{sequence}') from generate_series(1, :n)"),  # noqa: S608 (fixed names)
        {"n": count},
    ).scalars()
    return [f"{prefix}-{n:04d}" for n in rows]


class Stopwatch:
    def __init__(self) -> None:
        self.start = time.perf_counter()

    def ms(self) -> int:
        return int((time.perf_counter() - self.start) * 1000)
