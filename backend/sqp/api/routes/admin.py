"""Workspace settings, audit log and job status."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from sqp.api.deps import get_db, require
from sqp.api.errors import ApiError, not_found
from sqp.api.schemas import EventOut
from sqp.config import Settings
from sqp.core.authz import Action, Principal
from sqp.core.events import record_event
from sqp.core.workspace_settings import WorkspaceSettings
from sqp.ids import uuid7
from sqp.models import Event, Workspace

router = APIRouter(prefix="/api", tags=["admin"])


def _merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def _changed_paths(before: dict[str, Any], after: dict[str, Any], prefix: str = "") -> list[str]:
    paths: list[str] = []
    for key in sorted(set(before) | set(after)):
        b, a = before.get(key), after.get(key)
        if isinstance(b, dict) and isinstance(a, dict):
            paths.extend(_changed_paths(b, a, f"{prefix}{key}."))
        elif b != a:
            paths.append(prefix + key)
    return paths


def _check_ai_limits(settings: Settings, before: dict[str, Any], after: dict[str, Any]) -> None:
    """A limit the deployment would not honour is refused, never accepted and then silently capped."""
    ceiling = settings.ai_spend_ceiling_usd
    for key, name in (("monthly_limit_usd", "monthly"), ("daily_limit_usd", "daily")):
        value = after[key]
        if value is not None and value > ceiling and value != before[key]:
            raise ApiError(
                422,
                "above_deployment_limit",
                f"This deployment allows at most ${ceiling:,.2f} a month, so a {name} limit of ${value:,.2f} "
                "would have no effect. Enter a lower amount, or leave it empty. To allow more, raise "
                "SQP_AI_SPEND_CEILING_USD in the hosting platform.",
            )


@router.get("/settings")
def get_workspace_settings(
    principal: Principal = require(Action.SETTINGS_READ), db: Session = Depends(get_db)
) -> dict[str, Any]:
    ws = db.get(Workspace, 1)
    if ws is None:
        raise not_found("Workspace")
    current = WorkspaceSettings.model_validate(ws.settings or {})
    return {"name": ws.name, "environment": ws.environment, "settings": current.model_dump(mode="json")}


@router.patch("/settings")
def patch_workspace_settings(
    request: Request,
    patch: dict[str, Any] = Body(...),
    principal: Principal = require(Action.SETTINGS_MANAGE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ws = db.get(Workspace, 1, with_for_update=True)
    if ws is None:
        raise not_found("Workspace")
    name = patch.pop("name", None)
    if name is not None and (not isinstance(name, str) or not name.strip() or len(name) > 200):
        raise ApiError(422, "validation_error", "Workspace name must be 1–200 characters.")
    if "environment" in patch:
        raise ApiError(422, "environment_immutable", "The workspace environment cannot be changed.")
    before = WorkspaceSettings.model_validate(ws.settings or {}).model_dump(mode="json")
    try:
        merged = WorkspaceSettings.model_validate(_merge(before, patch.get("settings", {})))
    except ValidationError as exc:
        raise ApiError(
            422,
            "validation_error",
            "The settings are not valid.",
            [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()],
        ) from exc
    _check_ai_limits(request.app.state.settings, before["ai"], merged.ai.model_dump())
    unknown = set(patch) - {"settings"}
    if unknown:
        raise ApiError(422, "validation_error", f"Unknown fields: {sorted(unknown)}")
    after = merged.model_dump(mode="json")
    paths = _changed_paths(before, after)
    if name is not None and name.strip() != ws.name:
        ws.name = name.strip()
        paths.append("name")
    ws.settings = merged.stored()
    if paths:
        record_event(
            db,
            type="settings.changed",
            category="audit",
            subject_type="workspace",
            subject_id=1,
            idempotency_key=f"settings.changed:{uuid7()}",
            actor_type="user",
            actor_id=principal.person_id,
            payload={"paths": paths},
        )
    db.commit()
    return {"name": ws.name, "environment": ws.environment, "settings": after}


@router.get("/audit/events")
def list_events(
    principal: Principal = require(Action.AUDIT_READ),
    db: Session = Depends(get_db),
    category: str | None = Query(None, pattern="^(operational|audit)$"),
    type: str | None = Query(None, max_length=100),
    before: uuid.UUID | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    stmt = select(Event).order_by(Event.id.desc()).limit(limit)
    if category:
        stmt = stmt.where(Event.category == category)
    if type:
        stmt = stmt.where(Event.type == type)
    if before:
        stmt = stmt.where(Event.id < before)
    rows = [EventOut.model_validate(e) for e in db.scalars(stmt)]
    return {"items": rows, "next_before": str(rows[-1].id) if len(rows) == limit else None}


@router.get("/jobs/summary")
def jobs_summary(
    principal: Principal = require(Action.JOBS_READ), db: Session = Depends(get_db)
) -> dict[str, Any]:
    rows = db.execute(
        text("select queue_name, status::text, count(*) from procrastinate_jobs group by 1, 2 order by 1, 2")
    ).all()
    by_queue: dict[str, dict[str, int]] = {}
    for queue, status, count in rows:
        by_queue.setdefault(queue, {})[status] = count
    return {"queues": by_queue}
