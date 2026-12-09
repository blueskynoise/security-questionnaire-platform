"""D27 API: external AI processing policy, destinations, source and record authorizations, holds, and the
decision log (docs/12 §6). No route here sends anything to a provider."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.api.deps import get_db, require
from sqp.core.authz import Action, Principal
from sqp.models import (
    AIDestination,
    ProcessingDecision,
    ProcessingHold,
    ProcessingPolicy,
    ProcessingSourceAuthorization,
)
from sqp.processing import admin
from sqp.processing.boundary import current_policy
from sqp.processing.eligibility import Identifiers, Mode, Sensitivity

router = APIRouter(prefix="/api/processing", tags=["processing"])


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PolicyIn(_In):
    mode: Mode
    sensitivity: Sensitivity = Sensitivity.WITHHOLD_FLAGGED
    identifiers: Identifiers = Identifiers.PSEUDONYMIZE
    dual_approval: bool = False
    destinations: dict[str, list[str]] = Field(default_factory=dict)
    note: str | None = Field(default=None, max_length=2000)
    confirm_expansion: bool = False


class NoteIn(_In):
    note: str | None = Field(default=None, max_length=2000)


class DestinationIn(_In):
    name: str = Field(min_length=1, max_length=200)
    provider: str = Field(min_length=1, max_length=60)
    model: str = Field(min_length=1, max_length=200)
    region: str | None = Field(default=None, max_length=100)
    retention_terms: str | None = Field(default=None, max_length=4000)
    credential_ref: str | None = Field(default=None, max_length=200)
    status: Literal["enabled", "disabled"] = "enabled"


class SourceIn(_In):
    subject_kind: Literal["import_batch", "questionnaire"]
    subject_id: uuid.UUID
    workloads: list[str] | None = None
    reason: str | None = Field(default=None, max_length=2000)
    confirm: bool = False


class SourceRevokeIn(_In):
    subject_kind: Literal["import_batch", "questionnaire"]
    subject_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=2000)


class RecordIn(_In):
    subject_kind: Literal["question", "answer_version", "questionnaire", "knowledge_revision"]
    subject_id: uuid.UUID
    confirm: bool = False


class HoldIn(_In):
    subject_kind: Literal[
        "import_batch",
        "questionnaire",
        "question",
        "answer_version",
        "proposal",
        "cluster",
        "knowledge_item",
    ]
    subject_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=2000)


class HoldReleaseIn(HoldIn):
    confirm: bool = False


def _policy_out(p: ProcessingPolicy | None) -> dict[str, Any] | None:
    if p is None:
        return None
    return {
        "version": p.version,
        "previous_version": p.previous_version,
        "status": p.status,
        "mode": p.mode,
        "sensitivity": p.sensitivity,
        "identifiers": p.identifiers,
        "dual_approval": p.dual_approval,
        "destinations": p.destinations,
        "change": p.change,
        "changes": p.changes,
        "note": p.note,
        "created_by": p.created_by,
        "approved_by": p.approved_by,
        "created_at": p.created_at,
        "effective_at": p.effective_at,
    }


def _dest_out(d: AIDestination) -> dict[str, Any]:
    return {
        "id": d.id,
        "name": d.name,
        "provider": d.provider,
        "model": d.model,
        "region": d.region,
        "retention_terms": d.retention_terms,
        "credential_ref": d.credential_ref,
        "status": d.status,
        "config_digest": d.config_digest,
        "updated_at": d.updated_at,
    }


# Reasons that reveal how an answer is classified. Shown only to people with restricted access; others
# see a generic "withheld" (docs/12 F13).
_SENSITIVE_REASONS = frozenset({"sensitivity_withheld", "unclassified", "access_restricted"})


def _redact(item: dict[str, Any], principal: Principal) -> dict[str, Any]:
    if principal.restricted_access:
        return item
    reasons = [("withheld" if r in _SENSITIVE_REASONS else r) for r in item.get("reasons", [])]
    return {**item, "reasons": list(dict.fromkeys(reasons))}


def _ok[T](db: Session, value: T) -> T:
    db.commit()
    return value


@router.get("/policy")
def get_policy(
    principal: Principal = require(Action.PROCESSING_READ), db: Session = Depends(get_db)
) -> dict[str, Any]:
    versions = db.scalars(select(ProcessingPolicy).order_by(ProcessingPolicy.version.desc()).limit(50))
    current = current_policy(db)
    return {
        "current": _policy_out(current),
        "effective_mode": current.mode if current else Mode.DISABLED.value,
        "versions": [_policy_out(v) for v in versions],
    }


@router.post("/policy", status_code=201)
def change_policy(
    body: PolicyIn, principal: Principal = require(Action.PROCESSING_MANAGE), db: Session = Depends(get_db)
) -> dict[str, Any] | None:
    row = admin.propose_policy(
        db,
        principal.person_id,
        admin.PolicyInput(
            mode=body.mode,
            sensitivity=body.sensitivity,
            identifiers=body.identifiers,
            dual_approval=body.dual_approval,
            destinations=body.destinations,
            note=body.note,
        ),
        confirm_expansion=body.confirm_expansion,
    )
    return _ok(db, _policy_out(row))


@router.post("/policy/{version}/approve")
def approve_policy(
    version: int, principal: Principal = require(Action.PROCESSING_MANAGE), db: Session = Depends(get_db)
) -> dict[str, Any] | None:
    try:
        row = admin.approve_policy(db, principal.person_id, version)
    except admin.AdminError as exc:
        if exc.code == "policy_stale":
            db.commit()  # keep the stale marking and its audit event
        raise
    return _ok(db, _policy_out(row))


@router.post("/policy/{version}/reject")
def reject_policy(
    version: int, principal: Principal = require(Action.PROCESSING_RESTRICT), db: Session = Depends(get_db)
) -> dict[str, Any] | None:
    return _ok(db, _policy_out(admin.reject_policy(db, principal.person_id, version)))


@router.post("/suspend")
def suspend(
    body: NoteIn, principal: Principal = require(Action.PROCESSING_RESTRICT), db: Session = Depends(get_db)
) -> dict[str, Any] | None:
    return _ok(db, _policy_out(admin.suspend(db, principal.person_id, body.note)))


@router.get("/destinations")
def list_destinations(
    principal: Principal = require(Action.PROCESSING_READ), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    return [_dest_out(d) for d in db.scalars(select(AIDestination).order_by(AIDestination.name))]


@router.post("/destinations", status_code=201)
def create_destination(
    body: DestinationIn,
    principal: Principal = require(Action.PROCESSING_DESTINATION_MANAGE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    d = admin.save_destination(db, principal.person_id, destination_id=None, **body.model_dump())
    return _ok(db, _dest_out(d))


@router.put("/destinations/{destination_id}")
def update_destination(
    destination_id: uuid.UUID,
    body: DestinationIn,
    principal: Principal = require(Action.PROCESSING_DESTINATION_MANAGE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    d = admin.save_destination(db, principal.person_id, destination_id=destination_id, **body.model_dump())
    return _ok(db, _dest_out(d))


@router.get("/sources")
def list_sources(
    principal: Principal = require(Action.PROCESSING_READ), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(ProcessingSourceAuthorization)
        .order_by(ProcessingSourceAuthorization.created_at.desc())
        .limit(500)
    )
    return [
        {
            "subject_kind": r.subject_kind,
            "subject_id": r.subject_id,
            "status": r.status,
            "workloads": r.workloads,
            "reason": r.reason,
            "created_by": r.created_by,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/sources", status_code=201)
def authorize_source(
    body: SourceIn, principal: Principal = require(Action.PROCESSING_MANAGE), db: Session = Depends(get_db)
) -> dict[str, Any]:
    r = admin.authorize_source(
        db,
        principal.person_id,
        body.subject_kind,
        body.subject_id,
        body.workloads,
        body.reason,
        confirm=body.confirm,
    )
    return _ok(db, {"id": r.id, "status": r.status, "workloads": r.workloads})


@router.post("/sources/revoke", status_code=201)
def revoke_source(
    body: SourceRevokeIn,
    principal: Principal = require(Action.PROCESSING_RESTRICT),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    r = admin.revoke_source(db, principal.person_id, body.subject_kind, body.subject_id, body.reason)
    return _ok(db, {"id": r.id, "status": r.status})


@router.post("/records", status_code=201)
def authorize_record(
    body: RecordIn, principal: Principal = require(Action.PROCESSING_MANAGE), db: Session = Depends(get_db)
) -> dict[str, Any]:
    r = admin.authorize_record(
        db, principal.person_id, body.subject_kind, body.subject_id, confirm=body.confirm
    )
    return _ok(db, {"id": r.id, "status": r.status, "content_digest": r.content_digest})


@router.post("/records/revoke", status_code=201)
def revoke_record(
    body: RecordIn, principal: Principal = require(Action.PROCESSING_RESTRICT), db: Session = Depends(get_db)
) -> dict[str, Any]:
    r = admin.revoke_record(db, principal.person_id, body.subject_kind, body.subject_id)
    return _ok(db, {"id": r.id, "status": r.status})


@router.post("/holds", status_code=201)
def place_hold(
    body: HoldIn, principal: Principal = require(Action.PROCESSING_HOLD), db: Session = Depends(get_db)
) -> dict[str, Any]:
    r = admin.set_hold(db, principal.person_id, body.subject_kind, body.subject_id, True, body.reason)
    return _ok(db, {"id": r.id, "active": r.active})


@router.post("/holds/release", status_code=201)
def release_hold(
    body: HoldReleaseIn,
    principal: Principal = require(Action.PROCESSING_MANAGE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    r = admin.set_hold(
        db, principal.person_id, body.subject_kind, body.subject_id, False, body.reason, confirm=body.confirm
    )
    return _ok(db, {"id": r.id, "active": r.active})


@router.get("/holds")
def list_holds(
    principal: Principal = require(Action.PROCESSING_READ), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    rows = db.scalars(select(ProcessingHold).order_by(ProcessingHold.created_at.desc()).limit(500))
    return [
        {
            "subject_kind": r.subject_kind,
            "subject_id": r.subject_id,
            "active": r.active,
            "reason": r.reason,
            "created_by": r.created_by,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.get("/decisions")
def list_decisions(
    principal: Principal = require(Action.PROCESSING_READ),
    db: Session = Depends(get_db),
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    since: datetime | None = None,
) -> list[dict[str, Any]]:
    q = select(ProcessingDecision).order_by(ProcessingDecision.decided_at.desc()).limit(limit)
    if since is not None:
        q = q.where(ProcessingDecision.decided_at >= since)
    return [
        {
            "id": d.id,
            "decided_at": d.decided_at,
            "workload": d.workload,
            "destination_id": d.destination_id,
            "policy_version": d.policy_version,
            "outcome": d.outcome,
            "reasons": d.reasons,
            "items": [_redact(i, principal) for i in d.items],
            "caller_ref": d.caller_ref,
            "attempt": d.attempt,
        }
        for d in db.scalars(q)
    ]


# --- M5: provider status, bulk authorization ---------------------------------------------------------


class BulkKnowledgeIn(_In):
    confirm: bool = False


class BulkSourcesIn(_In):
    subject_kind: Literal["import_batch", "questionnaire"]
    workloads: list[str] | None = None
    confirm: bool = False


@router.get("/ai-status")
def ai_status(
    request: Request, principal: Principal = require(Action.PROCESSING_READ), db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Provider configuration and readiness. A configured credential is reported as a boolean only; its
    value, length or any part of it is never returned."""
    from sqp.ai import budget, pricing
    from sqp.ai.readiness import readiness
    from sqp.processing import credentials
    from sqp.processing.eligibility import Workload

    settings = request.app.state.settings
    policy = current_policy(db)
    out = []
    for d in db.scalars(select(AIDestination).order_by(AIDestination.created_at)):
        grant: dict[str, Any] = ((policy.destinations or {}).get(str(d.id)) if policy else None) or {}
        out.append(
            {
                "id": str(d.id),
                "name": d.name,
                "provider": d.provider,
                "model": d.model,
                "status": d.status,
                "credential_ref": d.credential_ref,
                "credential_configured": credentials.configured(d.credential_ref),
                "authorized_workloads": list(grant.get("workloads", []))
                if grant and str(grant.get("config_digest")) == d.config_digest
                else [],
                "authorization_lapsed": bool(grant) and str(grant.get("config_digest")) != d.config_digest,
                "price_known": pricing.price(d.model) is not None,
                "generation_blocking": readiness(db, settings, d, Workload.GENERATION),
            }
        )
    return {
        "destinations": out,
        "policy": {"version": policy.version, "mode": policy.mode} if policy else None,
        "usage": budget.summary(db, settings).as_dict(),
        "stale_reservations": budget.stale_reservations(db),
        "settings": budget.ai_settings(db).model_dump(),
        "selectable_models": list(pricing.SELECTABLE_MODELS)
        + (["deterministic-v1"] if settings.ai_deterministic_provider else []),
        "providers": ["anthropic"] + (["deterministic"] if settings.ai_deterministic_provider else []),
        "credential_refs": ["env:ANTHROPIC_API_KEY", "env:SQP_AI_KEY_<NAME>"],
        "prices": {
            m: {"input_per_mtok": p.input_per_mtok, "output_per_mtok": p.output_per_mtok}
            for m, p in pricing.PRICES.items()
            if m in pricing.SELECTABLE_MODELS
        },
    }


