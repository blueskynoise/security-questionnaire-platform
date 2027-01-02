"""Job bodies for historical ingestion and normalization, run by the worker in a thread.

Each job opens its own session and commits once. An unexpected error rolls the work back and records a
visible failure in a second transaction (only the exception type, never file content), so a crash can
neither leave half a questionnaire behind nor leave a file silently "processing".
"""

from __future__ import annotations

import logging
import random
import time
import uuid
from functools import lru_cache

from sqlalchemy.orm import Session, sessionmaker

from sqp.config import Settings, get_settings
from sqp.core.authz import Principal
from sqp.db import make_engine, make_sessionmaker
from sqp.models import Document, NormalizationRun
from sqp.questionnaires.common import Ctx

logger = logging.getLogger(__name__)
_SYSTEM = uuid.UUID(int=0)
TRANSIENT_ATTEMPTS = 4


def _transient(exc: BaseException) -> bool:
    from psycopg import errors as pg

    kinds = (pg.DeadlockDetected, pg.SerializationFailure, pg.LockNotAvailable)
    return isinstance(exc, kinds) or isinstance(getattr(exc, "orig", None), kinds)


def again(exc: BaseException, attempt: int, what: str, ref: str) -> bool:
    """Whether to do a job over. A deadlock or a serialization failure between workers, or with someone who
    was deciding at that moment, rolled the work back completely, so it is simply done again."""
    if not (_transient(exc) and attempt < TRANSIENT_ATTEMPTS):
        return False
    logger.warning("%s retried after %s", what, type(exc).__name__, extra={"ref": ref, "attempt": attempt})
    time.sleep(0.2 * attempt + random.random() * 0.3)  # noqa: S311 - jitter, not security
    return True


def _sqlstate(exc: BaseException) -> str:
    return str(getattr(getattr(exc, "orig", exc), "sqlstate", "") or "")


@lru_cache(maxsize=1)
def _factory() -> sessionmaker[Session]:
    return make_sessionmaker(make_engine(get_settings().database_url))


def system_ctx(db: Session, settings: Settings, on_behalf_of: uuid.UUID | None) -> Ctx:
    principal = Principal(person_id=on_behalf_of or _SYSTEM, display_name="system", roles=frozenset())
    ctx = Ctx.build(db, principal, settings)
    return Ctx(ctx.db, ctx.principal, ctx.blobs, ctx.limits, "historical_import", "system")


def run_document_job(
    document_id: str, factory: sessionmaker[Session] | None = None, settings: Settings | None = None
) -> str:
    from sqp.history.ingest import mark_failed, process_document

    make = factory or _factory()
    cfg = settings or get_settings()
    did = uuid.UUID(document_id)
    error_type = "unknown"
    for attempt in range(1, TRANSIENT_ATTEMPTS + 1):
        with make() as db:
            doc = db.get(Document, did)
            owner = doc.created_by if doc else None
            try:
                state = process_document(system_ctx(db, cfg, owner), did)
                db.commit()
                _settle(make, cfg, did, owner)
                return state
            except Exception as exc:
                db.rollback()
                error_type = type(exc).__name__
                if again(exc, attempt, "historical document", document_id):
                    continue
                # Type and SQLSTATE only: exception text can quote row values (answer text).
                logger.error(
                    "historical document processing failed: %s %s",
                    error_type,
                    _sqlstate(exc),
                    extra={"document_id": document_id},
                )
                break
    with make() as db:
        mark_failed(system_ctx(db, cfg, owner), did, error_type)
        db.commit()
    return "failed"


def _settle(make: sessionmaker[Session], cfg: Settings, did: uuid.UUID, owner: uuid.UUID | None) -> None:
    from sqp.history.ingest import settle_batch_of

    for attempt in range(1, TRANSIENT_ATTEMPTS + 1):
        with make() as db:
            try:
                settle_batch_of(system_ctx(db, cfg, owner), did)
                db.commit()
                return
            except Exception as exc:
                db.rollback()
                if not (_transient(exc) and attempt < TRANSIENT_ATTEMPTS):
                    # The batch status is derived; the next settle (or the report) recomputes it.
                    logger.error(
                        "batch settle failed: %s %s",
                        type(exc).__name__,
                        _sqlstate(exc),
                        extra={"document_id": str(did)},
                    )
                    return
                time.sleep(0.2 * attempt)


def run_normalization_job(
    run_id: str, factory: sessionmaker[Session] | None = None, settings: Settings | None = None
) -> str:
    from sqp.history.normalize import execute_run, mark_run_failed

    make = factory or _factory()
    cfg = settings or get_settings()
    rid = uuid.UUID(run_id)
    for attempt in range(1, TRANSIENT_ATTEMPTS + 1):
        with make() as db:
            run = db.get(NormalizationRun, rid)
            owner = run.requested_by if run else None
            try:
                status = execute_run(system_ctx(db, cfg, owner), rid)
                db.commit()
                return status
            except Exception as exc:
                db.rollback()
                error_type = type(exc).__name__
                if again(exc, attempt, "normalization run", run_id):
                    continue
                logger.error(
                    "normalization run failed: %s %s", error_type, _sqlstate(exc), extra={"run_id": run_id}
                )
                break
    with make() as db:
        mark_run_failed(system_ctx(db, cfg, owner), rid, error_type)
        db.commit()
    return "failed"
