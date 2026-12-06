"""Job bodies for historical ingestion and normalization, run by the worker in a thread.

Each job opens its own session and commits once. An unexpected error rolls the work back and records a
visible failure in a second transaction (only the exception type, never file content), so a crash can
neither leave half a questionnaire behind nor leave a file silently "processing".
"""

from __future__ import annotations

import logging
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
    with make() as db:
        doc = db.get(Document, did)
        owner = doc.created_by if doc else None
        try:
            state = process_document(system_ctx(db, cfg, owner), did)
            db.commit()
            return state
        except Exception as exc:
            db.rollback()
            logger.exception("historical document processing failed", extra={"document_id": document_id})
            error_type = type(exc).__name__
    with make() as db:
        mark_failed(system_ctx(db, cfg, owner), did, error_type)
        db.commit()
    return "failed"


def run_normalization_job(
    run_id: str, factory: sessionmaker[Session] | None = None, settings: Settings | None = None
) -> str:
    from sqp.history.normalize import execute_run, mark_run_failed

    make = factory or _factory()
    cfg = settings or get_settings()
    rid = uuid.UUID(run_id)
    with make() as db:
        run = db.get(NormalizationRun, rid)
        owner = run.requested_by if run else None
        try:
            status = execute_run(system_ctx(db, cfg, owner), rid)
            db.commit()
            return status
        except Exception as exc:
            db.rollback()
            logger.exception("normalization run failed", extra={"run_id": run_id})
            error_type = type(exc).__name__
    with make() as db:
        mark_run_failed(system_ctx(db, cfg, owner), rid, error_type)
        db.commit()
    return "failed"
