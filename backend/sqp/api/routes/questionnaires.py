"""M2 API: imports, questionnaires, questions and answers, approvals, exports."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sqp.api.deps import get_db, require
from sqp.api.errors import ApiError
from sqp.config import Settings
from sqp.core.authz import Action, Principal, can
from sqp.models import (
    AnswerApproval,
    AnswerVersion,
    Document,
    FormatTemplate,
    Question,
    Questionnaire,
    ScopeEntity,
    TemplateMapping,
)
from sqp.questionnaires import answers, exports, imports
from sqp.questionnaires.common import Ctx

router = APIRouter(prefix="/api", tags=["questionnaires"])


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConstraintIn(_In):
    allowed_values: list[str] | None = Field(default=None, max_length=500)
    max_length: int | None = Field(default=None, ge=1)
    match: Literal["exact", "case_insensitive"] | None = None
    source: str | None = Field(default=None, max_length=50)  # e.g. "header_annotation", from the proposal


class MappingIn(_In):
    """Typed at the edge so malformed input is a 422, not a 500 (review L2). Semantics are the adapter's."""

    header_row: int = Field(ge=0)
    roles: list[str] = Field(min_length=1, max_length=1000)
    write_authorized: list[int] = Field(default_factory=list, max_length=1000)
    constraints: dict[str, ConstraintIn] = Field(default_factory=dict)
    confirmed_needs: list[str] | None = None


class PreviewIn(_In):
    encoding: str | None = None
    delimiter: str | None = Field(default=None, max_length=1)
    header_row: int | None = Field(default=None, ge=0)
    mapping: MappingIn | None = None


class ConfirmIn(_In):
    encoding: str | None = None
    delimiter: str | None = Field(default=None, max_length=1)
    mapping: MappingIn | None = None
    title: str | None = Field(default=None, max_length=300)
    customer_name: str | None = Field(default=None, max_length=300)
    due_at: AwareDatetime | None = None
    received_at: AwareDatetime | None = None
    template_label: str | None = Field(default=None, max_length=300)


class QuestionnaireIn(_In):
    title: str = Field(min_length=1, max_length=300)
    customer_name: str | None = Field(default=None, max_length=300)
    due_at: AwareDatetime | None = None
    received_at: AwareDatetime | None = None


class QuestionnairePatch(_In):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    customer_name: str | None = Field(default=None, max_length=300)
    due_at: AwareDatetime | None = None
    received_at: AwareDatetime | None = None
    nda_in_place: Literal["yes", "no", "unknown"] | None = None
    # What the questionnaire is about. Scoped knowledge is eligible only when this is known (13 §4).
    scope_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)


class QuestionIn(_In):
    text: str = Field(min_length=1, max_length=20_000)
    section: str | None = Field(default=None, max_length=500)
    is_follow_up: bool = False


class PastedQuestion(_In):
    text: str = Field(min_length=1, max_length=20_000)
    section: str | None = Field(default=None, max_length=500)
    vendor_question_id: str | None = Field(default=None, max_length=200)


class QuestionsIn(_In):
    questions: list[PastedQuestion] = Field(min_length=1, max_length=answers.MAX_BULK_QUESTIONS)
    is_follow_up: bool = False


class AnswerIn(_In):
    base_version_id: uuid.UUID | None
    choice: str | None = Field(default=None, max_length=2000)
    text: str = Field(default="", max_length=100_000)


class ApproveIn(_In):
    version_id: uuid.UUID
    # M4: archive_only (default) creates nothing; any other value creates a knowledge draft.
    persistence: Literal["archive_only", "reuse_on_demand", "promote", "update_existing"] = "archive_only"
    target_item_id: uuid.UUID | None = None
    # The revision the operator saw when picking the item; a later edit makes the proposal conflict.
    target_base_revision_id: uuid.UUID | None = None


class InsertIn(_In):
    base_version_id: uuid.UUID | None
    revision_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    mode: Literal["append", "replace"] = "append"


class BulkItem(_In):
    question_id: uuid.UUID
    version_id: uuid.UUID


class BulkApproveIn(_In):
    items: list[BulkItem] = Field(min_length=1, max_length=5000)


class RevisionIn(_In):
    revision: int


class MarkIn(_In):
    status: Literal["not_applicable", "restricted"]
    revision: int


