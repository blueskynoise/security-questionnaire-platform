"""Reading knowledge: list and search, item detail, related items and potential conflicts, export.

Visibility is applied before matching, counting and paging: a `restricted` statement (latest or approved
revision) is invisible without the restricted-access grant. Provenance pointing at historical material is
shown only to people with the curation grant (and restricted sources only with restricted access);
everyone else sees that a source exists, not what it says or which record it is.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any

import yaml
from sqlalchemy import and_, case, func, literal, or_, select
from sqlalchemy.orm import Session, aliased

from sqp.core.search_terms import parse
from sqp.knowledge import service
from sqp.knowledge.eligibility import (
    LABELS,
    FreshnessPolicy,
    QuestionnaireFacts,
    Reason,
    can_view,
    evaluate,
)
from sqp.models import (
    AnswerCitation,
    AnswerVersion,
    ClusterConflict,
    DisclosureGrant,
    KnowledgeApproval,
    KnowledgeItem,
    KnowledgeRelation,
    KnowledgeRevision,
    KnowledgeSource,
    Person,
    Proposal,
    Question,
    Questionnaire,
    ReverificationFlag,
    ScopeEntity,
)
from sqp.models._types import utcnow
from sqp.normalization.features import extract, token_set
from sqp.questionnaires.common import Ctx, ServiceError

FRESHNESS_FILTERS = ("current", "due_soon", "stale", "never_verified")
# Reasons that depend on the questionnaire, not on the item: reported as conditions, not blockers.
QUESTIONNAIRE_DEPENDENT = frozenset(
    {
        Reason.NDA_REQUIRED,
        Reason.NDA_CUSTOMER_NOT_AUTHORIZED,
        Reason.NDA_GRANT_REQUIRED,
        Reason.RESTRICTION_GRANT_REQUIRED,
        Reason.CUSTOMER_UNKNOWN,
        Reason.CUSTOMER_MISMATCH,
        Reason.QUESTIONNAIRE_SCOPE_UNKNOWN,
        Reason.SCOPE_MISMATCH,
    }
)
CONDITION_LABELS = {
    Reason.NDA_REQUIRED: "Needs an NDA in place",
    Reason.NDA_CUSTOMER_NOT_AUTHORIZED: "Listed customers only",
    Reason.NDA_GRANT_REQUIRED: "Needs permission per questionnaire",
    Reason.RESTRICTION_GRANT_REQUIRED: "Needs permission per questionnaire",
    Reason.CUSTOMER_UNKNOWN: "One customer only",
    Reason.CUSTOMER_MISMATCH: "One customer only",
    Reason.QUESTIONNAIRE_SCOPE_UNKNOWN: "Matching scope only",
    Reason.SCOPE_MISMATCH: "Matching scope only",
}


# --------------------------------------------------------------------------------------------- helpers


def _people(db: Session, ids: Sequence[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = db.execute(select(Person.id, Person.display_name).where(Person.id.in_(wanted))).tuples().all()
    return dict(rows)


def _scope_names(db: Session, revs: Sequence[KnowledgeRevision]) -> dict[uuid.UUID, str]:
    ids = {s for r in revs for s in r.scope_ids or []}
    if not ids:
        return {}
    rows = db.execute(select(ScopeEntity.id, ScopeEntity.name).where(ScopeEntity.id.in_(ids))).tuples().all()
    return dict(rows)


def _interval_days(fresh: FreshnessPolicy) -> Any:
    return func.coalesce(
        KnowledgeItem.review_interval_days,
        case(
            (KnowledgeItem.maintenance == "maintained", literal(fresh.maintained_days)),
            else_=literal(fresh.on_demand_days),
        ),
    )


def _due_expr(fresh: FreshnessPolicy) -> Any:
    return KnowledgeItem.last_verified_at + func.make_interval(0, 0, 0, _interval_days(fresh))


def rev_out(rev: KnowledgeRevision, scopes: dict[uuid.UUID, str]) -> dict[str, Any]:
    return {
        "id": str(rev.id),
        "rev": rev.rev,
        "statement": rev.statement,
        "assertion_kind": rev.assertion_kind,
        "applicability": rev.applicability,
        "scopes": [{"id": str(s), "name": scopes.get(s, "Unknown scope")} for s in rev.scope_ids or []],
        "customer_refs": list(rev.customer_refs or []),
        "disclosure": rev.disclosure,
        "nda_authorization": rev.nda_authorization,
        "nda_customer_refs": list(rev.nda_customer_refs or []),
        "disclosure_restrictions": rev.disclosure_restrictions,
        "limitations": rev.limitations,
        "change_reason": rev.change_reason,
        "author_id": str(rev.author_id) if rev.author_id else None,
        "created_at": rev.created_at.isoformat(),
    }


def readiness(
    db: Session,
    item: KnowledgeItem,
    rev: KnowledgeRevision | None,
    appr: dict[str, frozenset[str]] | None,
    flags: int,
    now: datetime,
) -> dict[str, Any]:
    """What stands between an item and external use, independent of any one questionnaire."""
    fresh, approval_policy = service.policies(db)
    if rev is None:
        return {"ready": False, "blockers": ["not_approved"], "labels": ["Not approved"], "conditions": []}
    facts = service.revision_facts(rev, appr)
    result = evaluate(
        facts,
        service.item_facts(db, item, rev, flags),
        QuestionnaireFacts(customer_key=None),
        now,
        fresh,
        approval_policy,
    )
    blockers = [r for r in result.reasons if r not in QUESTIONNAIRE_DEPENDENT]
    conditions = sorted({CONDITION_LABELS[r] for r in result.reasons if r in QUESTIONNAIRE_DEPENDENT})
    return {
        "ready": not blockers,
        "blockers": [r.value for r in blockers],
        "labels": [LABELS[r] for r in blockers],
        "conditions": conditions,
    }


def _visibility_filter(ctx: Ctx) -> Any:
    """Items whose latest and approved revisions are both viewable."""
    if ctx.principal.restricted_access:
        return literal(True)
    latest = aliased(KnowledgeRevision)
    approved = aliased(KnowledgeRevision)
    hidden = (
        select(KnowledgeItem.id)
        .outerjoin(latest, latest.id == KnowledgeItem.latest_revision_id)
        .outerjoin(approved, approved.id == KnowledgeItem.approved_revision_id)
        .where(or_(latest.disclosure == "restricted", approved.disclosure == "restricted"))
    )
    return KnowledgeItem.id.not_in(hidden)


# --------------------------------------------------------------------------------------------- list


def list_items(
    ctx: Ctx,
    *,
    q: str = "",
    status: Sequence[str] = (),
    disclosure: Sequence[str] = (),
    freshness: str | None = None,
    maintenance: str | None = None,
    owner: str | None = None,  # person id, "me" or "none"
    topic: str | None = None,
    pending_revision: bool = False,
    awaiting_approval: bool = False,  # a draft, or a change to an approved statement
    flagged: bool = False,  # somebody asked for it to be checked again
    contradicting: bool = False,  # approved, and kept out of answers by another approved statement
    sort: str = "updated",
    limit: int = 50,
    offset: int = 0,
    closest: bool = False,  # any of the words will do; the best matches come first
) -> dict[str, Any]:
    db = ctx.db
    fresh, _ = service.policies(db)
    now = utcnow()
    latest = aliased(KnowledgeRevision)
    stmt = (
        select(KnowledgeItem, latest)
        .join(latest, latest.id == KnowledgeItem.latest_revision_id)
        .where(_visibility_filter(ctx))
    )
    if status:
        stmt = stmt.where(KnowledgeItem.status.in_(list(status)))
    else:
        stmt = stmt.where(KnowledgeItem.status != "archived")
    if disclosure:
        approved = aliased(KnowledgeRevision)
        stmt = stmt.outerjoin(approved, approved.id == KnowledgeItem.approved_revision_id).where(
            func.coalesce(approved.disclosure, latest.disclosure).in_(list(disclosure))
        )
    if maintenance:
        stmt = stmt.where(KnowledgeItem.maintenance == maintenance)
    if owner == "none":
        stmt = stmt.where(KnowledgeItem.owner_id.is_(None))
    elif owner == "me":
        stmt = stmt.where(KnowledgeItem.owner_id == ctx.principal.person_id)
    elif owner:
        try:
            stmt = stmt.where(KnowledgeItem.owner_id == uuid.UUID(owner))
        except ValueError as exc:
            raise ServiceError(422, "invalid_owner", "Unknown owner filter.") from exc
    if topic:
        stmt = stmt.where(func.lower(KnowledgeItem.topic) == topic.strip().lower())
    if pending_revision:
        stmt = stmt.where(
            KnowledgeItem.approved_revision_id.is_not(None),
            KnowledgeItem.latest_revision_id != KnowledgeItem.approved_revision_id,
        )
    if awaiting_approval:
        stmt = stmt.where(
            or_(
                KnowledgeItem.status == "draft",
                and_(
                    KnowledgeItem.approved_revision_id.is_not(None),
                    KnowledgeItem.latest_revision_id != KnowledgeItem.approved_revision_id,
                ),
            )
        )
    if flagged:
        stmt = stmt.where(
            KnowledgeItem.id.in_(
                select(ReverificationFlag.item_id).where(ReverificationFlag.resolved_at.is_(None))
            )
        )
    if contradicting:
        stmt = stmt.where(KnowledgeItem.id.in_(service.contradicting_items(db)))
    if freshness:
        due = _due_expr(fresh)
        if freshness == "never_verified":
            stmt = stmt.where(KnowledgeItem.last_verified_at.is_(None))
        elif freshness == "stale":
            stmt = stmt.where(due < now)  # same states as freshness_out: never verified is its own state
        elif freshness == "due_soon":
            stmt = stmt.where(due >= now, due < now + func.make_interval(0, 0, 0, 30))
        elif freshness == "current":
            stmt = stmt.where(due >= now)
        else:
            raise ServiceError(422, "invalid_freshness", "Unknown freshness filter.")
    rank = None
    text = q.strip()
    if text:
        if text.upper().startswith("KN-"):
            stmt = stmt.where(KnowledgeItem.display_id == text.upper())
        else:
            terms = parse(text)
            tsq = (
                func.websearch_to_tsquery("english", terms.literal)
                if terms.literal
                else func.to_tsquery("english", terms.some if closest else terms.every)
            )
            vec = func.to_tsvector("english", latest.statement + " " + func.coalesce(KnowledgeItem.topic, ""))
            stmt = stmt.where(or_(vec.op("@@")(tsq), latest.statement.ilike(f"%{text[:200]}%")))
            rank = func.ts_rank(vec, tsq)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order: list[Any]
    if rank is not None and sort == "relevance":
        order = [rank.desc(), KnowledgeItem.display_id]
    elif sort == "id":
        order = [KnowledgeItem.display_id]
    elif sort == "stale":
        order = [KnowledgeItem.last_verified_at.asc().nulls_first(), KnowledgeItem.display_id]
    else:
        order = [KnowledgeItem.updated_at.desc(), KnowledgeItem.display_id]
    rows = db.execute(stmt.order_by(*order).limit(limit).offset(offset)).all()
    items = [r[0] for r in rows]
    approved_revs = {
        r.id: r
        for r in db.scalars(
            select(KnowledgeRevision).where(
                KnowledgeRevision.id.in_([i.approved_revision_id for i in items if i.approved_revision_id])
            )
        )
    }
    appr = service.approvers(db, list({*[r[1].id for r in rows], *approved_revs}))
    flags = service.open_flag_counts(db, [i.id for i in items])
    owners = _people(db, [i.owner_id for i in items])
    uses = _use_counts(db, [i.id for i in items], days=90)
    out = []
    for item, rev in rows:
        current = approved_revs.get(item.approved_revision_id) if item.approved_revision_id else None
        shown = current or rev
        a = appr.get(rev.id, {})
        out.append(
            {
                "id": str(item.id),
                "display_id": item.display_id,
                "status": item.status,
                "statement": shown.statement,
                "pending_statement": rev.statement if current is not None and rev.id != current.id else None,
                "disclosure": shown.disclosure,
                "applicability": shown.applicability,
                "maintenance": item.maintenance,
                "topic": item.topic,
                "owner": {"id": str(item.owner_id), "name": owners.get(item.owner_id, "Unknown")}
                if item.owner_id
                else None,
                "approvals": {
                    "accuracy": bool(a.get("accuracy")),
                    "disclosure": bool(a.get("disclosure")),
                },
                "latest_revision_id": str(rev.id),
                "approved_revision_id": str(item.approved_revision_id) if item.approved_revision_id else None,
                "open_flags": flags.get(item.id, 0),
                "freshness": service.freshness_out(item, fresh, now),
                "readiness": readiness(
                    db, item, current, appr.get(current.id) if current else None, flags.get(item.id, 0), now
                ),
                "uses_90d": uses.get(item.id, 0),
                "version": item.version,
                "updated_at": item.updated_at.isoformat(),
            }
        )
    return {"items": out, "total": total, "limit": limit, "offset": offset}


def _use_counts(db: Session, item_ids: Sequence[uuid.UUID], days: int) -> dict[uuid.UUID, int]:
    """Uses = citations on approved live answers (knowledge.used semantics), within `days`."""
    if not item_ids:
        return {}
    since = utcnow() - timedelta(days=days)
    rows = db.execute(
        select(AnswerCitation.knowledge_item_id, func.count(func.distinct(AnswerCitation.answer_version_id)))
        .join(Question, Question.approved_answer_version_id == AnswerCitation.answer_version_id)
        .where(AnswerCitation.knowledge_item_id.in_(list(item_ids)), AnswerCitation.created_at >= since)
        .group_by(AnswerCitation.knowledge_item_id)
    ).all()
    return {r[0]: int(r[1]) for r in rows}


def summary(ctx: Ctx) -> dict[str, Any]:
    """Counts behind the Corpus facets. Every number is a count of rows the list can show."""
    db = ctx.db
    fresh, _ = service.policies(db)
    now = utcnow()
    base = select(KnowledgeItem).where(_visibility_filter(ctx))
    by_status = dict(
        db.execute(
            select(KnowledgeItem.status, func.count())
            .where(_visibility_filter(ctx))
            .group_by(KnowledgeItem.status)
        )
        .tuples()
        .all()
    )
    live = base.where(KnowledgeItem.status == "approved")
    due = _due_expr(fresh)
    stale = db.scalar(
        select(func.count()).select_from(
            live.where(or_(KnowledgeItem.last_verified_at.is_(None), due < now)).subquery()
        )
    )
    pending = db.scalar(
        select(func.count()).select_from(
            base.where(
                KnowledgeItem.approved_revision_id.is_not(None),
                KnowledgeItem.latest_revision_id != KnowledgeItem.approved_revision_id,
                KnowledgeItem.status != "archived",
            ).subquery()
        )
    )
    unowned_maintained = db.scalar(
        select(func.count()).select_from(
            live.where(KnowledgeItem.maintenance == "maintained", KnowledgeItem.owner_id.is_(None)).subquery()
        )
    )
    flagged = db.scalar(
        select(func.count(func.distinct(ReverificationFlag.item_id)))
        .join(KnowledgeItem, KnowledgeItem.id == ReverificationFlag.item_id)
        .where(
            ReverificationFlag.resolved_at.is_(None),
            _visibility_filter(ctx),
            KnowledgeItem.status != "archived",
        )
    )
    return {
        "by_status": {
            s: int(by_status.get(s, 0)) for s in ("draft", "approved", "suspended", "archived", "rejected")
        },
        "approved_stale": int(stale or 0),
        "pending_revisions": int(pending or 0),
        "maintained_unowned": int(unowned_maintained or 0),
        "flagged": int(flagged or 0),
        "contradicting": int(
            db.scalar(
                select(func.count()).select_from(
                    base.where(KnowledgeItem.id.in_(service.contradicting_items(db))).subquery()
                )
            )
            or 0
        ),
        "accepted_unadded": len(service.accepted_without_item(ctx)),
        "freshness": {
            "on_demand_days": fresh.on_demand_days,
            "maintained_days": fresh.maintained_days,
        },
    }


# --------------------------------------------------------------------------------------------- detail


def _source_out(ctx: Ctx, s: KnowledgeSource, restricted: set[uuid.UUID]) -> dict[str, Any]:
    db = ctx.db
    base: dict[str, Any] = {
        "id": str(s.id),
        "type": s.source_type,
        "added_at": s.created_at.isoformat(),
        "via_item_id": str(s.via_item_id) if s.via_item_id else None,
    }
    if s.source_type == "note":
        return {**base, "visible": True, "label": "Note", "note": s.note}
    if s.source_type == "historical_answer":
        if not ctx.principal.curation_access or (
            s.source_id in restricted and not ctx.principal.restricted_access
        ):
            return {**base, "visible": False, "label": "Historical source (not visible to you)"}
        av = db.get(AnswerVersion, s.source_id)
        if av is None:
            return {**base, "visible": True, "label": "Historical source (deleted)"}
        q = db.get(Question, av.question_id)
        qn = db.get(Questionnaire, q.questionnaire_id) if q else None
        return {
            **base,
            "visible": True,
            "label": av.display_id or "Historical answer",
            "ref": str(av.id),
            "text": av.text,
            "choice": av.choice,
            "question": q.text if q else None,
            "customer": qn.customer_name if qn else None,
            "questionnaire": qn.title if qn else None,
            "verified": False,  # previously communicated, never verified
        }
    if s.source_type == "proposal":
        if not ctx.principal.curation_access:
            return {**base, "visible": False, "label": "Suggested statement (not visible to you)"}
        p = db.get(Proposal, s.source_id)
        return {
            **base,
            "visible": True,
            "label": p.display_id if p else "Suggested statement (removed)",
            "ref": str(p.id) if p else None,
            "status": p.status if p else None,
        }
    if s.source_type == "live_answer":
        av = db.get(AnswerVersion, s.source_id)
        q = db.get(Question, av.question_id) if av else None
        qn = db.get(Questionnaire, q.questionnaire_id) if q else None
        return {
            **base,
            "visible": True,
            "label": q.display_id if q else "Answer",
            "ref": str(av.id) if av else None,
            "question_id": str(q.id) if q else None,
            "questionnaire_id": str(qn.id) if qn else None,
            "questionnaire": qn.title if qn else None,
            "customer": qn.customer_name if qn else None,
            "text": av.text if av else None,
        }
    if s.source_type == "knowledge_item":
        other = db.get(KnowledgeItem, s.source_id)
        if other is None:
            return {**base, "visible": True, "label": "Statement (removed)"}
        try:
            service._load(ctx, other.id)
        except ServiceError:
            return {**base, "visible": False, "label": "Statement (not visible to you)"}
        return {
            **base,
            "visible": True,
            "label": other.display_id,
            "ref": str(other.id),
            "status": other.status,
        }
    return {**base, "visible": False, "label": "Source"}


def item_detail(ctx: Ctx, item_id: uuid.UUID) -> dict[str, Any]:
    db = ctx.db
    item = service._load(ctx, item_id)
    fresh, approval_policy = service.policies(db)
    now = utcnow()
    all_revs = list(
        db.scalars(
            select(KnowledgeRevision)
            .where(KnowledgeRevision.item_id == item.id)
            .order_by(KnowledgeRevision.rev.desc())
        )
    )
    # An item can be visible while an intermediate revision was restricted. Such revisions, their
    # decisions and their grants are left out for readers without restricted access, only counted.
    revs = [r for r in all_revs if can_view(r.disclosure, ctx.principal.restricted_access)]
    scopes = _scope_names(db, revs)
    approvals = list(
        db.scalars(
            select(KnowledgeApproval)
            .where(KnowledgeApproval.revision_id.in_([r.id for r in revs]))
            .order_by(KnowledgeApproval.created_at, KnowledgeApproval.id)
        )
    )
    appr = service.approvers(db, [r.id for r in revs])
    sources = list(
        db.scalars(
            select(KnowledgeSource)
            .where(KnowledgeSource.item_id == item.id)
            .order_by(KnowledgeSource.created_at)
        )
    )
    hist_ids = [s.source_id for s in sources if s.source_type == "historical_answer" and s.source_id]
    restricted = service._restricted_sources(db, hist_ids)
    flags = list(
        db.scalars(
            select(ReverificationFlag)
            .where(ReverificationFlag.item_id == item.id)
            .order_by(ReverificationFlag.opened_at.desc())
        )
    )
    open_flags = sum(1 for f in flags if f.resolved_at is None)
    approved = next((r for r in revs if r.id == item.approved_revision_id), None)
    latest = next((r for r in revs if r.id == item.latest_revision_id), None)
    links = list(
        db.scalars(
            select(KnowledgeRelation).where(
                KnowledgeRelation.active.is_(True),
                or_(KnowledgeRelation.item_a_id == item.id, KnowledgeRelation.item_b_id == item.id),
            )
        )
    )
    people = _people(
        db,
        [
            item.owner_id,
            item.created_by,
            *[x.decided_by for x in links],
            *[r.author_id for r in revs],
            *[a.approver_id for a in approvals],
            *[f.opened_by for f in flags],
            *[f.resolved_by for f in flags],
        ],
    )
    relations = []
    for rel in links:
        other_id = rel.item_b_id if rel.item_a_id == item.id else rel.item_a_id
        other = db.get(KnowledgeItem, other_id)
        visible = service._visible_item(ctx, other_id)
        says = (
            db.get(KnowledgeRevision, other.approved_revision_id or other.latest_revision_id)
            if other and visible
            else None
        )
        relations.append(
            {
                "id": str(rel.id),
                "kind": rel.kind,
                "note": rel.note if visible else None,
                "item": {
                    "id": str(other_id) if visible else None,
                    "display_id": other.display_id if other and visible else None,
                    "status": other.status if other and visible else None,
                    "statement": says.statement if says else None,
                    "visible": visible,
                },
                "decided_by": people.get(rel.decided_by) if rel.decided_by else None,
                "created_at": rel.created_at.isoformat(),
            }
        )
    usage = db.execute(
        select(
            AnswerCitation.answer_version_id,
            Question.id,
            Question.display_id,
            Questionnaire.id,
            Questionnaire.title,
            Questionnaire.customer_name,
            AnswerCitation.created_at,
        )
        .join(AnswerVersion, AnswerVersion.id == AnswerCitation.answer_version_id)
        .join(
            Question,
            and_(
                Question.id == AnswerVersion.question_id,
                Question.approved_answer_version_id == AnswerVersion.id,
            ),
        )
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
        .where(AnswerCitation.knowledge_item_id == item.id)
        .order_by(AnswerCitation.created_at.desc())
        .limit(50)
    ).all()
    grants = db.execute(
        select(DisclosureGrant, Questionnaire.title)
        .join(Questionnaire, Questionnaire.id == DisclosureGrant.questionnaire_id)
        .where(DisclosureGrant.revision_id.in_([r.id for r in revs]), DisclosureGrant.revoked_at.is_(None))
    ).all()
    consolidated_into = (
        db.get(KnowledgeItem, item.consolidated_into_id)
        if service._visible_item(ctx, item.consolidated_into_id)
        else None
    )
    return {
        "id": str(item.id),
        "display_id": item.display_id,
        "status": item.status,
        "status_reason": item.status_reason,
        "maintenance": item.maintenance,
        "topic": item.topic,
        "owner": {"id": str(item.owner_id), "name": people.get(item.owner_id, "Unknown")}
        if item.owner_id
        else None,
        "review_interval_days": item.review_interval_days,
        "version": item.version,
        "created_at": item.created_at.isoformat(),
        "created_by": people.get(item.created_by) if item.created_by else None,
        "consolidated_into": {"id": str(consolidated_into.id), "display_id": consolidated_into.display_id}
        if consolidated_into
        else None,
        "suggested_customer": (item.metadata_ or {}).get("suggested_customer"),
        "latest_revision_id": str(item.latest_revision_id) if item.latest_revision_id else None,
        "hidden_revisions": len(all_revs) - len(revs),
        "approved_revision_id": str(item.approved_revision_id) if item.approved_revision_id else None,
        "freshness": service.freshness_out(item, fresh, now),
        "readiness": readiness(
            db, item, approved, appr.get(approved.id) if approved else None, open_flags, now
        ),
        "separation": {
            "required_always": approval_policy.separate_approvers,
            "required_for": sorted(approval_policy.separate_for_disclosure),
        },
        "revisions": [
            {
                **rev_out(r, scopes),
                "author": people.get(r.author_id) if r.author_id else None,
                "is_latest": r.id == item.latest_revision_id,
                "is_approved": r.id == item.approved_revision_id,
                "approvals": {
                    "accuracy": sorted(
                        people.get(uuid.UUID(p), "Unknown") for p in appr.get(r.id, {}).get("accuracy", ())
                    ),
                    "disclosure": sorted(
                        people.get(uuid.UUID(p), "Unknown") for p in appr.get(r.id, {}).get("disclosure", ())
                    ),
                    "accuracy_ids": sorted(appr.get(r.id, {}).get("accuracy", ())),
                    "disclosure_ids": sorted(appr.get(r.id, {}).get("disclosure", ())),
                },
            }
            for r in revs
        ],
        "decisions": [
            {
                "id": str(a.id),
                "revision_id": str(a.revision_id),
                "rev": next((r.rev for r in revs if r.id == a.revision_id), None),
                "kind": a.kind,
                "decision": a.decision,
                "approver": people.get(a.approver_id) if a.approver_id else None,
                "comment": a.comment,
                "carried": a.carried_from_id is not None,
                "created_at": a.created_at.isoformat(),
            }
            for a in approvals
        ],
        "sources": [_source_out(ctx, s, restricted) for s in sources],
        "flags": [
            {
                "id": str(f.id),
                "trigger": f.trigger,
                "note": f.note,
                "opened_at": f.opened_at.isoformat(),
                "opened_by": people.get(f.opened_by) if f.opened_by else None,
                "resolved_at": f.resolved_at.isoformat() if f.resolved_at else None,
                "resolution": f.resolution,
                "resolved_by": people.get(f.resolved_by) if f.resolved_by else None,
            }
            for f in flags
        ],
        "relations": relations,
        "usage": [
            {
                "answer_version_id": str(u[0]),
                "question_id": str(u[1]),
                "question": u[2],
                "questionnaire_id": str(u[3]),
                "questionnaire": u[4],
                "customer": u[5],
                "at": u[6].isoformat(),
            }
            for u in usage
        ],
        "grants": [
            {
                "id": str(g.id),
                "revision_id": str(g.revision_id),
                "questionnaire_id": str(g.questionnaire_id),
                "questionnaire": title,
                "reason": g.reason,
            }
            for g, title in grants
        ],
        "latest": rev_out(latest, scopes) if latest else None,
        "approved": rev_out(approved, scopes) if approved else None,
    }


# --------------------------------------------------------------------------------------------- related


def _overlap(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


Held = tuple[KnowledgeItem, KnowledgeRevision]


def held(ctx: Ctx) -> list[Held]:
    """Every live statement this reader can see, as it reads now."""
    latest = aliased(KnowledgeRevision)
    return list(
        ctx.db.execute(
            select(KnowledgeItem, latest)
            .join(latest, latest.id == KnowledgeItem.latest_revision_id)
            .where(_visibility_filter(ctx), KnowledgeItem.status.in_(["draft", "approved", "suspended"]))
            .limit(5000)
        )
        .tuples()
        .all()
    )


# The words of a statement never change, and a comparison reads all of them: kept for the next one.
_words = lru_cache(maxsize=10_000)(token_set)


def related(
    ctx: Ctx,
    statement: str,
    *,
    exclude: uuid.UUID | None = None,
    among: Sequence[Held] | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """Existing items that look related to `statement`, labelled by a deterministic heuristic.

    These are *suggestions*: "possible duplicate", "potential conflict" (same subject, different polarity
    or values) and "related". None is authoritative and none merges anything. A person confirms a
    contradiction, overlap or scope difference with `decide_relation`."""
    words = token_set(statement)
    if not words:
        return {"items": [], "heuristic": True}
    feats = extract(statement)
    scored = []
    for item, rev in held(ctx) if among is None else among:
        if item.id == exclude:
            continue
        score = _overlap(words, _words(rev.statement))
        if score < 0.2:
            continue
        other = extract(rev.statement)
        if score >= 0.35 and (
            other.polarity != feats.polarity
            or (other.values and feats.values and set(other.values) != set(feats.values))
        ):
            label = "potential_conflict"
        elif score >= 0.75:
            label = "possible_duplicate"
        else:
            label = "related"
        scored.append((score, item, rev, label))
    scored.sort(key=lambda t: (-t[0], t[1].display_id))
    return {
        "heuristic": True,
        "items": [
            {
                "id": str(item.id),
                "display_id": item.display_id,
                "status": item.status,
                "latest_revision_id": str(rev.id),
                "statement": rev.statement,
                "disclosure": rev.disclosure,
                "applicability": rev.applicability,
                "score": round(score, 3),
                "label": label,
            }
            for score, item, rev, label in scored[:limit]
        ],
    }


def historical_conflicts(ctx: Ctx, item_id: uuid.UUID) -> list[dict[str, Any]]:
    """Contradictions the normalization run recorded among the historical sources of an item's
    candidates. Curation grant only; labelled as historical context, not as findings about the item."""
    if not ctx.principal.curation_access:
        return []
    db = ctx.db
    service._load(ctx, item_id)
    cluster_ids = [
        p.cluster_id
        for p in db.scalars(
            select(Proposal)
            .join(
                KnowledgeSource,
                and_(KnowledgeSource.source_id == Proposal.id, KnowledgeSource.source_type == "proposal"),
            )
            .where(KnowledgeSource.item_id == item_id)
        )
        if p.cluster_id
    ]
    if not cluster_ids:
        return []
    rows = db.scalars(
        select(ClusterConflict).where(
            or_(ClusterConflict.cluster_a_id.in_(cluster_ids), ClusterConflict.cluster_b_id.in_(cluster_ids))
        )
    ).all()
    return [{"kind": c.kind, "detail": c.detail, "historical": True} for c in rows]


# --------------------------------------------------------------------------------------------- export


def export_yaml(ctx: Ctx) -> str:
    """Approved knowledge as YAML (docs/03 §7). Source IDs the reader may not see are counted, not named."""
    db = ctx.db
    fresh, _ = service.policies(db)
    items = db.scalars(
        select(KnowledgeItem)
        .where(KnowledgeItem.status == "approved", _visibility_filter(ctx))
        .order_by(KnowledgeItem.display_id)
    ).all()
    owners = _people(db, [i.owner_id for i in items])
    docs = []
    for item in items:
        rev = db.get(KnowledgeRevision, item.approved_revision_id) if item.approved_revision_id else None
        if rev is None:
            continue
        srcs = db.scalars(select(KnowledgeSource).where(KnowledgeSource.item_id == item.id)).all()
        hist = [s for s in srcs if s.source_type == "historical_answer"]
        restricted = service._restricted_sources(db, [s.source_id for s in hist if s.source_id])
        named: list[str] = []
        hidden = 0
        for s in srcs:
            out = _source_out(ctx, s, restricted)
            if out.get("visible") and out.get("label") and s.source_type != "note":
                named.append(str(out["label"]))
            elif not out.get("visible"):
                hidden += 1
        docs.append(
            {
                "id": item.display_id,
                "statement": rev.statement,
                "status": item.status,
                "maintenance": item.maintenance,
                "revision": rev.rev,
                "disclosure": rev.disclosure,
                "applicability": rev.applicability,
                "assertion_kind": rev.assertion_kind,
                "limitations": rev.limitations,
                "owner": owners.get(item.owner_id) if item.owner_id else None,
                "topic": item.topic,
                "last_verified_at": item.last_verified_at.date().isoformat()
                if item.last_verified_at
                else None,
                "stale": service.freshness_out(item, fresh, utcnow())["stale"],
                "sources": named,
                "sources_not_shown": hidden,
            }
        )
    return yaml.safe_dump_all(docs, sort_keys=False, allow_unicode=True) if docs else ""
