"""Historical questionnaire ingestion (M3 §3): batches of files and archives into read-only history.

A separate workflow from live import. Historical questionnaires have origin `historical` and status
`archived`, their answers are `answer_versions` with origin `historical` and a HIST-n display ID, and
every event carries origin `historical_import`, so nothing here can reach live work or live metrics.

The per-file job is idempotent: it acts only on a document still `queued` (or `processing`, after a
crashed attempt, whose transaction rolled back), and a questionnaire is created at most once per
document. Every file and every record ends in a reported state; nothing is dropped silently.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from sqp.core.format_port import FormatAdapter, MappingInvalid, ParsedSource, SourceInput, get_adapter
from sqp.history.archive import expand
from sqp.ids import uuid7
from sqp.models import (
    AnswerVersion,
    Document,
    ImportBatch,
    NormalizationRun,
    Question,
    Questionnaire,
    QuestionnaireRelation,
    SourceRecord,
    TemplateMapping,
)
from sqp.models._types import utcnow
from sqp.normalization import families as fam
from sqp.normalization.text import digest
from sqp.questionnaires import imports
from sqp.questionnaires.common import Ctx, ServiceError, Stopwatch, conflict, next_display_ids, not_found

UNRESOLVED = frozenset({"queued", "processing", "awaiting_mapping"})
ACTIVE = ("queued", "processing")
# A person can change the outcome: say which columns to read, try again, or leave the file out.
NEEDS_PERSON = ("awaiting_mapping", "failed")
# Files that gave no answers and can be left out of the import. Each keeps its original and its reason.
EXCLUDABLE = (*NEEDS_PERSON, "unsupported", "rejected")
EXCLUSION_REASONS = ("not_a_questionnaire", "not_needed", "covered_elsewhere", "unreadable", "other")
_DATE_IN_NAME = re.compile(r"(?<!\d)(20\d{2})[-_. ]?(0[1-9]|1[0-2])(?:[-_. ]?(0[1-9]|[12]\d|3[01]))?(?!\d)")


def history_ctx(ctx: Ctx) -> Ctx:
    return replace(ctx, origin="historical_import")


# --- Batches ---------------------------------------------------------------------------------------


def _derived_status(stored: str, counts: dict[str, int] | None) -> str:
    """The batch status from its files. Settlement runs in its own transaction after each document; if
    that ever failed, the stored status could lag, so what is reported is derived from the file states."""
    if not counts:
        return stored
    if any(counts.get(s) for s in ACTIVE):
        return "processing"
    issues = any(counts.get(s) for s in ("awaiting_mapping", "failed", "rejected", "unsupported"))
    return "completed_with_issues" if issues else "completed"


def batch_out(b: ImportBatch, counts: dict[str, int] | None = None) -> dict[str, Any]:
    return {
        "id": str(b.id),
        "display_id": b.display_id,
        "label": b.label,
        "status": _derived_status(b.status, counts),
        "defaults": b.defaults,
        "created_at": b.created_at.isoformat(),
        "updated_at": b.updated_at.isoformat(),
        "file_states": counts or {},
        "attention": sum((counts or {}).get(s, 0) for s in NEEDS_PERSON),
    }


def create_batch(ctx: Ctx, label: str, defaults: dict[str, Any] | None = None) -> dict[str, Any]:
    ctx = history_ctx(ctx)
    _metadata("", {}, defaults or {})  # refuses an impossible default date before any file is added
    b = ImportBatch(
        display_id=next_display_ids(ctx.db, "batch_display_seq", "HB", 1)[0],
        kind="historical",
        label=(label.strip() or "Historical import")[:300],
        status="open",
        defaults={k: v for k, v in (defaults or {}).items() if v},
        created_by=ctx.principal.person_id,
    )
    ctx.db.add(b)
    ctx.db.flush()
    ctx.event("history.batch_created", "import_batch", b.id, key=f"history.batch_created:{b.id}")
    return batch_out(b)


def _file_states(db: Session, batch_id: uuid.UUID) -> dict[str, int]:
    db.flush()  # sessions don't autoflush; count the states just set
    rows = db.execute(
        select(Document.ingest_state, func.count())
        .where(Document.batch_id == batch_id, Document.deleted_at.is_(None))
        .group_by(Document.ingest_state)
    ).all()
    return {str(s): int(n) for s, n in rows}


def list_batches(db: Session) -> list[dict[str, Any]]:
    """Every import with what it holds and what still needs a person, in a fixed number of queries."""
    db.flush()
    states: dict[uuid.UUID, dict[str, int]] = {}
    for bid, state, n in db.execute(
        select(Document.batch_id, Document.ingest_state, func.count())
        .where(Document.batch_id.is_not(None), Document.deleted_at.is_(None))
        .group_by(Document.batch_id, Document.ingest_state)
    ):
        states.setdefault(bid, {})[str(state)] = int(n)  # type: ignore[arg-type]
    held = {
        bid: (int(qns), int(answers))
        for bid, qns, answers in db.execute(
            select(
                Questionnaire.batch_id,
                func.count(func.distinct(Questionnaire.id)),
                func.count(Question.current_answer_version_id),
            )
            .outerjoin(Question, Question.questionnaire_id == Questionnaire.id)
            .where(Questionnaire.origin == "historical", Questionnaire.batch_id.is_not(None))
            .group_by(Questionnaire.batch_id)
        )
    }
    batches = db.scalars(
        select(ImportBatch).where(ImportBatch.kind == "historical").order_by(ImportBatch.created_at.desc())
    ).all()
    return [
        {
            **batch_out(b, states.get(b.id, {})),
            "questionnaires": held.get(b.id, (0, 0))[0],
            "answers": held.get(b.id, (0, 0))[1],
        }
        for b in batches
    ]


def rename_batch(ctx: Ctx, batch_id: uuid.UUID, label: str) -> dict[str, Any]:
    ctx = history_ctx(ctx)
    b = _batch(ctx.db, batch_id, lock=True)
    new = label.strip()[:300]
    if not new:
        raise ServiceError(422, "name_required", "Give this import a name.")
    if new != b.label:
        ctx.event("history.batch_renamed", "import_batch", b.id, payload={"renamed": True})
        b.label, b.updated_at = new, utcnow()
    return batch_out(b, _file_states(ctx.db, b.id))


def _batch(db: Session, batch_id: uuid.UUID, *, lock: bool = False) -> ImportBatch:
    b = db.get(ImportBatch, batch_id, with_for_update=lock)
    if b is None or b.kind != "historical":
        raise not_found("Import")
    return b


def _valid_day(value: str) -> bool:
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return len(value) == 10


def _metadata(filename: str, given: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    """Observed or operator-supplied metadata only, each with its source. Unknown stays absent.

    A date keeps the precision it was observed with: a file name with only a year and month records the
    month ("2025-03", precision month), never an invented first-of-month day.
    """
    md: dict[str, Any] = {}
    for key in ("customer_name", "answered_on", "title"):
        for source, values in (("operator", given), ("batch_default", defaults)):
            if values.get(key):
                value = str(values[key])[:300]
                if key == "answered_on":
                    if not _valid_day(value):
                        raise ServiceError(422, "invalid_date", f"{value!r} is not a calendar date.")
                    md[key] = {"value": value, "source": source, "precision": "day"}
                else:
                    md[key] = {"value": value, "source": source}
                break
    if "answered_on" not in md:
        for m in _DATE_IN_NAME.finditer(filename):
            y, mo, d = m.group(1), m.group(2), m.group(3)
            if d and not _valid_day(f"{y}-{mo}-{d}"):
                continue  # "2025-02-31" is not a date; nothing is recorded from it
            md["answered_on"] = {
                "value": f"{y}-{mo}-{d}" if d else f"{y}-{mo}",
                "source": "file_name",
                "precision": "day" if d else "month",
            }
            break
    return md


def _enqueue(db: Session, document_id: uuid.UUID) -> None:
    from sqp.jobs.enqueue import defer
    from sqp.jobs.tasks import process_historical_document

    defer(
        db,
        process_historical_document,
        queueing_lock=f"history_doc:{document_id}",
        document_id=str(document_id),
    )


def _new_document(
    ctx: Ctx,
    batch: ImportBatch,
    data: bytes,
    name: str,
    *,
    parent: Document | None = None,
    entry_name: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> Document:
    sha = hashlib.sha256(data).hexdigest()
    first = ctx.db.scalars(
        select(Document.id)
        .where(
            Document.sha256 == sha,
            Document.origin == "historical",
            Document.deleted_at.is_(None),
            Document.duplicate_of.is_(None),
            Document.ingest_state.notin_(("failed", "rejected")),
        )
        .order_by(Document.created_at)
    ).first()
    doc = Document(
        origin="historical",
        sha256=sha,
        filename=name,
        media_type="application/octet-stream",
        size_bytes=len(data),
        parse_status="detected",
        created_by=ctx.principal.person_id,
        batch_id=batch.id,
        parent_document_id=parent.id if parent else None,
        entry_name=entry_name,
        detected_metadata=_metadata(entry_name or name, metadata or {}, batch.defaults),
        ingest_state="queued",
    )
    if data:
        doc.blob_key = ctx.blobs.put(data)  # the immutable original (D16), kept even for failures
    if first is not None:
        doc.duplicate_of, doc.ingest_state = first, "duplicate"
    ctx.db.add(doc)
    ctx.db.flush()
    ctx.event(
        "document.uploaded",
        "document",
        doc.id,
        key=f"document.uploaded:{doc.id}",
        correlation_id=batch.id,
        payload={
            "sha256": sha,
            "size_bytes": len(data),
            "duplicate_of": str(first) if first else None,
            "from_archive": parent is not None,
        },
    )
    if doc.ingest_state == "queued":
        _enqueue(ctx.db, doc.id)
    return doc


def add_file(
    ctx: Ctx, batch_id: uuid.UUID, data: bytes, filename: str | None, metadata: dict[str, Any] | None = None
) -> dict[str, Any]:
    ctx = history_ctx(ctx)
    batch = _batch(ctx.db, batch_id, lock=True)
    # An empty file is still recorded (and fails processing visibly), so the reconciliation accounts for it.
    doc = _new_document(ctx, batch, data, imports.clean_filename(filename), metadata=metadata)
    batch.status, batch.updated_at = (
        ("processing" if doc.ingest_state == "queued" else batch.status),
        utcnow(),
    )
    _settle_batch(ctx, batch)
    return document_out(doc)


def document_out(d: Document) -> dict[str, Any]:
    return {
        "id": str(d.id),
        "filename": d.filename,
        "entry_name": d.entry_name,
        "parent_document_id": str(d.parent_document_id) if d.parent_document_id else None,
        "sha256": d.sha256,
        "size_bytes": d.size_bytes,
        "state": d.ingest_state,
        "duplicate_of": str(d.duplicate_of) if d.duplicate_of else None,
        "detected_type": d.detected_type,
        "error": d.parse_error,
        "metadata": d.detected_metadata,
        "template_fingerprint": (d.format_profile or {}).get("template_fingerprint"),
        "archive": (d.format_profile or {}).get("archive"),
        # "automatic": read with a confident machine-proposed structure, no operator confirmation.
        "structure_source": (d.format_profile or {}).get("structure_source"),
        # Why a file waits for a person; only meaningful while it does.
        "waiting_for": (d.format_profile or {}).get("waiting_for")
        if d.ingest_state == "awaiting_mapping"
        else None,
        "exclusion": {k: v for k, v in (d.exclusion or {}).items() if k != "by"}
        if d.ingest_state == "excluded"
        else None,
        "created_at": d.created_at.isoformat(),
    }


# --- Processing (the job body) ---------------------------------------------------------------------


def process_document(ctx: Ctx, document_id: uuid.UUID) -> str:
    """Process one queued document. Returns its resulting state. Safe to call repeatedly."""
    ctx = replace(history_ctx(ctx), actor_type="system")
    db = ctx.db
    doc = db.get(Document, document_id, with_for_update=True)
    if doc is None or doc.origin != "historical" or doc.ingest_state not in ("queued", "processing"):
        return doc.ingest_state or "missing" if doc else "missing"
    batch = _batch(db, doc.batch_id, lock=False) if doc.batch_id else None
    watch = Stopwatch()
    doc.ingest_state = "processing"
    name = doc.entry_name or doc.filename or "upload"
    data = ctx.blobs.get(doc.blob_key) if doc.blob_key else b""

    if not data:
        _fail(
            ctx, doc, "unsupported", {"code": "empty_or_oversized", "message": "Empty or over the size limit"}
        )
    else:
        kind = imports.sniff_unsupported(data, name)
        if kind == "zip":
            _expand(ctx, doc, batch, data)
        elif len(data) > ctx.limits.max_bytes:
            _fail(
                ctx, doc, "unsupported", {"code": "file_too_large", "message": "Over the per-file size limit"}
            )
        elif kind is not None:
            doc.detected_type = kind
            _fail(
                ctx,
                doc,
                "unsupported",
                {"code": "unsupported_format", "message": f"{kind.upper()} files are not supported"},
            )
        else:
            _extract_or_wait(ctx, doc, batch, data, name)
    ctx.event(
        "history.document_processed",
        "document",
        doc.id,
        key=f"history.document_processed:{doc.id}",
        correlation_id=doc.batch_id,
        payload={"state": doc.ingest_state, "duration_ms": watch.ms(), "detected_type": doc.detected_type},
    )
    # The batch is settled by settle_batch_of() in its own transaction once this one commits: holding
    # the batch row lock inside every document transaction made concurrent workers deadlock (found by
    # the M3.1 multi-worker Compose run).
    return str(doc.ingest_state)


def settle_batch_of(ctx: Ctx, document_id: uuid.UUID) -> None:
    """Recompute the status of the document's batch (short transaction, batch row locked first)."""
    ctx = replace(history_ctx(ctx), actor_type="system")
    doc = ctx.db.get(Document, document_id)
    if doc is not None and doc.batch_id:
        _settle_batch(ctx, _batch(ctx.db, doc.batch_id, lock=True))