@router.get("/usage")
def usage_ledger(
    principal: Principal = require(Action.PROCESSING_READ),
    db: Session = Depends(get_db),
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[dict[str, Any]]:
    from sqp.models import AIUsage

    rows = db.scalars(select(AIUsage).order_by(AIUsage.created_at.desc()).limit(limit))
    return [
        {
            "id": str(r.id),
            "created_at": r.created_at,
            "workload": r.workload,
            "provider": r.provider,
            "model": r.model,
            "status": r.status,
            "cost_basis": r.cost_basis,
            "estimated_usd": round(r.cost_micros / 1_000_000, 6),
            "reserved_usd": round(r.reserved_micros / 1_000_000, 6),
            "input_tokens": r.input_tokens,
            "output_tokens": r.output_tokens,
            "usage_reported": r.usage_reported,
            "error_code": r.error_code,
            "duration_ms": r.duration_ms,
            "decision_id": str(r.decision_id),
        }
        for r in rows
    ]


@router.post("/records/bulk-knowledge", status_code=201)
def authorize_knowledge_bulk(
    body: BulkKnowledgeIn,
    principal: Principal = require(Action.PROCESSING_MANAGE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return _ok(db, admin.authorize_approved_knowledge(db, principal.person_id, confirm=body.confirm))


@router.post("/sources/bulk", status_code=201)
def authorize_sources_bulk(
    body: BulkSourcesIn,
    principal: Principal = require(Action.PROCESSING_MANAGE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return _ok(
        db,
        admin.authorize_all_sources(
            db, principal.person_id, body.subject_kind, body.workloads, confirm=body.confirm
        ),
    )