class MarkItem(_In):
    question_id: uuid.UUID
    revision: int


class BulkMarkIn(_In):
    status: Literal["not_applicable", "restricted"]
    items: list[MarkItem] = Field(min_length=1, max_length=5000)


class ExportIn(_In):
    kind: Literal["working", "completed"]
    confirm_structural_extensions: bool = False
    clear_unapproved_values: bool = False


class AckIn(_In):
    slot: Literal["choice", "text"]
    kind: Literal["formula", "internal_reference", "not_exported"]
    reason: str = Field(min_length=1, max_length=2000)


class OutcomeIn(_In):
    outcome: Literal["accepted", "rejected", "partial"]
    note: str | None = Field(default=None, max_length=2000)


def _ctx(request: Request, db: Session, principal: Principal) -> Ctx:
    settings: Settings = request.app.state.settings
    return Ctx.build(db, principal, settings)


def _done(db: Session, body: Any, status: int = 200) -> JSONResponse:
    db.commit()
    return JSONResponse(body, status_code=status)


def _attachment(data: bytes, filename: str, media_type: str = "text/csv") -> Response:
    ascii_name = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in filename)
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
    return Response(
        data,
        media_type=media_type
        if media_type in ("text/csv", "application/json")
        else "application/octet-stream",
        headers={"Content-Disposition": disposition, "X-Content-Type-Options": "nosniff"},
    )


# ---------------------------------------------------------------- imports