def mark_failed(ctx: Ctx, document_id: uuid.UUID, error_type: str) -> None:
    """After an unexpected error in the job (its transaction rolled back): record a visible failure.
    Only the exception type is stored; never content from the file."""
    ctx = replace(history_ctx(ctx), actor_type="system")
    doc = ctx.db.get(Document, document_id, with_for_update=True)
    if doc is None or doc.ingest_state not in ("queued", "processing"):
        return
    _fail(ctx, doc, "failed", {"code": "processing_error", "message": f"Processing failed ({error_type})"})
    if doc.batch_id:
        _settle_batch(ctx, _batch(ctx.db, doc.batch_id, lock=True))


def _fail(ctx: Ctx, doc: Document, state: str, error: dict[str, Any]) -> None:
    doc.ingest_state = state
    doc.parse_status = "unsupported_format" if state == "unsupported" else "failed"
    doc.parse_error = error


def _expand(ctx: Ctx, doc: Document, batch: ImportBatch | None, data: bytes) -> None:
    doc.detected_type = "zip"
    if doc.parent_document_id is not None:
        _fail(
            ctx,
            doc,
            "unsupported",
            {"code": "nested_archive", "message": "Archives inside archives are not expanded"},
        )
        return
    result = expand(data)
    if result.rejected:
        _fail(ctx, doc, "rejected", {"code": "archive_rejected", "message": result.rejected})
        doc.format_profile = {"archive": {"entries": 0, "skipped": result.skipped}}
        return
    assert batch is not None
    for entry in result.entries:
        _new_document(
            ctx,
            batch,
            entry.data,
            imports.clean_filename(entry.name),
            parent=doc,
            entry_name=entry.name[:1000],
            metadata={
                k: v["value"] for k, v in doc.detected_metadata.items() if v.get("source") == "operator"
            },
        )
    doc.ingest_state, doc.parse_status = "expanded", "parsed"
    doc.format_profile = {"archive": {"entries": len(result.entries), "skipped": result.skipped}}


