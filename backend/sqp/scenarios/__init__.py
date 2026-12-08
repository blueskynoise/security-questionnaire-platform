"""M5 evaluation scenarios (synthetic SynthCo data only; see eval/m5/build_scenarios.py).

  A  an empty workspace; the person imports `scenario-a-synthco-history.zip` themselves.
  B  unseen live questionnaires (`scenario-b-*.csv`), imported into A or C.
  C  a mature workspace: synthetic scopes and SME people, the scenario A collection queued as a historical
     import, and ~150 knowledge items (most approved; some drafts, suspended and overdue for review).

Every operation here refuses to run outside a demo deployment. Reset additionally requires
SQP_ALLOW_SCENARIO_RESET=true and an explicit confirmation, because it erases the whole database.
External AI processing is never authorized by a seed: the evaluator does that in the interface.
"""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from importlib import resources
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from sqp.config import Environment, Settings
from sqp.core.authz import Principal, Role
from sqp.models import KnowledgeItem, Person, ScopeEntity, Workspace
from sqp.models._types import utcnow

FILES = {
    "scenario-a-synthco-history.zip": "application/zip",
    "scenario-b-northwind-vendor-review.csv": "text/csv",
    "scenario-b-tamarind-supplier-assessment.csv": "text/csv",
    "scenario-b-categories.json": "application/json",
}

DISCLOSURE_NDA = {"nda": "any_customer_with_nda"}
# Deterministic variety for scenario C, by position in knowledge-c.json.
DRAFT_EVERY, SUSPEND_EVERY, OVERDUE_EVERY = 29, 37, 11


class ScenarioRefused(Exception):
    pass


def read_file(name: str) -> bytes:
    if name not in FILES and name != "knowledge-c.json":
        raise KeyError(name)
    return resources.files("sqp.scenarios").joinpath("data", name).read_bytes()


def require_demo(settings: Settings) -> None:
    if settings.environment is not Environment.DEMO:
        raise ScenarioRefused(
            "Evaluation scenarios run only in a demo deployment (SQP_ENVIRONMENT=demo), "
            "so they can never mix with real data."
        )


def reset(db: Session, settings: Settings, *, allow: bool, confirmed: bool) -> None:
    """Erase everything: drop the application schema. Migrations then recreate an empty database, and
    first-run setup (with the setup token) creates a new workspace."""
    require_demo(settings)
    if not allow:
        raise ScenarioRefused("Set SQP_ALLOW_SCENARIO_RESET=true on this deployment to allow a reset.")
    if not confirmed:
        raise ScenarioRefused("Pass --yes-erase-everything to confirm that every record will be deleted.")
    ws = db.scalar(select(Workspace))
    if ws is not None and ws.environment != Environment.DEMO.value:
        raise ScenarioRefused("This database belongs to a production workspace; refusing to erase it.")
    db.execute(text("drop schema public cascade"))
    db.execute(text("create schema public"))
    db.commit()


def _admin(db: Session) -> Principal:
    person = db.scalar(
        select(Person)
        .where(Person.roles.contains([Role.ADMIN.value]), Person.login_enabled.is_(True))
        .order_by(Person.created_at)
        .limit(1)
    )
    if person is None:
        raise ScenarioRefused("Run first-run setup before seeding: an administrator is needed.")
    # The seed curates on the administrator's behalf with an in-memory principal. The person's stored
    # grants are never changed (granting access is an audited, deliberate act in Settings → People).
    return Principal(
        person_id=person.id,
        display_name=person.display_name,
        roles=frozenset(Role(r) for r in person.roles),
        curation_access=True,
        processing_access=person.processing_access,
        # The seed is a maintenance operation that writes restricted statements too; the person's own
        # access is not changed.
        restricted_access=True,
    )


def seed_c(db: Session, settings: Settings) -> dict[str, Any]:
    """Scenario C on top of a freshly set-up demo workspace. Idempotent enough to refuse a second run."""
    from sqp.history import ingest
    from sqp.knowledge import service as K
    from sqp.questionnaires.common import Ctx

    require_demo(settings)
    ws = db.scalar(select(Workspace))
    if ws is None:
        raise ScenarioRefused("Run first-run setup before seeding.")
    if ws.environment != Environment.DEMO.value:
        raise ScenarioRefused("This is not a demo workspace.")
    if db.scalar(select(KnowledgeItem.id).limit(1)) is not None:
        raise ScenarioRefused("The workspace already has knowledge; reset it first for a clean scenario C.")
    principal = _admin(db)
    ctx = Ctx.build(db, principal, settings)
    scopes = {s.name: s.id for s in db.scalars(select(ScopeEntity))}

    batch = ingest.create_batch(ctx, "Scenario A collection (synthetic SynthCo history)")
    zip_name = "scenario-a-synthco-history.zip"
    doc = ingest.add_file(ctx, uuid.UUID(batch["id"]), read_file(zip_name), zip_name)

    entries: list[dict[str, Any]] = json.loads(read_file("knowledge-c.json"))
    counts = {"approved": 0, "draft": 0, "suspended": 0, "overdue": 0}
    overdue: list[uuid.UUID] = []
    for n, e in enumerate(entries, start=1):
        disclosure = str(e["disclosure"])
        scope_ids = [scopes[s] for s in e.get("scopes", []) if s in scopes]
        applicability = str(e["applicability"])
        if applicability == "scoped" and not scope_ids:
            applicability = "general"
        inp = K.RevisionInput(
            statement=str(e["statement"]),
            assertion_kind=str(e.get("assertion_kind") or "") or None,
            applicability=applicability,
            scope_ids=scope_ids,
            customer_refs=list(e.get("customer_refs", [])),
            disclosure=disclosure,
            nda_authorization=DISCLOSURE_NDA.get(disclosure, "unknown"),
            limitations=e.get("limitations"),
        )
        item = K.create(
            ctx,
            inp,
            origin="manual",
            maintenance="maintained" if n % 3 == 0 else "on_demand",
            owner_id=principal.person_id,
            topic=str(e["topic"]).replace("_", " "),
        )
        if n % DRAFT_EVERY == 0:
            counts["draft"] += 1
            continue
        assert item.latest_revision_id is not None
        for kind in ("accuracy", "disclosure"):
            K.decide(ctx, item.id, item.latest_revision_id, kind, "approved")
        counts["approved"] += 1
        if n % SUSPEND_EVERY == 0:
            K.suspend(ctx, item.id, "Scenario C: suspended pending SME confirmation (synthetic).")
            counts["suspended"] += 1
        elif n % OVERDUE_EVERY == 0:
            overdue.append(item.id)
    if overdue:
        # Last verified long ago, so freshness shows them as overdue for review (an evaluation fixture).
        for item in db.scalars(select(KnowledgeItem).where(KnowledgeItem.id.in_(overdue))):
            item.last_verified_at = utcnow() - timedelta(days=500)
        counts["overdue"] = len(overdue)
    db.commit()
    return {"import_batch": batch["display_id"], "import_document": doc["id"], "knowledge": counts}