@router.post("/imports", status_code=201)
async def upload_import(
    request: Request,
    filename: Annotated[str, Query(max_length=300)] = "upload.csv",
    principal: Principal = require(Action.QUESTIONNAIRE_MANAGE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """The raw file is the request body (no multipart parser needed); the name comes in the query."""
    settings: Settings = request.app.state.settings
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.import_max_bytes + 1:
        raise ApiError(413, "file_too_large", f"Files are limited to {settings.import_max_bytes} bytes.")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > settings.import_max_bytes:
            raise ApiError(413, "file_too_large", f"Files are limited to {settings.import_max_bytes} bytes.")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise ApiError(422, "empty_file", "The file is empty.")

    def work() -> dict[str, Any]:
        result = imports.upload(_ctx(request, db, principal), data, filename)
        db.commit()
        return result

    result = await run_in_threadpool(work)
    return JSONResponse(result, status_code=201)


@router.get("/imports")
def list_imports(
    principal: Principal = require(Action.QUESTIONNAIRE_READ), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    return imports.list_imports(db)


@router.get("/imports/{document_id}")
def get_import(
    document_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.QUESTIONNAIRE_MANAGE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return imports.get_import(_ctx(request, db, principal), document_id)


@router.post("/imports/{document_id}/preview")
def preview_import(
    document_id: uuid.UUID,
    body: PreviewIn,
    request: Request,
    principal: Principal = require(Action.QUESTIONNAIRE_MANAGE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return imports.preview(_ctx(request, db, principal), document_id, body.model_dump(exclude_none=True))


@router.post("/imports/{document_id}/confirm", status_code=201)
def confirm_import(
    document_id: uuid.UUID,
    body: ConfirmIn,
    request: Request,
    principal: Principal = require(Action.QUESTIONNAIRE_MANAGE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    result = imports.confirm(_ctx(request, db, principal), document_id, body.model_dump(mode="json"))
    return _done(db, result, 201)


# ---------------------------------------------------------------- questionnaires


def _progress(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, int]]:
    rows = db.execute(
        select(Question.questionnaire_id, Question.status, func.count())
        .where(Question.questionnaire_id.in_(ids))
        .group_by(Question.questionnaire_id, Question.status)
    )
    out: dict[uuid.UUID, dict[str, int]] = {i: {} for i in ids}
    for qid, status, n in rows:
        out[qid][status] = n
    return out


def _qn_out(qn: Questionnaire, progress: dict[str, int]) -> dict[str, Any]:
    total = sum(progress.values())
    resolved = sum(progress.get(s, 0) for s in ("approved", "not_applicable", "restricted"))
    return {
        "id": str(qn.id),
        "display_id": qn.display_id,
        "title": qn.title,
        "customer_name": qn.customer_name,
        "status": qn.status,
        "origin": qn.origin,
        "due_at": qn.due_at.isoformat() if qn.due_at else None,
        "received_at": qn.received_at.isoformat() if qn.received_at else None,
        "completed_at": qn.completed_at.isoformat() if qn.completed_at else None,
        "nda_in_place": qn.nda_in_place,
        "scope_ids": [str(s) for s in qn.scope_ids or []],
        "created_at": qn.created_at.isoformat(),
        "has_template": qn.source_document_id is not None,
        "progress": {"total": total, "resolved": resolved, "by_status": progress},
    }


@router.get("/questionnaires")
def list_questionnaires(
    principal: Principal = require(Action.QUESTIONNAIRE_READ), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(Questionnaire)
            .where(Questionnaire.origin == "live")
            .order_by(Questionnaire.created_at.desc())
        )
    )
    progress = _progress(db, [q.id for q in rows])
    return [_qn_out(q, progress[q.id]) for q in rows]


@router.post("/questionnaires", status_code=201)
def create_questionnaire(
    body: QuestionnaireIn,
    request: Request,
    principal: Principal = require(Action.QUESTIONNAIRE_MANAGE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    qn = answers.create_manual(_ctx(request, db, principal), body.model_dump(mode="json"))
    return _done(db, _qn_out(qn, {}), 201)


def _get_qn(db: Session, questionnaire_id: uuid.UUID) -> Questionnaire:
    qn = db.get(Questionnaire, questionnaire_id)
    if qn is None or qn.origin != "live":
        raise ApiError(404, "not_found", "Questionnaire not found.")
    return qn


@router.get("/questionnaires/{questionnaire_id}")
def get_questionnaire(
    questionnaire_id: uuid.UUID,
    principal: Principal = require(Action.QUESTIONNAIRE_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    qn = _get_qn(db, questionnaire_id)
    out = _qn_out(qn, _progress(db, [qn.id])[qn.id])
    if qn.source_document_id:
        doc = db.get(Document, qn.source_document_id)
        mapping = db.get(TemplateMapping, qn.template_mapping_id) if qn.template_mapping_id else None
        tpl = db.get(FormatTemplate, mapping.template_id) if mapping else None
        out["source"] = {
            "filename": doc.filename if doc else None,
            "encoding_label": (doc.format_profile or {}).get("encoding_label") if doc else None,
            "template_label": tpl.label if tpl else None,
            "mapping_version": mapping.version if mapping else None,
            "compatibility": tpl.compatibility if tpl else None,
        }
    return out


@router.patch("/questionnaires/{questionnaire_id}")
def update_questionnaire(
    questionnaire_id: uuid.UUID,
    body: QuestionnairePatch,
    request: Request,
    principal: Principal = require(Action.QUESTIONNAIRE_MANAGE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    qn = db.get(Questionnaire, questionnaire_id, with_for_update=True)
    if qn is None or qn.origin != "live":
        raise ApiError(404, "not_found", "Questionnaire not found.")
    fields = body.model_fields_set
    for name in fields:
        value = getattr(body, name)
        if name == "title" and not value:
            continue
        if name == "scope_ids":
            value = list(dict.fromkeys(value or []))
            known = set(
                db.scalars(
                    select(ScopeEntity.id).where(ScopeEntity.id.in_(value), ScopeEntity.status == "active")
                )
            )
            if set(value) - known:
                raise ApiError(422, "scope_not_found", "One of the scopes does not exist or is archived.")
        setattr(qn, name, value)
    from sqp.models._types import utcnow

    qn.updated_at = utcnow()
    _ctx(request, db, principal).event(
        "questionnaire.updated",
        "questionnaire",
        qn.id,
        correlation_id=qn.id,
        payload={"fields": sorted(fields)},
    )
    db.flush()
    return _done(db, _qn_out(qn, _progress(db, [qn.id])[qn.id]))


@router.post("/questionnaires/{questionnaire_id}/complete")
def complete_questionnaire(
    questionnaire_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.QUESTIONNAIRE_MANAGE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(db, answers.complete(_ctx(request, db, principal), questionnaire_id))


@router.post("/questionnaires/{questionnaire_id}/reopen")
def reopen_questionnaire(
    questionnaire_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.QUESTIONNAIRE_MANAGE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(db, answers.reopen_questionnaire(_ctx(request, db, principal), questionnaire_id))


@router.get("/questionnaires/{questionnaire_id}/questions")
def list_questions(
    questionnaire_id: uuid.UUID,
    principal: Principal = require(Action.QUESTIONNAIRE_READ),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    _get_qn(db, questionnaire_id)
    questions = list(
        db.scalars(
            select(Question).where(Question.questionnaire_id == questionnaire_id).order_by(Question.ordinal)
        )
    )
    ids = [q.current_answer_version_id for q in questions if q.current_answer_version_id]
    versions = (
        {v.id: v for v in db.scalars(select(AnswerVersion).where(AnswerVersion.id.in_(ids)))} if ids else {}
    )
    return [answers.question_out(q, versions.get(q.current_answer_version_id)) for q in questions]  # type: ignore[arg-type]


@router.post("/questionnaires/{questionnaire_id}/questions", status_code=201)
def add_question(
    questionnaire_id: uuid.UUID,
    body: QuestionIn,
    request: Request,
    principal: Principal = require(Action.QUESTIONNAIRE_MANAGE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    (q,) = answers.add_questions(
        _ctx(request, db, principal), questionnaire_id, [body.model_dump()], is_follow_up=body.is_follow_up
    )
    return _done(db, answers.question_out(q, None), 201)


@router.post("/questionnaires/{questionnaire_id}/questions/bulk", status_code=201)
def add_questions(
    questionnaire_id: uuid.UUID,
    body: QuestionsIn,
    request: Request,
    principal: Principal = require(Action.QUESTIONNAIRE_MANAGE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Add a pasted list of questions, in order."""
    added = answers.add_questions(
        _ctx(request, db, principal),
        questionnaire_id,
        [q.model_dump() for q in body.questions],
        is_follow_up=body.is_follow_up,
    )
    return _done(db, {"questions": [answers.question_out(q, None) for q in added]}, 201)


@router.post("/questionnaires/{questionnaire_id}/statuses")
def bulk_mark(
    questionnaire_id: uuid.UUID,
    body: BulkMarkIn,
    request: Request,
    principal: Principal = require(Action.ANSWER_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    items = [i.model_dump(mode="json") for i in body.items]
    return _done(db, answers.mark_many(_ctx(request, db, principal), questionnaire_id, body.status, items))


@router.post("/questionnaires/{questionnaire_id}/approvals")
def bulk_approve(
    questionnaire_id: uuid.UUID,
    body: BulkApproveIn,
    request: Request,
    principal: Principal = require(Action.ANSWER_APPROVE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    items = [i.model_dump(mode="json") for i in body.items]
    return _done(db, answers.bulk_approve(_ctx(request, db, principal), questionnaire_id, items))


# ---------------------------------------------------------------- questions


@router.put("/questions/{question_id}/answer")
def save_answer(
    question_id: uuid.UUID,
    body: AnswerIn,
    request: Request,
    principal: Principal = require(Action.ANSWER_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    result = answers.save_answer(
        _ctx(request, db, principal), question_id, body.base_version_id, body.choice, body.text
    )
    return _done(db, result)


@router.post("/questions/{question_id}/approve")
def approve(
    question_id: uuid.UUID,
    body: ApproveIn,
    request: Request,
    principal: Principal = require(Action.ANSWER_APPROVE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    if body.persistence != "archive_only" and not can(principal, Action.KNOWLEDGE_EDIT):
        raise ApiError(403, "forbidden", "Keeping an answer as knowledge needs permission to edit knowledge.")
    out = answers.approve(
        _ctx(request, db, principal),
        question_id,
        body.version_id,
        body.persistence,
        body.target_item_id,
        body.target_base_revision_id,
    )
    return _done(db, out)


@router.post("/questions/{question_id}/insert-knowledge")
def insert_knowledge(
    question_id: uuid.UUID,
    body: InsertIn,
    request: Request,
    principal: Principal = require(Action.ANSWER_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    if not can(principal, Action.KNOWLEDGE_READ):  # pragma: no cover - every answer editor can read knowledge
        raise ApiError(403, "forbidden", "Reading knowledge is not allowed.")
    out = answers.insert_knowledge(
        _ctx(request, db, principal), question_id, body.base_version_id, body.revision_ids, body.mode
    )
    return _done(db, out)


@router.post("/questions/{question_id}/reopen")
def reopen(
    question_id: uuid.UUID,
    body: RevisionIn,
    request: Request,
    principal: Principal = require(Action.ANSWER_APPROVE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(db, answers.reopen(_ctx(request, db, principal), question_id, body.revision))


@router.post("/questions/{question_id}/status")
def mark_status(
    question_id: uuid.UUID,
    body: MarkIn,
    request: Request,
    principal: Principal = require(Action.ANSWER_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(db, answers.mark(_ctx(request, db, principal), question_id, body.status, body.revision))


@router.get("/questions/{question_id}/versions")
def versions(
    question_id: uuid.UUID,
    principal: Principal = require(Action.QUESTIONNAIRE_READ),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    q = db.get(Question, question_id)
    qn = db.get(Questionnaire, q.questionnaire_id) if q is not None else None
    # Historical answers are reviewed through /api/history only (separate permission and redaction).
    if qn is None or qn.origin != "live":
        raise ApiError(404, "not_found", "Question not found.")
    rows = db.scalars(
        select(AnswerVersion)
        .where(AnswerVersion.question_id == question_id)
        .order_by(AnswerVersion.version.desc())
    )
    out = []
    for v in rows:
        item = answers.version_out(v) or {}
        item["approvals"] = [
            {
                "decision": a.decision,
                "bulk": a.bulk,
                "approver_id": str(a.approver_id),
                "at": a.created_at.isoformat(),
            }
            for a in db.scalars(
                select(AnswerApproval)
                .where(AnswerApproval.answer_version_id == v.id)
                .order_by(AnswerApproval.created_at)
            )
        ]
        out.append(item)
    return out


@router.post("/questions/{question_id}/acknowledgments", status_code=201)
def acknowledge(
    question_id: uuid.UUID,
    body: AckIn,
    request: Request,
    principal: Principal = require(Action.VALUE_ACKNOWLEDGE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    result = exports.acknowledge(_ctx(request, db, principal), question_id, body.slot, body.kind, body.reason)
    return _done(db, result, 201)


# ---------------------------------------------------------------- exports


@router.get("/questionnaires/{questionnaire_id}/original")
def download_original(
    questionnaire_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.EXPORT),
    db: Session = Depends(get_db),
) -> Response:
    data, filename, media_type = exports.original(_ctx(request, db, principal), questionnaire_id)
    db.commit()
    return _attachment(data, filename, media_type)


@router.post("/questionnaires/{questionnaire_id}/export-plan")
def export_plan(
    questionnaire_id: uuid.UUID,
    body: ExportIn,
    request: Request,
    principal: Principal = require(Action.EXPORT),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ctx = _ctx(request, db, principal)
    built = exports.build(ctx, questionnaire_id, body.kind, body.model_dump())
    return exports.plan_out(ctx, built, body.kind)


@router.post("/questionnaires/{questionnaire_id}/exports")
def create_export(
    questionnaire_id: uuid.UUID,
    body: ExportIn,
    request: Request,
    principal: Principal = require(Action.EXPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    result = exports.generate(_ctx(request, db, principal), questionnaire_id, body.kind, body.model_dump())
    # A refused attempt is still recorded (F6), so commit either way.
    return _done(db, result, 201 if result["exported"] else 422)


@router.get("/questionnaires/{questionnaire_id}/exports")
def list_exports(
    questionnaire_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.QUESTIONNAIRE_READ),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return exports.list_exports(_ctx(request, db, principal), questionnaire_id)


@router.get("/exports/{export_id}/download")
def download_export(
    export_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.EXPORT),
    db: Session = Depends(get_db),
) -> Response:
    data, filename = exports.download(_ctx(request, db, principal), export_id)
    return _attachment(data, filename, "application/json" if filename.endswith(".json") else "text/csv")


@router.post("/exports/{export_id}/reimport-outcome", status_code=201)
def reimport_outcome(
    export_id: uuid.UUID,
    body: OutcomeIn,
    request: Request,
    principal: Principal = require(Action.EXPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    result = exports.record_reimport_outcome(_ctx(request, db, principal), export_id, body.outcome, body.note)
    return _done(db, result, 201)