def _extract_or_wait(ctx: Ctx, doc: Document, batch: ImportBatch | None, data: bytes, name: str) -> None:
    try:
        adapter, detection = imports._detect(ctx, SourceInput(data, name))
    except imports._NoAdapter as failure:
        exc = failure.error
        doc.adapter = failure.adapter.kind
        doc.detected_type = (
            failure.adapter.kind if exc.status == "malformed" else (exc.problem.code or "unknown")
        )
        _fail(ctx, doc, "unsupported" if exc.status == "unsupported" else "failed", exc.problem.as_dict())
        return
    doc.adapter, doc.detected_type = detection.kind, detection.kind
    doc.media_type = str(detection.profile.get("media_type") or "application/octet-stream")
    doc.format_profile = {**detection.profile, "needs_confirmation": list(detection.needs_confirmation)}
    parsed = imports._parse(ctx, adapter, doc, detection.profile)
    proposal = adapter.propose_mapping(parsed)
    recognized = imports._recognize(ctx.db, adapter, parsed, proposal)
    if recognized is not None and not imports._pending(detection.needs_confirmation, recognized[1]):
        _extract(ctx, doc, adapter, parsed, recognized[1], reused=True)
        return
    # No approved layout yet. History is read-only, so a confident proposal is applied without an operator,
    # unless the file needs a reading confirmation (e.g. its encoding) or resembles an approved layout whose
    # mapping a person chose deliberately.
    similar = imports._similar(ctx.db, adapter.kind, proposal.header) if recognized is None else None
    if recognized is None and not detection.needs_confirmation and similar is None:
        auto = imports.automatic_mapping(ctx, doc, adapter, parsed, proposal)
        if auto is not None:
            doc.format_profile = {
                **(doc.format_profile or {}),
                "template_fingerprint": proposal.fingerprint,
                "structure_source": "automatic",
            }
            _extract(ctx, doc, adapter, parsed, auto, reused=False)
            return
    # Waits for one structure confirmation per template family; files of the same layout share it.
    doc.ingest_state, doc.parse_status = "awaiting_mapping", "awaiting_mapping"
    doc.format_profile = {
        **(doc.format_profile or {}),
        "template_fingerprint": proposal.fingerprint,
        "header": list(proposal.header),
        "waiting_for": "encoding"
        if detection.needs_confirmation
        else "no_question_column"
        if not any(c.role == "question_text" for c in proposal.columns)
        else "changed_layout"
        if similar is not None
        else "unsure",
    }


