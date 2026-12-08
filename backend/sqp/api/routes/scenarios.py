"""Download the synthetic evaluation files (demo deployments only; 404 elsewhere)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response

from sqp import scenarios
from sqp.api.deps import require
from sqp.config import Environment, Settings
from sqp.core.authz import Action, Principal
from sqp.questionnaires.common import not_found

router = APIRouter(prefix="/api/scenarios", tags=["scenarios"])


def _demo(request: Request) -> None:
    settings: Settings = request.app.state.settings
    if settings.environment is not Environment.DEMO:
        raise not_found("Scenario files")


@router.get("")
def list_files(
    request: Request, principal: Principal = require(Action.SETTINGS_READ)
) -> list[dict[str, Any]]:
    _demo(request)
    return [
        {"name": n, "media_type": t, "size": len(scenarios.read_file(n))} for n, t in scenarios.FILES.items()
    ]


@router.get("/files/{name}")
def download(name: str, request: Request, principal: Principal = require(Action.SETTINGS_READ)) -> Response:
    _demo(request)
    if name not in scenarios.FILES:
        raise not_found("Scenario file")
    return Response(
        scenarios.read_file(name),
        media_type=scenarios.FILES[name],
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
