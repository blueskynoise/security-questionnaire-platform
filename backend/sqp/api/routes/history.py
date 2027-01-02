"""M3 API: historical import batches, normalization runs, the candidate review queue, history search."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from sqp.api.deps import get_db, require
from sqp.api.errors import ApiError
from sqp.api.routes.knowledge import RevisionIn
from sqp.api.routes.questionnaires import ConfirmIn, PreviewIn, _ctx, _done
from sqp.config import Settings
from sqp.core.authz import Action, Principal
from sqp.history import ingest, normalize, restriction
from sqp.history import search as history_search
from sqp.knowledge.service import RevisionInput
from sqp.library import build, review
from sqp.questionnaires import imports

router = APIRouter(prefix="/api/history", tags=["history"])


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BatchDefaults(_In):
    customer_name: str | None = Field(default=None, max_length=300)
    answered_on: str | None = Field(default=None, max_length=10, pattern=r"^\d{4}-\d{2}-\d{2}$")


class BatchIn(_In):
    label: str = Field(default="", max_length=300)
    defaults: BatchDefaults = Field(default_factory=BatchDefaults)


class BatchPatch(_In):
    label: str = Field(min_length=1, max_length=300)


class FilesIn(_In):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)


class ExcludeIn(FilesIn):
    reason: Literal["not_a_questionnaire", "not_needed", "covered_elsewhere", "unreadable", "other"]
    note: str | None = Field(default=None, max_length=500)


class FileCustomer(_In):
    id: uuid.UUID
    customer_name: str | None = Field(max_length=300)


class CustomersIn(_In):
    files: list[FileCustomer] = Field(min_length=1, max_length=1000)


class RunIn(_In):
    mode: Literal["exact", "scope_aware"] | None = None
    similarity: float | None = Field(default=None, ge=0.3, le=1.0)
    conflict_similarity: float | None = Field(default=None, ge=0.3, le=1.0)
    min_occurrences: int | None = Field(default=None, ge=1, le=100)
    min_questionnaires: int | None = Field(default=None, ge=1, le=100)


class BuildIn(_In):
    with_ai: bool | None = None


class StatementIn(RevisionIn):
    """One statement of a topic, as the person wants it: wording, where it applies and who may see it."""


class ChoiceIn(_In):
    id: uuid.UUID
    revision: int
    action: Literal["use", "history", "reject"]
    replaced: bool = False
    statement: StatementIn | None = None  # required for "use"
    accurate: bool = False
    shareable: bool = False

    def to_choice(self) -> review.Choice:
        if self.action == "use" and self.statement is None:
            raise ApiError(422, "statement_required", "Write the statement.")
        return review.Choice(
            self.id,
            self.action,
            self.revision,
            replaced=self.replaced,
            input=RevisionInput(**self.statement.model_dump()) if self.statement else None,
            accurate=self.accurate,
            shareable=self.shareable,
        )


class SettleIn(_In):
    revision: int
    choices: list[ChoiceIn] = Field(min_length=1, max_length=200)
    both_hold: bool = False


class AskIn(_In):
    revision: int
    person_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=2000)


class TopicNoteIn(_In):
    revision: int
    note: str | None = Field(default=None, max_length=2000)


class TopicIn(_In):
    revision: int


class PickedIn(_In):
    id: uuid.UUID
    revision: int


class TopicBulkIn(_In):
    topics: list[PickedIn] = Field(min_length=1, max_length=200)
    action: Literal["defer", "history", "reopen"]


class DecideIn(_In):
    action: Literal["accept", "edit_accept", "reject", "history_only", "defer", "reopen"]
    revision: int
    statement: str | None = Field(default=None, max_length=4000)
    reason: str | None = Field(default=None, max_length=2000)


class BulkIn(_In):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    action: Literal["reject", "history_only", "defer"]
    reason: str | None = Field(default=None, max_length=2000)


class SplitIn(_In):
    sources: list[str] = Field(min_length=1, max_length=5000)  # HIST-n or HIST-n#sentence
    revision: int
    statement: str | None = Field(default=None, max_length=4000)


class MergeIn(_In):
    ids: list[uuid.UUID] = Field(min_length=2, max_length=50)
    statement: str = Field(min_length=1, max_length=4000)
    acknowledge_differences: bool = False


class PromoteIn(_In):
    answer_version_id: uuid.UUID
    sentence_index: int | None = Field(default=None, ge=1)
    category: Literal["foundational", "high_risk", "contractual", "commercial", "operator_selected"]
    reason: str = Field(min_length=1, max_length=1000)


class RestrictionIn(_In):
    reason: str = Field(default="", max_length=1000)


class AnswerRestrictionIn(RestrictionIn):
    # Search shows equal wordings as one result, so acting on that result means every one of them.
    same_wording: bool = False


# ---------------------------------------------------------------- batches


@router.get("/batches")
def list_batches(
    principal: Principal = require(Action.HISTORY_READ), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    return ingest.list_batches(db)


@router.post("/batches", status_code=201)
def create_batch(
    body: BatchIn,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    out = ingest.create_batch(_ctx(request, db, principal), body.label, body.defaults.model_dump())
    return _done(db, out, 201)


@router.post("/batches/{batch_id}/files", status_code=201)
async def upload_file(
    batch_id: uuid.UUID,
    request: Request,
    filename: Annotated[str, Query(max_length=300)] = "upload.csv",
    customer_name: Annotated[str | None, Query(max_length=300)] = None,
    answered_on: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """One file or ZIP archive per request, as the raw body. Archives are expanded by the worker."""
    settings: Settings = request.app.state.settings
    limit = settings.history_upload_max_bytes
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit + 1:
        raise ApiError(413, "file_too_large", f"Uploads are limited to {limit} bytes.")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise ApiError(413, "file_too_large", f"Uploads are limited to {limit} bytes.")
        chunks.append(chunk)
    data = b"".join(chunks)

    def work() -> dict[str, Any]:
        out = ingest.add_file(
            _ctx(request, db, principal),
            batch_id,
            data,
            filename,
            {"customer_name": customer_name, "answered_on": answered_on},
        )
        db.commit()
        return out

    return JSONResponse(await run_in_threadpool(work), status_code=201)


@router.get("/batches/{batch_id}")
def reconciliation(
    batch_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.HISTORY_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ingest.reconciliation(_ctx(request, db, principal), batch_id)


@router.patch("/batches/{batch_id}")
def rename_batch(
    batch_id: uuid.UUID,
    body: BatchPatch,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(db, ingest.rename_batch(_ctx(request, db, principal), batch_id, body.label))


@router.post("/files/exclude")
def exclude_files(
    body: ExcludeIn,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Leave files out of their import with a reason. The originals are kept; restoring reads them again."""
    return _done(db, ingest.exclude_files(_ctx(request, db, principal), body.ids, body.reason, body.note))


