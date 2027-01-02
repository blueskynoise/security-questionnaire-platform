"""One search box for everything a person may open."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from sqp import search
from sqp.api.deps import get_db, require
from sqp.api.routes.questionnaires import _ctx
from sqp.core.authz import Action, Principal

router = APIRouter(prefix="/api/search", tags=["search"])


@router.get("")
def everything(
    request: Request,
    q: Annotated[str, Query(max_length=300)],
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
    # Anyone signed in may search. Each section checks its own right, and is left out without it.
    principal: Principal = require(Action.ME_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return search.everything(_ctx(request, db, principal), q, limit)
