"""M5 API: AI-assisted drafting inside the questionnaire workspace (docs/14-answer-generation.md).

Nothing here approves or submits an answer. Starting a run queues work for the worker; every provider
request is decided by the D27 boundary and limited by the usage ledger at the time it is made.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.ai import budget
from sqp.ai.readiness import assess, readiness
from sqp.api.deps import get_db, require
from sqp.config import Settings
from sqp.core.authz import Action, Principal, can
from sqp.generation import metrics, runs
from sqp.knowledge import retrieval
from sqp.models import AIDestination, GenerationRun, Questionnaire
from sqp.processing.eligibility import Workload
from sqp.questionnaires.common import Ctx, not_found

router = APIRouter(prefix="/api/generation", tags=["generation"])


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunIn(_In):
    questionnaire_id: uuid.UUID
    scope: Literal["one", "selected", "unresolved"]
    question_ids: list[uuid.UUID] | None = Field(default=None, max_length=2000)
    destination_id: uuid.UUID


class ApplyIn(_In):
    base_version_id: uuid.UUID | None


def _ctx(request: Request, db: Session, principal: Principal) -> Ctx:
    settings: Settings = request.app.state.settings
    return Ctx.build(db, principal, settings)


def _live(db: Session, questionnaire_id: uuid.UUID) -> Questionnaire:
    qn = db.get(Questionnaire, questionnaire_id)
    if qn is None or qn.origin != "live":
        raise not_found("Questionnaire")
    return qn


@router.get("/status/{questionnaire_id}")
def status(
    questionnaire_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.QUESTIONNAIRE_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """What the workspace needs to offer drafting: destinations with plain blocking reasons, the active
    run, and spending against the limit (estimates)."""
    _live(db, questionnaire_id)
    settings: Settings = request.app.state.settings
    dests = []
    for d in db.scalars(select(AIDestination).where(AIDestination.status == "enabled")):
        blocking = readiness(db, settings, d, Workload.GENERATION)
        dests.append(
            {
                "id": str(d.id),
                "name": d.name,
                "provider": d.provider,
                "model": d.model,
                "ready": not blocking,
                "blocking": blocking,
            }
        )
    active = db.scalar(
        select(GenerationRun)
        .where(GenerationRun.questionnaire_id == questionnaire_id)
        .order_by(GenerationRun.created_at.desc())
        .limit(1)
    )
    usage = budget.summary(db, settings)
    return {
        "can_generate": can(principal, Action.AI_GENERATE),
        "can_fix": can(principal, Action.PROCESSING_MANAGE),
        "readiness": assess(db, settings, Workload.GENERATION, questionnaire_id),
        "destinations": dests,
        "default_destination_id": next((d["id"] for d in dests if d["ready"]), None),
        "latest_run": runs.run_out(active, interrupted=runs.is_stale(db, active)) if active else None,
        "usage": {
            "month_estimated_usd": usage.as_dict()["month_estimated_usd"],
            "monthly_limit_usd": usage.as_dict()["monthly_limit_usd"],
        },
    }


@router.post("/runs", status_code=201)
def start_run(
    body: RunIn,
    request: Request,
    principal: Principal = require(Action.AI_GENERATE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    run = runs.start(
        _ctx(request, db, principal),
        request.app.state.settings,
        body.questionnaire_id,
        scope=body.scope,
        question_ids=body.question_ids,
        destination_id=body.destination_id,
    )
    db.commit()
    return runs.run_out(run)


@router.get("/runs/{run_id}")
def get_run(
    run_id: uuid.UUID,
    principal: Principal = require(Action.QUESTIONNAIRE_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    run = db.get(GenerationRun, run_id)
    if run is None:
        raise not_found("Generation run")
    _live(db, run.questionnaire_id)
    return runs.run_out(run, interrupted=runs.is_stale(db, run))


@router.post("/runs/{run_id}/cancel")
def cancel_run(
    run_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.AI_GENERATE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    run = runs.cancel(_ctx(request, db, principal), run_id)
    db.commit()
    return runs.run_out(run)


@router.get("/questionnaires/{questionnaire_id}/results")
def results(
    questionnaire_id: uuid.UUID,
    principal: Principal = require(Action.QUESTIONNAIRE_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The latest generation result per question, with the cited statements as they stand *now* for
    this questionnaire (a statement that stopped being eligible is shown as such, without its text)."""
    _live(db, questionnaire_id)
    rows = runs.latest_results(db, questionnaire_id)
    cited = list(
        dict.fromkeys(r for res in rows for r in [*(res.cited_revision_ids or []), *runs.closest_ids(res)])
    )
    statements: dict[uuid.UUID, dict[str, Any]] = {}
    if cited:
        try:
            checked = retrieval.recheck(db, principal, questionnaire_id, cited)
        except retrieval.RetrievalDenied:
            checked = {}
        for rid, res in checked.items():
            if isinstance(res, retrieval.EligibleStatement):
                statements[rid] = {
                    "revision_id": str(rid),
                    "item_id": str(res.item_id),
                    "display_id": res.display_id,
                    "rev": res.rev,
                    "statement": res.statement,
                    "limitations": res.limitations,
                    "eligible": True,
                    "labels": [],
                }
            else:
                statements[rid] = {
                    "revision_id": str(rid),
                    "eligible": False,
                    "labels": res.labels,
                }
    return {
        "results": [runs.result_out(r, statements) for r in rows],
        "pending": [str(i) for i in runs.pending_questions(db, questionnaire_id)],
    }


@router.post("/results/{result_id}/apply")
def apply(
    result_id: uuid.UUID,
    body: ApplyIn,
    request: Request,
    principal: Principal = require(Action.AI_GENERATE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    out = runs.apply_suggestion(_ctx(request, db, principal), result_id, body.base_version_id)
    db.commit()
    return out


@router.post("/results/{result_id}/dismiss", status_code=204)
def dismiss(
    result_id: uuid.UUID,
    request: Request,
    principal: Principal = require(Action.AI_GENERATE),
    db: Session = Depends(get_db),
) -> None:
    runs.dismiss_suggestion(_ctx(request, db, principal), result_id)
    db.commit()


@router.get("/metrics")
def generation_metrics(
    questionnaire_id: uuid.UUID | None = None,
    principal: Principal = require(Action.QUESTIONNAIRE_READ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if questionnaire_id is not None:
        _live(db, questionnaire_id)
    return metrics.compute(db, questionnaire_id)