@router.post("/files/restore")
def restore_files(
    body: FilesIn,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(db, ingest.restore_files(_ctx(request, db, principal), body.ids))


@router.post("/files/customers")
def set_customers(
    body: CustomersIn,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    names = {f.id: f.customer_name for f in body.files}
    return _done(db, ingest.set_customers(_ctx(request, db, principal), names))


@router.get("/files/{document_id}")
def waiting_file(
    document_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return ingest.waiting_file(_ctx(request, db, principal), document_id)


@router.post("/files/{document_id}/preview")
def preview_file(
    document_id: uuid.UUID,
    body: PreviewIn,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ctx = _ctx(request, db, principal)
    out = imports.preview(ctx, document_id, body.model_dump(exclude_none=True), origin="historical")
    return ingest.mask_preview(ctx, out)  # type: ignore[no-any-return]


@router.post("/files/{document_id}/confirm")
def confirm_structure(
    document_id: uuid.UUID,
    body: ConfirmIn,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    out = ingest.confirm_structure(
        _ctx(request, db, principal), document_id, body.model_dump(exclude_none=True)
    )
    return _done(db, out)


@router.post("/files/{document_id}/retry")
def retry_file(
    document_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(db, ingest.retry_document(_ctx(request, db, principal), document_id))


# ---------------------------------------------------------------- normalization


@router.get("/runs")
def list_runs(
    principal: Principal = require(Action.HISTORY_READ), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    return normalize.list_runs(db)


@router.post("/runs", status_code=201)
def start_run(
    body: RunIn,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(
        db, normalize.start_run(_ctx(request, db, principal), body.model_dump(exclude_none=True)), 201
    )


@router.post("/runs/{run_id}/cancel")
def cancel_run(
    run_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(db, build.cancel(_ctx(request, db, principal), run_id))


@router.get("/library")
def library_state(
    request: Request,
    principal: Principal = require(Action.HISTORY_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """What past answers hold, what is left to decide, and what building the library would do now."""
    return build.state(_ctx(request, db, principal), request.app.state.settings)


@router.post("/library/build", status_code=201)
def build_library(
    body: BuildIn,
    request: Request,
    principal: Principal = require(Action.HISTORY_IMPORT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    ctx = _ctx(request, db, principal)
    return _done(db, build.start(ctx, request.app.state.settings, with_ai=body.with_ai), 201)


# ---------------------------------------------------------------- topics: the guided review (X5)


@router.get("/topics")
def topics(
    request: Request,
    view: Literal["open", "waiting", "deferred", "settled", "kept_out"] = "open",
    category: Literal["ready", "choice", "conflict", "scope", "outdated", "expert", "kept_out"] | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
    principal: Principal = require(Action.HISTORY_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return review.listing(_ctx(request, db, principal), view, category, q, limit, offset)


@router.post("/topics/bulk")
def decide_topics(
    body: TopicBulkIn,
    request: Request,
    principal: Principal = require(Action.CANDIDATE_REVIEW),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(
        db, review.bulk(_ctx(request, db, principal), {t.id: t.revision for t in body.topics}, body.action)
    )


@router.get("/topics/{topic_id}")
def topic(
    topic_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.HISTORY_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return review.detail(_ctx(request, db, principal), topic_id)


@router.post("/topics/{topic_id}/settle")
def settle_topic(
    topic_id: uuid.UUID,
    body: SettleIn,
    request: Request,
    principal: Principal = require(Action.CANDIDATE_REVIEW),
    db: Session = Depends(get_db),
) -> JSONResponse:
    choices = [c.to_choice() for c in body.choices]
    ctx = _ctx(request, db, principal)
    return _done(db, review.settle(ctx, topic_id, body.revision, choices, body.both_hold))


@router.post("/topics/{topic_id}/ask")
def ask_about_topic(
    topic_id: uuid.UUID,
    body: AskIn,
    request: Request,
    principal: Principal = require(Action.CANDIDATE_REVIEW),
    db: Session = Depends(get_db),
) -> JSONResponse:
    ctx = _ctx(request, db, principal)
    return _done(db, review.ask(ctx, topic_id, body.revision, body.person_id, body.note))


@router.post("/topics/{topic_id}/defer")
def defer_topic(
    topic_id: uuid.UUID,
    body: TopicNoteIn,
    request: Request,
    principal: Principal = require(Action.CANDIDATE_REVIEW),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(db, review.defer(_ctx(request, db, principal), topic_id, body.revision, body.note))


@router.post("/topics/{topic_id}/reopen")
def reopen_topic(
    topic_id: uuid.UUID,
    body: TopicIn,
    request: Request,
    principal: Principal = require(Action.CANDIDATE_REVIEW),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(db, review.reopen(_ctx(request, db, principal), topic_id, body.revision))


@router.get("/coverage")
def coverage(
    request: Request, principal: Principal = require(Action.HISTORY_READ), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return normalize.coverage(_ctx(request, db, principal))


@router.get("/candidates")
def candidates(
    request: Request,
    lane: Literal["proposals", "attention"] = "proposals",
    status: Literal[
        "open", "accepted", "edited_accepted", "rejected", "deferred", "history_only", "all"
    ] = "open",
    sort: Literal["demand", "conflicts", "newest", "id"] = "demand",
    flag: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    principal: Principal = require(Action.HISTORY_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return normalize.queue(_ctx(request, db, principal), lane, status, sort, limit, offset, flag)


@router.get("/candidates/{proposal_id}")
def candidate(
    proposal_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.HISTORY_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return normalize.get_proposal(_ctx(request, db, principal), proposal_id)


@router.post("/candidates/{proposal_id}/decision")
def decide(
    proposal_id: uuid.UUID,
    body: DecideIn,
    request: Request,
    principal: Principal = require(Action.CANDIDATE_REVIEW),
    db: Session = Depends(get_db),
) -> JSONResponse:
    out = normalize.decide(
        _ctx(request, db, principal),
        proposal_id,
        body.action,
        revision=body.revision,
        statement=body.statement,
        reason=body.reason,
    )
    return _done(db, out)


@router.post("/candidates/bulk-decision")
def bulk_decide(
    body: BulkIn,
    request: Request,
    principal: Principal = require(Action.CANDIDATE_REVIEW),
    db: Session = Depends(get_db),
) -> JSONResponse:
    return _done(db, normalize.bulk_decide(_ctx(request, db, principal), body.ids, body.action, body.reason))


@router.post("/candidates/{proposal_id}/split", status_code=201)
def split(
    proposal_id: uuid.UUID,
    body: SplitIn,
    request: Request,
    principal: Principal = require(Action.CANDIDATE_REVIEW),
    db: Session = Depends(get_db),
) -> JSONResponse:
    out = normalize.split(
        _ctx(request, db, principal), proposal_id, body.sources, body.revision, body.statement
    )
    return _done(db, out, 201)


@router.post("/candidates/merge", status_code=201)
def merge(
    body: MergeIn,
    request: Request,
    principal: Principal = require(Action.CANDIDATE_REVIEW),
    db: Session = Depends(get_db),
) -> JSONResponse:
    out = normalize.merge(
        _ctx(request, db, principal), body.ids, body.statement, body.acknowledge_differences
    )
    return _done(db, out, 201)


@router.post("/candidates/promote", status_code=201)
def promote(
    body: PromoteIn,
    request: Request,
    principal: Principal = require(Action.CANDIDATE_REVIEW),
    db: Session = Depends(get_db),
) -> JSONResponse:
    out = normalize.promote(
        _ctx(request, db, principal), body.answer_version_id, body.category, body.reason, body.sentence_index
    )
    return _done(db, out, 201)


# ---------------------------------------------------------------- search


@router.get("/search")
def search(
    request: Request,
    q: Annotated[str, Query(max_length=300)] = "",
    customer: Annotated[str | None, Query(max_length=100)] = None,
    coverage: Literal["history_only", "candidate", "excluded"] | None = None,
    questionnaire: Annotated[str | None, Query(max_length=20)] = None,
    same_as: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    principal: Principal = require(Action.HISTORY_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return history_search.search_history(
        _ctx(request, db, principal),
        q,
        limit=limit,
        offset=offset,
        customer=customer,
        coverage=coverage,
        questionnaire=questionnaire,
        same_as=same_as,
    )


@router.get("/search/grouped")
def search_grouped(
    request: Request,
    q: Annotated[str, Query(max_length=1000)] = "",
    coverage: Literal["history_only", "candidate", "excluded"] | None = None,
    questionnaire: Annotated[str | None, Query(max_length=20)] = None,
    closest: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    principal: Principal = require(Action.HISTORY_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Past answers with equal wordings shown once. `closest` looks up a whole question."""
    return history_search.search_grouped(
        _ctx(request, db, principal),
        q,
        limit=limit,
        offset=offset,
        coverage=coverage,
        questionnaire=questionnaire,
        closest=closest,
    )


# ---------------------------------------------------------------- restriction (M3.1 completion)


@router.post("/answers/{answer_version_id}/restriction")
def mark_answer_restricted(
    answer_version_id: uuid.UUID,
    body: AnswerRestrictionIn,
    request: Request,
    principal: Principal = require(Action.RESTRICTION_MARK),
    db: Session = Depends(get_db),
) -> JSONResponse:
    ctx = _ctx(request, db, principal)
    out = restriction.mark_answer(ctx, answer_version_id, body.reason)
    if body.same_wording:
        for other in history_search.same_wording(ctx, answer_version_id):
            if other != answer_version_id:
                restriction.mark_answer(ctx, other, body.reason)
    return _done(db, out)


@router.delete("/answers/{answer_version_id}/restriction")
def clear_answer_restriction(
    answer_version_id: uuid.UUID,
    body: AnswerRestrictionIn,
    request: Request,
    principal: Principal = require(Action.RESTRICTION_CLEAR),
    db: Session = Depends(get_db),
) -> JSONResponse:
    ctx = _ctx(request, db, principal)
    others = history_search.same_wording(ctx, answer_version_id) if body.same_wording else []
    out = restriction.clear_answer(ctx, answer_version_id, body.reason)
    for other in restriction.restricted_answer_ids(db, others) - {answer_version_id}:
        restriction.clear_answer(ctx, other, body.reason)
    return _done(db, out)


@router.post("/candidates/{proposal_id}/restriction")
def mark_candidate_restricted(
    proposal_id: uuid.UUID,
    body: RestrictionIn,
    request: Request,
    principal: Principal = require(Action.RESTRICTION_MARK),
    db: Session = Depends(get_db),
) -> JSONResponse:
    out = review.mark_restricted(_ctx(request, db, principal), proposal_id, body.reason)
    return _done(db, out)


@router.delete("/candidates/{proposal_id}/restriction")
def clear_candidate_restriction(
    proposal_id: uuid.UUID,
    body: RestrictionIn,
    request: Request,
    principal: Principal = require(Action.RESTRICTION_CLEAR),
    db: Session = Depends(get_db),
) -> JSONResponse:
    out = review.clear_restriction(_ctx(request, db, principal), proposal_id, body.reason)
    return _done(db, out)