def _parse_date(md: dict[str, Any]) -> datetime | None:
    """A day-precision date only: a month-only observation stays in the metadata, not in received_at."""
    v = md.get("answered_on") or {}
    if v.get("precision", "day") != "day" or not _valid_day(str(v.get("value") or "")):
        return None
    return datetime.combine(date.fromisoformat(str(v["value"])), datetime.min.time(), tzinfo=UTC)


def _extract(
    ctx: Ctx,
    doc: Document,
    adapter: FormatAdapter,
    parsed: ParsedSource,
    mapping_row: TemplateMapping,
    *,
    reused: bool,
) -> None:
    db = ctx.db
    if db.scalar(select(Questionnaire.id).where(Questionnaire.source_document_id == doc.id)) is not None:
        doc.ingest_state = "extracted"  # already done by an earlier attempt
        return
    extraction = adapter.extract(parsed, mapping_row.mapping)
    md = doc.detected_metadata or {}
    title = (md.get("title") or {}).get("value") or (
        doc.entry_name or doc.filename or "Questionnaire"
    ).rsplit(".", 1)[0]
    qn = Questionnaire(
        display_id=next_display_ids(db, "questionnaire_display_seq", "QN", 1)[0],
        origin="historical",
        status="archived",
        title=str(title)[:300],
        customer_name=(md.get("customer_name") or {}).get("value"),
        received_at=_parse_date(md),
        source_document_id=doc.id,
        template_mapping_id=mapping_row.id,
        created_by=doc.created_by,
        batch_id=doc.batch_id,
        metadata_basis={
            k: {"source": v.get("source"), **({"precision": v["precision"]} if "precision" in v else {})}
            for k, v in md.items()
        },
    )
    db.add(qn)
    db.flush()
    qn.family_id = qn.id

    by_ordinal = {r.ordinal: r for r in extraction.records}
    record_rows: list[dict[str, Any]] = []
    record_ids: dict[int, uuid.UUID] = {}
    for rec in parsed.records:
        rid = uuid7()
        record_ids[rec.ordinal] = rid
        er = by_ordinal.get(rec.ordinal)
        record_rows.append(
            {
                "id": rid,
                "document_id": doc.id,
                "ordinal": rec.ordinal,
                "kind": er.kind if er else "unknown",
                "status": er.status if er else "failed",
                "reason": er.reason if er else "not_classified",
                "source_ref": rec.source_ref,
                "record_fingerprint": rec.fingerprint,
                "question_id": None,
            }
        )
    answered = [
        q
        for q in extraction.questions
        if q.prefilled and ((q.prefilled.get("text") or "").strip() or q.prefilled.get("choice"))
    ]
    qdisplay = next_display_ids(db, "question_display_seq", "Q", len(extraction.questions))
    hdisplay = iter(next_display_ids(db, "hist_display_seq", "HIST", len(answered)))
    question_rows, answer_rows = [], []
    for i, q in enumerate(extraction.questions):
        qid = uuid7()
        version_id = None
        p = q.prefilled or {}
        if (p.get("text") or "").strip() or p.get("choice"):
            version_id = uuid7()
            answer_rows.append(
                {
                    "id": version_id,
                    "question_id": qid,
                    "version": 1,
                    "parent_version_id": None,
                    "choice": p.get("choice") or None,
                    "text": p.get("text") or "",
                    "origin": "historical",
                    "author_id": None,
                    "persistence_decision": None,
                    "display_id": next(hdisplay),
                }
            )
        question_rows.append(
            {
                "id": qid,
                "display_id": qdisplay[i],
                "questionnaire_id": qn.id,
                "ordinal": q.ordinal,
                "section": q.section,
                "text": q.text,
                "guidance": q.guidance,
                "vendor_question_id": q.vendor_question_id,
                "constraints": q.constraints,
                "targets": {},  # history is never written back to a file
                "source_record_id": record_ids.get(q.ordinal),
                "status": "open",
                "current_answer_version_id": version_id,
                "approved_answer_version_id": None,  # a historical answer is never approved (D13)
                "revision": 0,
                "is_follow_up": False,
                "assignee_id": None,
            }
        )
    rows_by_ordinal = {r["ordinal"]: r for r in record_rows}
    for qr in question_rows:
        rows_by_ordinal[qr["ordinal"]]["question_id"] = qr["id"]
    for chunk in _chunks(record_rows):
        db.execute(insert(SourceRecord), chunk)
    for chunk in _chunks(question_rows):
        db.execute(insert(Question), chunk)
    for chunk in _chunks(answer_rows):
        db.execute(insert(AnswerVersion), chunk)
    # Classified as stored: until then an answer counts as restricted for everyone without access.
    from sqp.history.restriction import classify_answers

    classify_answers(db, [uuid.UUID(str(r["id"])) for r in answer_rows])
    doc.ingest_state, doc.parse_status = "extracted", "parsed"
    prior = doc.format_profile or {}
    doc.format_profile = {
        **parsed.profile,
        "template_fingerprint": prior.get("template_fingerprint"),
        **({"structure_source": prior["structure_source"]} if prior.get("structure_source") else {}),
    }
    doc.template_mapping_id = mapping_row.id
    statuses = Counter(r["status"] for r in record_rows)
    ctx.event(
        "document.parsed",
        "document",
        doc.id,
        key=f"document.parsed:{doc.id}",
        correlation_id=qn.id,
        payload={
            "adapter": adapter.kind,
            "records_by_kind": extraction.counts,
            "records_by_status": dict(statuses),
            "questions": len(question_rows),
            "answers": len(answer_rows),
            "warnings": [w.code for w in extraction.warnings],
            "mapping_reused": reused,
        },
    )
    ctx.event(
        "questionnaire.created",
        "questionnaire",
        qn.id,
        key=f"questionnaire.created:{qn.id}",
        correlation_id=doc.batch_id,
        payload={
            "origin": "historical",
            "source": "historical_import",
            "document_id": str(doc.id),
            "question_count": len(question_rows),
            "answer_count": len(answer_rows),
        },
    )


