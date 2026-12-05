from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sqp.api.deps import get_db, require
from sqp.api.errors import ApiError, not_found
from sqp.api.idempotency import run_idempotent
from sqp.api.schemas import ScopeCreateIn, ScopeOut, ScopeUpdateIn
from sqp.core.authz import Action, Principal
from sqp.core.events import record_event
from sqp.ids import uuid7
from sqp.models import ScopeEntity
from sqp.models._types import utcnow

router = APIRouter(prefix="/api/scopes", tags=["scopes"])


def _check_parent(db: Session, scope_id: uuid.UUID | None, parent_id: uuid.UUID | None) -> None:
    seen: set[uuid.UUID] = set()
    current = parent_id
    while current is not None:
        if current == scope_id or current in seen:
            raise ApiError(422, "scope_cycle", "A scope cannot be its own ancestor.")
        seen.add(current)
        parent = db.get(ScopeEntity, current)
        if parent is None:
            raise ApiError(422, "parent_not_found", "The parent scope does not exist.")
        current = parent.parent_id


@router.get("")
def list_scopes(
    principal: Principal = require(Action.SCOPES_READ), db: Session = Depends(get_db)
) -> list[ScopeOut]:
    rows = db.scalars(select(ScopeEntity).order_by(ScopeEntity.kind, ScopeEntity.name))
    return [ScopeOut.model_validate(s) for s in rows]


@router.post("", status_code=201)
def create_scope(
    body: ScopeCreateIn,
    request: Request,
    principal: Principal = require(Action.SCOPES_MANAGE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    def handler() -> tuple[int, ScopeOut]:
        _check_parent(db, None, body.parent_id)
        scope = ScopeEntity(kind=body.kind, name=body.name.strip(), parent_id=body.parent_id)
        db.add(scope)
        try:
            db.flush()
        except IntegrityError as exc:
            raise ApiError(409, "scope_conflict", "A scope of that kind and name already exists.") from exc
        record_event(
            db,
            type="scope.created",
            subject_type="scope",
            subject_id=scope.id,
            idempotency_key=f"scope.created:{scope.id}",
            actor_type="user",
            actor_id=principal.person_id,
            payload={"kind": scope.kind},
        )
        return 201, ScopeOut.model_validate(scope)

    return run_idempotent(request, db, principal, body.model_dump(mode="json"), handler)


@router.patch("/{scope_id}")
def update_scope(
    scope_id: uuid.UUID,
    body: ScopeUpdateIn,
    principal: Principal = require(Action.SCOPES_MANAGE),
    db: Session = Depends(get_db),
) -> ScopeOut:
    scope = db.get(ScopeEntity, scope_id, with_for_update=True)
    if scope is None:
        raise not_found("Scope")
    fields = body.model_fields_set
    if "name" in fields and body.name:
        scope.name = body.name.strip()
    if "parent_id" in fields:
        _check_parent(db, scope.id, body.parent_id)
        scope.parent_id = body.parent_id
    if "status" in fields and body.status:
        scope.status = body.status
    scope.updated_at = utcnow()
    try:
        db.flush()
    except IntegrityError as exc:
        raise ApiError(409, "scope_conflict", "A scope of that kind and name already exists.") from exc
    record_event(
        db,
        type="scope.updated",
        subject_type="scope",
        subject_id=scope.id,
        idempotency_key=f"scope.updated:{scope.id}:{uuid7()}",
        actor_type="user",
        actor_id=principal.person_id,
        payload={"fields": sorted(fields)},
    )
    db.commit()
    return ScopeOut.model_validate(scope)
