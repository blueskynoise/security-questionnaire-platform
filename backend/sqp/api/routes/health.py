from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from sqp.api.deps import get_db, public

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health", dependencies=[public("liveness and database reachability for orchestration")])
def health(db: Session = Depends(get_db)) -> dict[str, Any]:
    db.execute(text("select 1"))
    return {"status": "ok"}
