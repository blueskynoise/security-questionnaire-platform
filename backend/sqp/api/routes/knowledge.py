"""M4 API: the governed knowledge corpus (docs/13-knowledge-lifecycle.md)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from sqp.api.deps import get_db, require
from sqp.api.errors import ApiError
from sqp.api.routes.questionnaires import _ctx, _done
from sqp.core.authz import Action, Principal, can
from sqp.knowledge import read, retrieval, semantic, service
from sqp.knowledge.service import RevisionInput, SourceRef
from sqp.questionnaires.common import ServiceError

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])

Applicability = Literal["unknown", "general", "scoped", "customer_specific"]
Disclosure = Literal["unknown", "external", "nda", "internal", "restricted"]
NdaRule = Literal["unknown", "any_customer_with_nda", "listed_customers", "case_by_case"]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RevisionIn(_In):
    statement: str = Field(min_length=1, max_length=4000)
    assertion_kind: str | None = Field(default=None, max_length=40)
    applicability: Applicability = "unknown"
    scope_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    customer_refs: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=50)
    disclosure: Disclosure = "unknown"
    nda_authorization: NdaRule = "unknown"
    nda_customer_refs: list[Annotated[str, Field(max_length=200)]] = Field(
        default_factory=list, max_length=200
    )
    disclosure_restrictions: str | None = Field(default=None, max_length=2000)
    limitations: str | None = Field(default=None, max_length=2000)

    def to_input(self) -> RevisionInput:
        return RevisionInput(**self.model_dump())


class CreateIn(RevisionIn):
    maintenance: Literal["on_demand", "maintained"] = "on_demand"
    owner_id: uuid.UUID | None = None
    topic: str | None = Field(default=None, max_length=120)
    review_interval_days: int | None = Field(default=None, ge=1, le=3650)
    note: str | None = Field(default=None, max_length=2000)  # optional provenance note for manual entry


class FromCandidateIn(_In):
    proposal_id: uuid.UUID
    revision: RevisionIn | None = None


class FromHistoryIn(_In):
    answer_version_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    revision: RevisionIn


class ReviseIn(RevisionIn):
    base_revision_id: uuid.UUID
    change_reason: str | None = Field(default=None, max_length=2000)


class DecisionIn(_In):
    revision_id: uuid.UUID
    kind: Literal["accuracy", "disclosure"]
    decision: Literal["approved", "rejected"]
    comment: str | None = Field(default=None, max_length=2000)


class MetadataIn(_In):
    version: int
    owner_id: uuid.UUID | None = None
    maintenance: Literal["on_demand", "maintained"] | None = None
    review_interval_days: int | None = Field(default=None, ge=1, le=3650)
    topic: str | None = Field(default=None, max_length=120)
    set: list[Literal["owner_id", "maintenance", "review_interval_days", "topic"]] = Field(min_length=1)


class ReasonIn(_In):
    reason: str | None = Field(default=None, max_length=2000)


class SuspendIn(_In):
    reason: str = Field(min_length=1, max_length=2000)


class ConsolidateIn(_In):
    item_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    reason: str | None = Field(default=None, max_length=2000)


class FlagIn(_In):
    trigger: Literal["source_conflict", "owner_correction", "scope_changed", "renewed_demand", "manual"] = (
        "manual"
    )
    note: str | None = Field(default=None, max_length=2000)


class ResolveIn(_In):
    resolution: Literal["verified", "revised", "suspended", "dismissed"]
    note: str | None = Field(default=None, max_length=2000)


class RelationIn(_In):
    item_a_id: uuid.UUID
    item_b_id: uuid.UUID
    kind: Literal["contradiction", "overlap", "scope_difference", "historical_change", "duplicate"]
    note: str | None = Field(default=None, max_length=2000)


class GrantIn(_In):
    revision_id: uuid.UUID
    questionnaire_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=2000)


class RelatedIn(_In):
    statement: str = Field(min_length=1, max_length=4000)
    exclude_item_id: uuid.UUID | None = None


class BulkIn(_In):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    action: Literal["suspend", "archive", "verify"]
    reason: str | None = Field(default=None, max_length=2000)


# ---------------------------------------------------------------- reading


@router.get("")
def list_items(
    request: Request,
    q: Annotated[str, Query(max_length=300)] = "",
    status: Annotated[
        list[Literal["draft", "approved", "suspended", "archived", "rejected"]] | None, Query()
    ] = None,
    disclosure: Annotated[
        list[Literal["unknown", "external", "nda", "internal", "restricted"]] | None, Query()
    ] = None,
    freshness: Literal["current", "due_soon", "stale", "never_verified"] | None = None,
    maintenance: Literal["on_demand", "maintained"] | None = None,
    owner: Annotated[str | None, Query(max_length=40)] = None,
    topic: Annotated[str | None, Query(max_length=120)] = None,
    pending_revision: bool = False,
    awaiting_approval: bool = False,
    flagged: bool = False,
    contradicting: bool = False,
    sort: Literal["updated", "id", "stale", "relevance"] = "updated",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    principal: Principal = require(Action.KNOWLEDGE_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return read.list_items(
        _ctx(request, db, principal),
        q=q,
        status=status or (),
        disclosure=disclosure or (),
        freshness=freshness,
        maintenance=maintenance,
        owner=owner,
        topic=topic,
        pending_revision=pending_revision,
        awaiting_approval=awaiting_approval,
        flagged=flagged,
        contradicting=contradicting,
        sort=sort,
        limit=limit,
        offset=offset,
    )


@router.get("/summary")
def summary(
    request: Request, principal: Principal = require(Action.KNOWLEDGE_READ), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return read.summary(_ctx(request, db, principal))


@router.get("/export.yaml")
def export_yaml(
    request: Request, principal: Principal = require(Action.KNOWLEDGE_READ), db: Session = Depends(get_db)
) -> Response:
    body = read.export_yaml(_ctx(request, db, principal))
    return Response(
        body,
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="knowledge.yaml"'},
    )


@router.post("/related")
def related(
    body: RelatedIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return read.related(_ctx(request, db, principal), body.statement, exclude=body.exclude_item_id)


@router.get("/for-questionnaire/{questionnaire_id}")
def for_questionnaire(
    questionnaire_id: uuid.UUID,
    request: Request,
    q: Annotated[str, Query(max_length=2000)] = "",
    principal: Principal = require(Action.KNOWLEDGE_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        result = retrieval.for_questionnaire(
            db,
            principal,
            questionnaire_id,
            query=q,
            include_ineligible=True,
            ranker=semantic.ranker(request.app.state.settings),
        )
    except retrieval.RetrievalDenied as exc:
        raise ApiError(404, "not_found", "Questionnaire not found.") from exc
    return retrieval.describe(result)


@router.get("/{item_id}")
def detail(
    item_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return read.item_detail(_ctx(request, db, principal), item_id)


@router.get("/{item_id}/historical-conflicts")
def historical_conflicts(
    item_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return {"items": read.historical_conflicts(_ctx(request, db, principal), item_id)}


# ---------------------------------------------------------------- creating


def _created(request: Request, db: Session, principal: Principal, item_id: uuid.UUID) -> JSONResponse:
    out = read.item_detail(_ctx(request, db, principal), item_id)
    return _done(db, out, 201)


@router.post("", status_code=201)
def create(
    body: CreateIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    fields = body.model_dump(exclude={"maintenance", "owner_id", "topic", "review_interval_days", "note"})
    item = service.create(
        _ctx(request, db, principal),
        RevisionInput(**fields),
        origin="manual",
        sources=[SourceRef("note", None, body.note)] if body.note and body.note.strip() else [],
        maintenance=body.maintenance,
        owner_id=body.owner_id,
        topic=body.topic,
        review_interval_days=body.review_interval_days,
    )
    return _created(request, db, principal, item.id)


@router.post("/from-candidate", status_code=201)
def from_candidate(
    body: FromCandidateIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    item = service.create_from_proposal(
        _ctx(request, db, principal), body.proposal_id, body.revision.to_input() if body.revision else None
    )
    return _created(request, db, principal, item.id)


@router.post("/from-accepted", status_code=201)
def from_accepted(
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    created = service.create_from_accepted(_ctx(request, db, principal))
    db.commit()
    return JSONResponse({"created": created}, status_code=201)


@router.post("/from-history", status_code=201)
def from_history(
    body: FromHistoryIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    item = service.create_from_history(
        _ctx(request, db, principal), body.answer_version_ids, body.revision.to_input()
    )
    return _created(request, db, principal, item.id)


# ---------------------------------------------------------------- changing one item


def _detail(request: Request, db: Session, principal: Principal, item_id: uuid.UUID) -> JSONResponse:
    db.flush()
    out = read.item_detail(_ctx(request, db, principal), item_id)
    return _done(db, out)


@router.post("/{item_id}/revisions")
def revise(
    item_id: uuid.UUID,
    body: ReviseIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    fields = body.model_dump(exclude={"base_revision_id", "change_reason"})
    service.revise(
        _ctx(request, db, principal),
        item_id,
        body.base_revision_id,
        RevisionInput(**fields),
        body.change_reason,
    )
    return _detail(request, db, principal, item_id)


@router.post("/{item_id}/decisions")
def decide(
    item_id: uuid.UUID,
    body: DecisionIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_APPROVE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    service.decide(
        _ctx(request, db, principal), item_id, body.revision_id, body.kind, body.decision, body.comment
    )
    return _detail(request, db, principal, item_id)


@router.patch("/{item_id}")
def update_metadata(
    item_id: uuid.UUID,
    body: MetadataIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    changes: dict[str, Any] = {k: getattr(body, k) for k in body.set}
    if "maintenance" in changes and changes["maintenance"] is None:
        raise ApiError(422, "invalid_maintenance", "Choose a maintenance strategy.")
    service.update_metadata(_ctx(request, db, principal), item_id, body.version, **changes)
    return _detail(request, db, principal, item_id)


@router.post("/{item_id}/suspend")
def suspend(
    item_id: uuid.UUID,
    body: SuspendIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_SUSPEND),
    db: Session = Depends(get_db),
) -> JSONResponse:
    service.suspend(_ctx(request, db, principal), item_id, body.reason)
    return _detail(request, db, principal, item_id)


@router.post("/{item_id}/reinstate")
def reinstate(
    item_id: uuid.UUID,
    body: ReasonIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_APPROVE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    service.reinstate(_ctx(request, db, principal), item_id, body.reason)
    return _detail(request, db, principal, item_id)


@router.post("/{item_id}/archive")
def archive(
    item_id: uuid.UUID,
    body: ReasonIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_RETIRE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    service.archive(_ctx(request, db, principal), item_id, body.reason)
    return _detail(request, db, principal, item_id)


@router.post("/{item_id}/reactivate")
def reactivate(
    item_id: uuid.UUID,
    body: ReasonIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_RETIRE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    service.reactivate(_ctx(request, db, principal), item_id, body.reason)
    return _detail(request, db, principal, item_id)


@router.post("/{item_id}/verify")
def verify(
    item_id: uuid.UUID,
    body: ReasonIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_APPROVE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    service.verify(_ctx(request, db, principal), item_id, body.reason)
    return _detail(request, db, principal, item_id)


@router.post("/{item_id}/consolidate")
def consolidate(
    item_id: uuid.UUID,
    body: ConsolidateIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    service.consolidate(_ctx(request, db, principal), item_id, body.item_ids, body.reason)
    return _detail(request, db, principal, item_id)


@router.post("/{item_id}/flags", status_code=201)
def open_flag(
    item_id: uuid.UUID,
    body: FlagIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_SUSPEND),
    db: Session = Depends(get_db),
) -> JSONResponse:
    service.open_flag(_ctx(request, db, principal), item_id, body.trigger, body.note)
    db.flush()
    return _done(db, read.item_detail(_ctx(request, db, principal), item_id), 201)


@router.post("/flags/{flag_id}/resolve")
def resolve_flag(
    flag_id: uuid.UUID,
    body: ResolveIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_APPROVE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    item = service.resolve_flag(_ctx(request, db, principal), flag_id, body.resolution, body.note)
    return _detail(request, db, principal, item.id)


# ---------------------------------------------------------------- relations and grants


@router.post("/relations", status_code=201)
def decide_relation(
    body: RelationIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    rel = service.decide_relation(
        _ctx(request, db, principal), body.item_a_id, body.item_b_id, body.kind, body.note
    )
    return _done(db, {"id": str(rel.id), "kind": rel.kind}, 201)


@router.post("/relations/{relation_id}/withdraw")
def withdraw_relation(
    relation_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_EDIT),
    db: Session = Depends(get_db),
) -> JSONResponse:
    service.withdraw_relation(_ctx(request, db, principal), relation_id)
    return _done(db, {"ok": True})


@router.post("/grants", status_code=201)
def grant(
    body: GrantIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_APPROVE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    g = service.grant_disclosure(
        _ctx(request, db, principal), body.revision_id, body.questionnaire_id, body.reason
    )
    return _done(db, {"id": str(g.id)}, 201)


@router.post("/grants/{grant_id}/revoke")
def revoke_grant(
    grant_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_SUSPEND),
    db: Session = Depends(get_db),
) -> JSONResponse:
    service.revoke_grant(_ctx(request, db, principal), grant_id)
    return _done(db, {"ok": True})


# ---------------------------------------------------------------- bulk

_BULK_ACTIONS = {
    "suspend": Action.KNOWLEDGE_SUSPEND,
    "archive": Action.KNOWLEDGE_RETIRE,
    "verify": Action.KNOWLEDGE_APPROVE,
}


@router.post("/bulk")
def bulk(
    body: BulkIn,
    request: Request,
    principal: Principal = require(Action.KNOWLEDGE_READ),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Apply one action to many items. Each item succeeds or is reported; nothing is forced."""
    if not can(principal, _BULK_ACTIONS[body.action]):
        raise ApiError(403, "forbidden", "You are not allowed to do that.")
    if body.action == "suspend" and not (body.reason or "").strip():
        raise ApiError(422, "reason_required", "Give a reason for suspending.")
    ctx = _ctx(request, db, principal)
    done: list[str] = []
    skipped: list[dict[str, str]] = []
    for item_id in dict.fromkeys(body.ids):
        try:
            with db.begin_nested():
                if body.action == "suspend":
                    service.suspend(ctx, item_id, body.reason or "")
                elif body.action == "archive":
                    service.archive(ctx, item_id, body.reason)
                else:
                    service.verify(ctx, item_id, body.reason)
            done.append(str(item_id))
        except ServiceError as exc:
            skipped.append({"id": str(item_id), "code": exc.code, "message": exc.message})
    return _done(db, {"done": done, "skipped": skipped})