def _chunks(rows: list[dict[str, Any]], n: int = 2000) -> list[list[dict[str, Any]]]:
    return [rows[i : i + n] for i in range(0, len(rows), n)]


# --- Operator actions ------------------------------------------------------------------------------


def confirm_structure(ctx: Ctx, document_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    """Confirm the structure of one waiting file; every other waiting file of that layout follows."""
    ctx = history_ctx(ctx)
    db = ctx.db
    doc = db.get(Document, document_id, with_for_update=True)
    if doc is None or doc.origin != "historical" or doc.deleted_at is not None:
        raise not_found("Historical file")
    if doc.ingest_state != "awaiting_mapping" or doc.adapter is None:
        raise conflict("not_awaiting_mapping", "This file is not waiting for a structure confirmation.")
    if body.get("mapping") is None:
        raise ServiceError(422, "mapping_required", "Confirm the structure of this file.")
    adapter = get_adapter(doc.adapter)
    profile = imports._profile_with(doc, body)
    parsed = imports._parse(ctx, adapter, doc, profile)
    proposal = adapter.propose_mapping(parsed, body["mapping"].get("header_row"))
    try:
        _tpl, mapping_row, reused, _reason = imports.resolve_mapping(
            ctx, doc, adapter, parsed, proposal, body
        )
    except MappingInvalid as exc:  # pragma: no cover - resolve_mapping converts it
        raise ServiceError(422, "mapping_invalid", str(exc)) from exc
    _extract(ctx, doc, adapter, parsed, mapping_row, reused=reused)
    requeued = _requeue_waiting(ctx, exclude=doc.id)
    if doc.batch_id:
        _settle_batch(ctx, _batch(db, doc.batch_id, lock=True))
    return {"document": document_out(doc), "requeued": requeued}


def _requeue_waiting(ctx: Ctx, *, exclude: uuid.UUID | None = None) -> int:
    """A new approved mapping may match files waiting in any batch: send them back through the job."""
    ids = ctx.db.scalars(
        select(Document.id)
        .where(
            Document.origin == "historical",
            Document.ingest_state == "awaiting_mapping",
            Document.id != exclude,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for did in ids:
        ctx.db.execute(update(Document).where(Document.id == did).values(ingest_state="queued"))
        _enqueue(ctx.db, did)
    return len(ids)


def retry_document(ctx: Ctx, document_id: uuid.UUID) -> dict[str, Any]:
    ctx = history_ctx(ctx)
    doc = ctx.db.get(Document, document_id, with_for_update=True)
    if doc is None or doc.origin != "historical":
        raise not_found("Historical file")
    if doc.ingest_state != "failed":
        raise conflict("not_failed", "Only a failed file can be retried.")
    doc.ingest_state, doc.parse_error, doc.parse_status = "queued", None, "detected"
    _enqueue(ctx.db, doc.id)
    ctx.event("history.document_retried", "document", doc.id, correlation_id=doc.batch_id)
    if doc.batch_id:
        b = _batch(ctx.db, doc.batch_id, lock=True)
        b.status = "processing"
    return document_out(doc)


def exclude_files(ctx: Ctx, ids: list[uuid.UUID], reason: str, note: str | None) -> dict[str, Any]:
    """Leave files out of their import, with a reason. Reversible: the original is kept, and the file goes
    back through the same reading when it is restored. All or nothing, so a mixed request changes nothing."""
    ctx = history_ctx(ctx)
    note = (note or "").strip()[:500] or None
    if reason not in EXCLUSION_REASONS:
        raise ServiceError(422, "unknown_reason", "Choose why this file is left out.")
    if reason == "other" and not note:
        raise ServiceError(422, "note_required", "Say why this file is left out.")
    docs = _files(ctx, ids)
    for doc in docs:
        if doc.ingest_state not in EXCLUDABLE:
            raise conflict(
                "not_excludable",
                "Only a file that gave no answers can be left out. Reload to see its state.",
            )
        doc.exclusion = {
            "reason": reason,
            "note": note,
            "by": str(ctx.principal.person_id) if ctx.principal.person_id else None,
            "at": utcnow().isoformat(),
            "from": doc.ingest_state,
        }
        doc.ingest_state = "excluded"
        ctx.event(
            "history.document_excluded",
            "document",
            doc.id,
            correlation_id=doc.batch_id,
            # The note can name a customer; it stays on the file, where it can be changed.
            payload={"reason": reason, "noted": note is not None, "from": doc.exclusion["from"]},
        )
    _settle_batches(ctx, docs)
    return {"files": [document_out(d) for d in docs]}


def restore_files(ctx: Ctx, ids: list[uuid.UUID]) -> dict[str, Any]:
    """Bring excluded files back by reading them again: a layout confirmed meanwhile may now fit."""
    ctx = history_ctx(ctx)
    docs = _files(ctx, ids)
    for doc in docs:
        if doc.ingest_state != "excluded":
            raise conflict("not_excluded", "This file is not left out. Refresh to see its state.")
        was = doc.exclusion or {}
        doc.exclusion, doc.ingest_state, doc.parse_error, doc.parse_status = None, "queued", None, "detected"
        _enqueue(ctx.db, doc.id)
        ctx.event(
            "history.document_restored",
            "document",
            doc.id,
            correlation_id=doc.batch_id,
            payload={"reason": was.get("reason"), "excluded_at": was.get("at")},
        )
    _settle_batches(ctx, docs)
    return {"files": [document_out(d) for d in docs]}


def set_customers(ctx: Ctx, names: dict[uuid.UUID, str | None]) -> dict[str, Any]:
    """Who imported questionnaires came from, when neither the operator nor the file said so at import.
    It decides what counts as an independent source, and which name is withheld from AI requests."""
    ctx = history_ctx(ctx)
    docs = _files(ctx, list(names))
    questionnaires = {
        q.source_document_id: q
        for q in ctx.db.scalars(select(Questionnaire).where(Questionnaire.source_document_id.in_(names)))
    }
    changed = False
    for doc in docs:
        qn = questionnaires.get(doc.id)
        if qn is None:
            raise conflict("not_imported", "A file that gave no questionnaire has no customer.")
        name = (names[doc.id] or "").strip()[:300] or None
        if name == qn.customer_name:
            continue
        md = {k: v for k, v in doc.detected_metadata.items() if k != "customer_name"}
        basis = {k: v for k, v in qn.metadata_basis.items() if k != "customer_name"}
        if name:
            md["customer_name"] = {"value": name, "source": "operator"}
            basis["customer_name"] = {"source": "operator"}
        ctx.event(
            "history.customer_set",
            "questionnaire",
            qn.id,
            correlation_id=doc.batch_id,
            payload={"set": name is not None, "had_one": qn.customer_name is not None},
        )
        doc.detected_metadata, qn.metadata_basis, qn.customer_name = md, basis, name
        changed = True
    if changed:
        ctx.db.flush()  # the names just set decide which questionnaires are copies of one another
        refresh_families(ctx)
    return {"files": [document_out(d) for d in docs]}


def _files(ctx: Ctx, ids: list[uuid.UUID]) -> list[Document]:
    docs = ctx.db.scalars(
        select(Document)
        .where(Document.id.in_(ids), Document.origin == "historical", Document.deleted_at.is_(None))
        .order_by(Document.id)
        .with_for_update()
    ).all()
    if not ids or len(docs) != len(set(ids)):
        raise not_found("Historical file")
    return list(docs)


def _settle_batches(ctx: Ctx, docs: list[Document]) -> None:
    for bid in sorted({d.batch_id for d in docs if d.batch_id}):
        _settle_batch(ctx, _batch(ctx.db, bid, lock=True))


def mask_preview(ctx: Ctx, out: Any) -> Any:
    """A waiting-file or preview response with every restricted string masked for viewers without
    restricted access (review M3.1-R3): cells, header labels and detection profiles alike, since a
    caller can choose which row is read as the header. Importers need the layout, not the wording."""
    from sqp.history.normalize import _restricted_viewer, _text_restricted

    if _restricted_viewer(ctx):
        return out

    def walk(v: Any) -> Any:
        if isinstance(v, str):
            return "[restricted]" if _text_restricted(v, None) else v
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, tuple):
            return tuple(walk(x) for x in v)
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v

    return walk(out)


def waiting_file(ctx: Ctx, document_id: uuid.UUID) -> dict[str, Any]:
    """What Confirm structure needs for a waiting file (same shape as the live import screen)."""
    doc = ctx.db.get(Document, document_id)
    if doc is None or doc.origin != "historical":
        raise not_found("Historical file")
    out: dict[str, Any] = {"document": document_out(doc)}
    if doc.ingest_state != "awaiting_mapping" or doc.adapter is None:
        return out
    adapter = get_adapter(doc.adapter)
    parsed = imports._parse(ctx, adapter, doc, doc.format_profile or {})
    proposal = adapter.propose_mapping(parsed)
    needs = tuple((doc.format_profile or {}).get("needs_confirmation") or ())
    out.update(imports._state(ctx, adapter, parsed, proposal, needs))
    out["detection"] = {
        "adapter": doc.adapter,
        "profile": doc.format_profile,
        "needs_confirmation": list(needs),
    }
    out["records"] = imports._records_preview(parsed)
    fp = (doc.format_profile or {}).get("template_fingerprint")
    out["same_layout_waiting"] = (
        ctx.db.scalar(
            select(func.count()).where(
                Document.origin == "historical",
                Document.ingest_state == "awaiting_mapping",
                Document.format_profile["template_fingerprint"].astext == fp,
            )
        )
        if fp
        else 1
    )
    return mask_preview(ctx, out)  # type: ignore[no-any-return]


# --- Batch state, families and reconciliation --------------------------------------------------------


def _settle_batch(ctx: Ctx, batch: ImportBatch) -> None:
    states = _file_states(ctx.db, batch.id)
    if not states:
        return
    unresolved = sum(n for s, n in states.items() if s in ("queued", "processing"))
    if unresolved:
        batch.status = "processing"
        return
    issues = sum(
        n for s, n in states.items() if s in ("awaiting_mapping", "failed", "rejected", "unsupported")
    )
    new = "completed_with_issues" if issues else "completed"
    if batch.status != new:
        batch.status, batch.updated_at = new, utcnow()
        refresh_families(ctx)
        ctx.event(
            "history.batch_settled",
            "import_batch",
            batch.id,
            payload={"status": new, "file_states": states},
        )


def refresh_families(ctx: Ctx) -> dict[str, int]:
    """Recompute copy/revision families over all historical questionnaires (bounded candidate search).

    Serialized: two batches settling at once (or a settle and a normalization run) would otherwise each
    compute families from their own snapshot and interleave their writes.
    """
    db = ctx.db
    db.execute(text("select pg_advisory_xact_lock(hashtext('sqp.history_families'))"))
    rows = db.execute(
        select(Question.questionnaire_id, Question.text, AnswerVersion.choice, AnswerVersion.text)
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
        .join(AnswerVersion, AnswerVersion.id == Question.current_answer_version_id)
        .where(Questionnaire.origin == "historical")
    ).all()
    pairs: dict[str, set[str]] = {}
    for qn_id, qtext, choice, atext in rows:
        pairs.setdefault(str(qn_id), set()).add(digest(qtext) + digest(f"{choice or ''}|{atext}"))
    meta = db.execute(
        select(Questionnaire.id, Questionnaire.customer_name, Questionnaire.received_at).where(
            Questionnaire.origin == "historical"
        )
    ).all()
    customer = {str(i): c for i, c, _ in meta}
    dated = {str(i): (r.date() if r else None) for i, _, r in meta}
    for i, _, _ in meta:
        pairs.setdefault(str(i), set())
    result = fam.detect({k: frozenset(v) for k, v in pairs.items()}, customer, dated)
    db.execute(
        update(Questionnaire).where(Questionnaire.origin == "historical").values(family_id=Questionnaire.id)
    )
    for q, root in result.family_of.items():
        if q != root:
            db.execute(
                update(Questionnaire)
                .where(Questionnaire.id == uuid.UUID(q))
                .values(family_id=uuid.UUID(root))
            )
    if result.relations:
        db.execute(
            pg_insert(QuestionnaireRelation)
            .values(
                [
                    {
                        "id": uuid7(),
                        "older_id": uuid.UUID(r.a),
                        "newer_id": uuid.UUID(r.b),
                        "kind": r.kind,
                        "overlap": r.overlap,
                    }
                    for r in result.relations
                ]
            )
            .on_conflict_do_nothing(index_elements=["older_id", "newer_id"])
        )
    db.flush()
    return {
        "families": len(set(result.family_of.values())),
        "copies": sum(1 for r in result.relations if r.kind == "copy"),
        "revisions": sum(1 for r in result.relations if r.kind == "revision"),
    }


def reconciliation(ctx: Ctx, batch_id: uuid.UUID) -> dict[str, Any]:
    """Every file and every record of the batch, in exactly one reported state (M3 §3)."""
    db = ctx.db
    batch = _batch(db, batch_id)
    docs = db.scalars(
        select(Document)
        .where(Document.batch_id == batch.id, Document.deleted_at.is_(None))
        .order_by(Document.created_at)
    ).all()
    doc_ids = [d.id for d in docs]
    qns = {
        sd: (qid, disp, fid)
        for qid, disp, sd, fid in db.execute(
            select(
                Questionnaire.id,
                Questionnaire.display_id,
                Questionnaire.source_document_id,
                Questionnaire.family_id,
            ).where(Questionnaire.source_document_id.in_(doc_ids))
        )
    }
    rec_counts: dict[uuid.UUID, Counter[str]] = {}
    for did, kind, status, n in db.execute(
        select(SourceRecord.document_id, SourceRecord.kind, SourceRecord.status, func.count())
        .where(SourceRecord.document_id.in_(doc_ids))
        .group_by(SourceRecord.document_id, SourceRecord.kind, SourceRecord.status)
    ):
        c = rec_counts.setdefault(did, Counter())
        c[f"{kind}:{status}"] += n
    linked_records = dict(
        db.execute(
            select(SourceRecord.document_id, func.count())
            .where(SourceRecord.document_id.in_(doc_ids), SourceRecord.question_id.is_not(None))
            .group_by(SourceRecord.document_id)
        ).all()
    )
    children = Counter(d.parent_document_id for d in docs if d.parent_document_id is not None)
    dup_targets = {d.duplicate_of for d in docs if d.duplicate_of is not None}
    originals = {d.id: d for d in db.scalars(select(Document).where(Document.id.in_(dup_targets)))}
    target_state = {i: d.ingest_state for i, d in originals.items()}
    original_batches = {
        i: {"id": str(i), "label": label}
        for i, label in db.execute(
            select(ImportBatch.id, ImportBatch.label).where(
                ImportBatch.id.in_({d.batch_id for d in originals.values() if d.batch_id} - {batch.id})
            )
        )
    }
    qn_ids = [v[0] for v in qns.values()]
    q_counts = dict(
        db.execute(
            select(Question.questionnaire_id, func.count())
            .where(Question.questionnaire_id.in_(qn_ids))
            .group_by(Question.questionnaire_id)
        ).all()
    )
    a_counts = dict(
        db.execute(
            select(Question.questionnaire_id, func.count())
            .join(AnswerVersion, AnswerVersion.id == Question.current_answer_version_id)
            .where(Question.questionnaire_id.in_(qn_ids), AnswerVersion.origin == "historical")
            .group_by(Question.questionnaire_id)
        ).all()
    )
    relations = db.execute(
        select(
            QuestionnaireRelation.older_id, QuestionnaireRelation.newer_id, QuestionnaireRelation.kind
        ).where(QuestionnaireRelation.newer_id.in_(qn_ids) | QuestionnaireRelation.older_id.in_(qn_ids))
    ).all()
    rel_of: dict[uuid.UUID, list[dict[str, str]]] = {}
    disp = {v[0]: v[1] for v in qns.values()}
    for older, newer, kind in relations:
        rel_of.setdefault(newer, []).append(
            {"kind": kind, "of": disp.get(older, str(older)), "role": "newer"}
        )
        rel_of.setdefault(older, []).append(
            {"kind": kind, "of": disp.get(newer, str(newer)), "role": "older"}
        )

    files = []
    totals: Counter[str] = Counter()
    # Cross-checks between independently stored facts: each can fail if processing went wrong.
    broken: dict[str, list[str]] = {
        "extracted_files_have_questionnaires": [],
        "questions_match_question_records": [],
        "archive_entries_accounted_for": [],
        "duplicates_point_to_a_kept_original": [],
    }
    for d in docs:
        rc = rec_counts.get(d.id, Counter())
        q = qns.get(d.id)
        questions = int(q_counts.get(q[0], 0)) if q else 0
        answers = int(a_counts.get(q[0], 0)) if q else 0
        records = sum(rc.values())
        entry = {
            **document_out(d),
            "questionnaire": {"id": str(q[0]), "display_id": q[1]} if q else None,
            "original": _original(originals.get(d.duplicate_of), original_batches)
            if d.duplicate_of is not None
            else None,
            "records": records,
            "records_by_kind_status": dict(rc),
            "questions": questions,
            "answers": answers,
            "unanswered_questions": questions - answers,
            "relations": rel_of.get(q[0], []) if q else [],
        }
        files.append(entry)
        totals[f"files:{d.ingest_state}"] += 1
        totals["records"] += records
        totals["questions"] += questions
        totals["answers"] += answers
        for k, n in rc.items():
            kind, status = k.split(":")
            if kind == "question":
                totals["records:question"] += n
            elif status == "failed":
                totals["records:failed"] += n
            else:
                totals["records:other"] += n  # header, preamble, section, blank, instruction
        archive = (d.format_profile or {}).get("archive") or {}
        skipped = archive.get("skipped") or []
        totals["archive_entries_skipped"] += len(skipped)
        name = d.entry_name or d.filename or str(d.id)
        if (d.ingest_state == "extracted") != (q is not None):
            broken["extracted_files_have_questionnaires"].append(name)
        if q is not None and questions != int(linked_records.get(d.id, 0)):
            broken["questions_match_question_records"].append(name)
        if d.ingest_state == "expanded" and int(archive.get("entries", -1)) != children.get(d.id, 0):
            broken["archive_entries_accounted_for"].append(name)
        if d.ingest_state == "duplicate" and (
            d.duplicate_of is None or target_state.get(d.duplicate_of) in (None, "failed", "rejected")
        ):
            broken["duplicates_point_to_a_kept_original"].append(name)
    file_total = len(docs)
    by_state = {k.split(":", 1)[1]: v for k, v in totals.items() if k.startswith("files:")}
    checks = {
        "every_file_has_one_state": sum(by_state.values()) == file_total,
        "every_record_classified": totals["records:question"]
        + totals["records:failed"]
        + totals["records:other"]
        == totals["records"],
        **{k: not v for k, v in broken.items()},
        "unresolved_files": sum(n for s, n in by_state.items() if s in UNRESOLVED),
    }
    checks["all_hold"] = all(v for k, v in checks.items() if k != "unresolved_files")
    return {
        "batch": batch_out(batch, by_state),
        "summary": {
            "files": file_total,
            "files_by_state": by_state,
            "archive_entries_skipped": totals["archive_entries_skipped"],
            "records": totals["records"],
            "question_records": totals["records:question"],
            "failed_records": totals["records:failed"],
            "other_records": totals["records:other"],
            "questions": totals["questions"],
            "historical_answers": totals["answers"],
            "unanswered_questions": totals["questions"] - totals["answers"],
            "copies_or_revisions": sum(1 for f in files if any(r["role"] == "newer" for r in f["relations"])),
        },
        "checks": checks,
        "check_failures": {k: v[:20] for k, v in broken.items() if v},
        "ingestion_complete": checks["unresolved_files"] == 0,
        "analysis": _analysis(db, batch.id),
        "files": files,
    }


def _original(d: Document | None, batches: dict[uuid.UUID, dict[str, str]]) -> dict[str, Any] | None:
    """The first copy of a duplicate, and the import it is in when that is another one."""
    if d is None:
        return None
    return {
        "id": str(d.id),
        "name": d.entry_name or d.filename,
        "state": d.ingest_state,
        "import": batches.get(d.batch_id) if d.batch_id else None,
    }


def _analysis(db: Session, batch_id: uuid.UUID) -> dict[str, Any]:
    """Whether the last finished analysis already read everything in this import."""
    newest = db.scalar(select(func.max(Questionnaire.created_at)).where(Questionnaire.batch_id == batch_id))
    last = db.scalar(
        select(func.max(NormalizationRun.started_at)).where(NormalizationRun.status == "completed")
    )
    running = db.scalar(select(func.count()).where(NormalizationRun.status.in_(("queued", "running"))))
    return {"covered": bool(newest and last and last > newest), "running": bool(running)}
