"""Knowledge lifecycle (M4): creation, revision, approval, suspension, retirement, consolidation,
freshness and provenance. See docs/13-knowledge-lifecycle.md.

Rules enforced here (each has an acceptance test in tests/test_knowledge.py):
- Nothing becomes approved knowledge automatically: candidates, historical answers and approved live
  answers only ever create *drafts*.
- Approval is recorded per revision and per kind (factual accuracy, disclosure). A new revision has no
  approvals, except that an accuracy approval carries to a revision that changed disclosure fields only
  (the carried row names its origin). The approved revision stays in force until a new one is approved.
- Only verification events (an accuracy approval, an explicit reconfirmation, a "verified" flag
  resolution, reinstatement) set `last_verified_at`. Retrieval, insertion and reuse never do.
- Missing information that is material to an operation stops it: a disclosure approval needs a known
  disclosure class, a known NDA rule for `nda`, and known applicability.
- Two items confirmed to contradict each other are never both approved for overlapping scopes.
- Events carry identifiers, enums and counts only, never statement text (06 §7).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, fields
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from sqp.core.workspace_settings import WorkspaceSettings
from sqp.history.restriction import RESTRICTED_FLAGS
from sqp.knowledge.eligibility import (
    ApprovalPolicy,
    FreshnessPolicy,
    ItemFacts,
    QuestionnaireFacts,
    RevisionFacts,
    can_view,
    customer_key,
    is_stale,
    review_due_at,
    separation_satisfied,
)
from sqp.models import (
    AnswerRestriction,
    AnswerVersion,
    DisclosureGrant,
    KnowledgeApproval,
    KnowledgeItem,
    KnowledgeRelation,
    KnowledgeRevision,
    KnowledgeSource,
    Person,
    Proposal,
    ProposalSource,
    Question,
    Questionnaire,
    ReverificationFlag,
    ScopeEntity,
    Workspace,
)
from sqp.models._types import utcnow
from sqp.models.knowledge import (
    APPLICABILITY,
    DISCLOSURE,
    FLAG_RESOLUTIONS,
    FLAG_TRIGGERS,
    MAINTENANCE,
    NDA_AUTHORIZATION,
    RELATION_KINDS,
)
from sqp.questionnaires.common import Ctx, ServiceError, conflict, next_display_ids, not_found

MAX_STATEMENT = 4000
ACCURACY_FIELDS = (
    "statement",
    "assertion_kind",
    "applicability",
    "scope_ids",
    "customer_refs",
    "limitations",
)
DISCLOSURE_FIELDS = ("disclosure", "nda_authorization", "nda_customer_refs", "disclosure_restrictions")
ACCEPTED_PROPOSAL = ("accepted", "edited_accepted")
MAX_FROM_ACCEPTED = 200  # drafts made in one request
_UNSET: Any = object()


# --------------------------------------------------------------------------------------------- inputs


@dataclass
class RevisionInput:
    """Everything material. Unknown stays unknown: nothing here is inferred or defaulted to permission."""

    statement: str
    assertion_kind: str | None = None
    applicability: str = "unknown"
    scope_ids: list[uuid.UUID] = field(default_factory=list)
    customer_refs: list[str] = field(default_factory=list)
    disclosure: str = "unknown"
    nda_authorization: str = "unknown"
    nda_customer_refs: list[str] = field(default_factory=list)
    disclosure_restrictions: str | None = None
    limitations: str | None = None

    @classmethod
    def of(cls, rev: KnowledgeRevision) -> RevisionInput:
        return cls(
            statement=rev.statement,
            assertion_kind=rev.assertion_kind,
            applicability=rev.applicability,
            scope_ids=list(rev.scope_ids or []),
            customer_refs=list(rev.customer_refs or []),
            disclosure=rev.disclosure,
            nda_authorization=rev.nda_authorization,
            nda_customer_refs=list(rev.nda_customer_refs or []),
            disclosure_restrictions=rev.disclosure_restrictions,
            limitations=rev.limitations,
        )

    def normalized(self) -> RevisionInput:
        def keys(values: Iterable[str]) -> list[str]:
            return sorted({k for v in values if (k := customer_key(v))})

        def text(value: str | None) -> str | None:
            value = (value or "").strip()
            return value or None

        return RevisionInput(
            statement=self.statement.strip(),
            assertion_kind=text(self.assertion_kind),
            applicability=self.applicability,
            scope_ids=sorted(set(self.scope_ids), key=str),
            customer_refs=keys(self.customer_refs),
            disclosure=self.disclosure,
            nda_authorization=self.nda_authorization if self.disclosure == "nda" else "unknown",
            nda_customer_refs=keys(self.nda_customer_refs) if self.disclosure == "nda" else [],
            disclosure_restrictions=text(self.disclosure_restrictions),
            limitations=text(self.limitations),
        )


@dataclass(frozen=True)
class SourceRef:
    source_type: str
    source_id: uuid.UUID | None = None
    note: str | None = None


# --------------------------------------------------------------------------------------------- settings


def workspace_settings(db: Session) -> WorkspaceSettings:
    ws = db.get(Workspace, 1)
    return WorkspaceSettings.model_validate((ws.settings if ws else None) or {})


def policies(db: Session) -> tuple[FreshnessPolicy, ApprovalPolicy]:
    s = workspace_settings(db)
    return (
        FreshnessPolicy(s.on_demand_freshness_days, s.maintained_freshness_days),
        ApprovalPolicy(
            s.approvals.require_separate_approvers,
            frozenset(s.approvals.require_separate_approvers_for_disclosure),
        ),
    )


# --------------------------------------------------------------------------------------------- facts


def approvers(db: Session, revision_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, dict[str, frozenset[str]]]:
    """Per revision and kind: the people whose latest decision of that kind is "approved". A later
    rejection by the same person withdraws their approval; a rejection by someone else does not add one."""
    out: dict[uuid.UUID, dict[str, dict[str, str]]] = {
        r: {"accuracy": {}, "disclosure": {}} for r in revision_ids
    }
    if not revision_ids:
        return {}
    rows = db.scalars(
        select(KnowledgeApproval)
        .where(KnowledgeApproval.revision_id.in_(list(revision_ids)))
        .order_by(KnowledgeApproval.created_at, KnowledgeApproval.id)
    ).all()
    for a in rows:
        out[a.revision_id][a.kind][str(a.approver_id)] = a.decision
    return {
        rid: {
            kind: frozenset(p for p, d in people.items() if d == "approved") for kind, people in kinds.items()
        }
        for rid, kinds in out.items()
    }


def latest_rejection(db: Session, revision_id: uuid.UUID) -> KnowledgeApproval | None:
    return db.scalar(
        select(KnowledgeApproval)
        .where(KnowledgeApproval.revision_id == revision_id, KnowledgeApproval.decision == "rejected")
        .order_by(KnowledgeApproval.created_at.desc(), KnowledgeApproval.id.desc())
        .limit(1)
    )


def revision_facts(rev: KnowledgeRevision, appr: dict[str, frozenset[str]] | None) -> RevisionFacts:
    appr = appr or {}
    return RevisionFacts(
        id=str(rev.id),
        disclosure=rev.disclosure,
        nda_authorization=rev.nda_authorization,
        nda_customer_refs=frozenset(rev.nda_customer_refs or []),
        has_restrictions=bool(rev.disclosure_restrictions),
        applicability=rev.applicability,
        scope_ids=frozenset(str(s) for s in rev.scope_ids or []),
        customer_refs=frozenset(rev.customer_refs or []),
        accuracy_approvers=appr.get("accuracy", frozenset()),
        disclosure_approvers=appr.get("disclosure", frozenset()),
    )


def open_flag_counts(db: Session, item_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not item_ids:
        return {}
    rows = db.execute(
        select(ReverificationFlag.item_id, func.count())
        .where(ReverificationFlag.item_id.in_(list(item_ids)), ReverificationFlag.resolved_at.is_(None))
        .group_by(ReverificationFlag.item_id)
    ).all()
    return {r[0]: int(r[1]) for r in rows}


def _scopes_overlap(a: KnowledgeRevision, b: KnowledgeRevision) -> bool:
    """Could two revisions be used for the same questionnaire? Unknown applicability overlaps everything
    (unknown is never assumed to be narrow)."""
    if "unknown" in (a.applicability, b.applicability) or "general" in (a.applicability, b.applicability):
        return True
    if a.applicability == b.applicability == "scoped":
        return bool(set(a.scope_ids or []) & set(b.scope_ids or []))
    if a.applicability == b.applicability == "customer_specific":
        return bool(set(a.customer_refs or []) & set(b.customer_refs or []))
    return True  # scoped vs customer-specific: a customer can be inside a scope; assume they can meet


def contradictions(db: Session, item: KnowledgeItem, rev: KnowledgeRevision) -> list[KnowledgeItem]:
    """Approved items confirmed to contradict `item` whose approved revision overlaps `rev` in scope."""
    rels = db.scalars(
        select(KnowledgeRelation).where(
            KnowledgeRelation.kind == "contradiction",
            KnowledgeRelation.active.is_(True),
            or_(KnowledgeRelation.item_a_id == item.id, KnowledgeRelation.item_b_id == item.id),
        )
    ).all()
    out = []
    for r in rels:
        other = db.get(KnowledgeItem, r.item_b_id if r.item_a_id == item.id else r.item_a_id)
        if other is None or other.status != "approved" or other.approved_revision_id is None:
            continue
        orev = db.get(KnowledgeRevision, other.approved_revision_id)
        if orev is not None and _scopes_overlap(rev, orev):
            out.append(other)
    return out


def contradicting_items(db: Session) -> set[uuid.UUID]:
    """Approved items that a confirmed contradiction keeps out of answers: both sides of each pair."""
    a, b = aliased(KnowledgeItem), aliased(KnowledgeItem)
    ra, rb = aliased(KnowledgeRevision), aliased(KnowledgeRevision)
    pairs = db.execute(
        select(a.id, b.id, ra, rb)
        .select_from(KnowledgeRelation)
        .join(a, a.id == KnowledgeRelation.item_a_id)
        .join(b, b.id == KnowledgeRelation.item_b_id)
        .join(ra, ra.id == a.approved_revision_id)
        .join(rb, rb.id == b.approved_revision_id)
        .where(
            KnowledgeRelation.kind == "contradiction",
            KnowledgeRelation.active.is_(True),
            a.status == "approved",
            b.status == "approved",
        )
    )
    return {i for x, y, one, other in pairs if _scopes_overlap(one, other) for i in (x, y)}


def item_facts(
    db: Session, item: KnowledgeItem, rev: KnowledgeRevision | None = None, flags: int | None = None
) -> ItemFacts:
    rev = rev or (db.get(KnowledgeRevision, item.approved_revision_id) if item.approved_revision_id else None)
    return ItemFacts(
        status=item.status,
        approved_revision_id=str(item.approved_revision_id) if item.approved_revision_id else None,
        maintenance=item.maintenance,
        last_verified_at=item.last_verified_at,
        review_interval_days=item.review_interval_days,
        open_flags=open_flag_counts(db, [item.id]).get(item.id, 0) if flags is None else flags,
        blocking_contradiction=bool(rev is not None and contradictions(db, item, rev)),
    )


def questionnaire_facts(db: Session, qn: Questionnaire) -> QuestionnaireFacts:
    granted = db.scalars(
        select(DisclosureGrant.revision_id).where(
            DisclosureGrant.questionnaire_id == qn.id, DisclosureGrant.revoked_at.is_(None)
        )
    ).all()
    return QuestionnaireFacts(
        customer_key=customer_key(qn.customer_ref) or customer_key(qn.customer_name),
        nda_in_place=qn.nda_in_place,
        scope_ids=frozenset(str(s) for s in qn.scope_ids or []),
        granted_revision_ids=frozenset(str(g) for g in granted),
    )


def freshness_out(item: KnowledgeItem, fresh: FreshnessPolicy, now: datetime) -> dict[str, Any]:
    facts = ItemFacts(item.status, None, item.maintenance, item.last_verified_at, item.review_interval_days)
    due = review_due_at(facts, fresh)
    stale = is_stale(facts, now, fresh)
    state = "never_verified" if item.last_verified_at is None else "stale" if stale else "current"
    if state == "current" and due is not None and (due - now).days <= 30:
        state = "due_soon"
    return {
        "state": state,
        "stale": stale,
        "last_verified_at": item.last_verified_at.isoformat() if item.last_verified_at else None,
        "review_due_at": due.isoformat() if due else None,
        "interval_days": item.review_interval_days
        or (fresh.maintained_days if item.maintenance == "maintained" else fresh.on_demand_days),
        "interval_source": "item" if item.review_interval_days else "workspace",
    }


# --------------------------------------------------------------------------------------------- access


def _visible(ctx: Ctx, *revisions: KnowledgeRevision | None) -> bool:
    return all(r is None or can_view(r.disclosure, ctx.principal.restricted_access) for r in revisions)


def _load(ctx: Ctx, item_id: uuid.UUID, *, lock: bool = False) -> KnowledgeItem:
    item = ctx.db.get(KnowledgeItem, item_id, with_for_update=lock)
    if item is None:
        raise not_found("Statement")
    latest = ctx.db.get(KnowledgeRevision, item.latest_revision_id) if item.latest_revision_id else None
    approved = ctx.db.get(KnowledgeRevision, item.approved_revision_id) if item.approved_revision_id else None
    if not _visible(ctx, latest, approved):
        raise not_found("Statement")  # existence of restricted statements is not disclosed
    return item


def _visible_item(ctx: Ctx, item_id: uuid.UUID | None) -> bool:
    """Can this reader see that the item exists? Used before naming another item in a response."""
    if item_id is None:
        return False
    try:
        _load(ctx, item_id)
    except ServiceError:
        return False
    return True


def _clash_details(ctx: Ctx, clash: Sequence[KnowledgeItem]) -> dict[str, Any]:
    """Name only the contradicting items this reader may see; the rest are counted, never identified."""
    shown = [c for c in clash if _visible_item(ctx, c.id)]
    return {
        "items": [{"id": str(c.id), "display_id": c.display_id} for c in shown],
        "hidden": len(clash) - len(shown),
    }


def _require_curation(ctx: Ctx) -> None:
    if not ctx.principal.curation_access:
        raise ServiceError(403, "curation_required", "You need access to past answers for this.")


def _restricted_sources(db: Session, answer_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    ids = set(answer_ids)
    if not ids:
        return set()
    open_ = set(
        db.scalars(
            select(AnswerRestriction.answer_version_id).where(
                AnswerRestriction.answer_version_id.in_(ids), AnswerRestriction.restricted.is_(False)
            )
        )
    )
    return ids - open_  # unclassified (no row) counts as restricted: unknown is not permission


# --------------------------------------------------------------------------------------------- validation


def _validate(db: Session, inp: RevisionInput) -> RevisionInput:
    inp = inp.normalized()
    if not inp.statement:
        raise ServiceError(422, "statement_required", "Write the statement.")
    if len(inp.statement) > MAX_STATEMENT:
        raise ServiceError(
            422, "statement_too_long", f"Statements are limited to {MAX_STATEMENT} characters."
        )
    if inp.applicability not in APPLICABILITY:
        raise ServiceError(422, "invalid_applicability", "Unknown value for where it applies.")
    if inp.disclosure not in DISCLOSURE:
        raise ServiceError(422, "invalid_disclosure", "Unknown value for who may see it.")
    if inp.nda_authorization not in NDA_AUTHORIZATION:
        raise ServiceError(422, "invalid_nda_authorization", "Unknown NDA authorization rule.")
    if inp.applicability == "scoped":
        if not inp.scope_ids:
            raise ServiceError(
                422,
                "scope_required",
                "Choose the products it applies to, or say that it applies to everything.",
            )
        found = set(db.scalars(select(ScopeEntity.id).where(ScopeEntity.id.in_(inp.scope_ids))))
        if found != set(inp.scope_ids):
            raise ServiceError(422, "scope_not_found", "One of the scopes does not exist.")
    else:
        inp.scope_ids = []
    if inp.applicability == "customer_specific":
        if not inp.customer_refs:
            raise ServiceError(422, "customer_required", "Name the customer this statement applies to.")
    else:
        inp.customer_refs = []
    if inp.nda_authorization == "listed_customers" and not inp.nda_customer_refs:
        raise ServiceError(422, "nda_customers_required", "List the customers authorized under NDA.")
    return inp


def _changed(old: RevisionInput, new: RevisionInput) -> list[str]:
    return [f.name for f in fields(RevisionInput) if getattr(old, f.name) != getattr(new, f.name)]


# --------------------------------------------------------------------------------------------- writing


def _event(
    ctx: Ctx, type_: str, item: KnowledgeItem, payload: dict[str, Any], key: str | None = None
) -> None:
    ctx.event(
        type_,
        "knowledge_item",
        item.id,
        key=key,
        payload={"item_id": str(item.id), "display_id": item.display_id, **payload},
    )


def _status(ctx: Ctx, item: KnowledgeItem, to: str, reason_code: str, reason: str | None = None) -> None:
    if item.status == to:
        return
    before = item.status
    item.status = to
    item.status_reason = reason
    _touch(item)
    _event(ctx, "knowledge.status_changed", item, {"from": before, "to": to, "reason_code": reason_code})


def _touch(item: KnowledgeItem) -> None:
    item.version += 1
    item.updated_at = utcnow()


def _verified(ctx: Ctx, item: KnowledgeItem, basis: str) -> None:
    item.last_verified_at = utcnow()
    _touch(item)
    _event(ctx, "knowledge.verified", item, {"basis": basis})


def _add_revision(
    ctx: Ctx, item: KnowledgeItem, inp: RevisionInput, parent: KnowledgeRevision | None, reason: str | None
) -> KnowledgeRevision:
    rev_no = (
        ctx.db.scalar(select(func.max(KnowledgeRevision.rev)).where(KnowledgeRevision.item_id == item.id))
        or 0
    ) + 1
    rev = KnowledgeRevision(
        item_id=item.id,
        rev=rev_no,
        parent_rev_id=parent.id if parent else None,
        statement=inp.statement,
        assertion_kind=inp.assertion_kind,
        applicability=inp.applicability,
        scope_ids=inp.scope_ids,
        customer_refs=inp.customer_refs,
        disclosure=inp.disclosure,
        nda_authorization=inp.nda_authorization,
        nda_customer_refs=inp.nda_customer_refs,
        disclosure_restrictions=inp.disclosure_restrictions,
        limitations=inp.limitations,
        change_reason=(reason or "").strip() or None,
        author_id=ctx.principal.person_id,
    )
    ctx.db.add(rev)
    ctx.db.flush()
    item.latest_revision_id = rev.id
    _touch(item)
    changed = _changed(RevisionInput.of(parent), inp) if parent else [f.name for f in fields(RevisionInput)]
    _event(
        ctx,
        "knowledge.revision_created",
        item,
        {"revision_id": str(rev.id), "rev": rev.rev, "changed": changed, "item_status": item.status},
        key=f"knowledge.revision_created:{rev.id}",
    )
    # An accuracy approval survives a revision that changed only disclosure fields (D7: material edits
    # invalidate the *affected* approvals). The carried row names the decision it came from.
    if parent is not None and changed and not set(changed) & set(ACCURACY_FIELDS):
        for approver in approvers(ctx.db, [parent.id]).get(parent.id, {}).get("accuracy", frozenset()):
            origin = ctx.db.scalar(
                select(KnowledgeApproval)
                .where(
                    KnowledgeApproval.revision_id == parent.id,
                    KnowledgeApproval.kind == "accuracy",
                    KnowledgeApproval.approver_id == uuid.UUID(approver),
                    KnowledgeApproval.decision == "approved",
                )
                .order_by(KnowledgeApproval.created_at.desc())
                .limit(1)
            )
            ctx.db.add(
                KnowledgeApproval(
                    revision_id=rev.id,
                    kind="accuracy",
                    decision="approved",
                    approver_id=uuid.UUID(approver),
                    comment="Kept: only who may see it changed.",
                    carried_from_id=origin.id if origin else None,
                )
            )
            _event(
                ctx,
                "knowledge.approval_recorded",
                item,
                {"revision_id": str(rev.id), "kind": "accuracy", "decision": "approved", "carried": True},
            )
        ctx.db.flush()
    return rev


def _add_sources(
    ctx: Ctx,
    item: KnowledgeItem,
    rev: KnowledgeRevision | None,
    sources: Iterable[SourceRef],
    via_item_id: uuid.UUID | None = None,
) -> int:
    existing = {
        (s.source_type, s.source_id)
        for s in ctx.db.scalars(select(KnowledgeSource).where(KnowledgeSource.item_id == item.id))
    }
    n = 0
    for s in sources:
        if s.source_type != "note" and (s.source_type, s.source_id) in existing:
            continue
        ctx.db.add(
            KnowledgeSource(
                item_id=item.id,
                revision_id=rev.id if rev else None,
                source_type=s.source_type,
                source_id=s.source_id,
                note=(s.note or "").strip() or None,
                via_item_id=via_item_id,
                created_by=ctx.principal.person_id,
            )
        )
        existing.add((s.source_type, s.source_id))
        n += 1
    ctx.db.flush()
    return n


def create(
    ctx: Ctx,
    inp: RevisionInput,
    *,
    origin: str,
    sources: Sequence[SourceRef] = (),
    maintenance: str = "on_demand",
    owner_id: uuid.UUID | None = None,
    topic: str | None = None,
    review_interval_days: int | None = None,
) -> KnowledgeItem:
    """A new item, always a draft. `origin` is one of manual, proposal, historical_answer, live_answer."""
    if maintenance not in MAINTENANCE:
        raise ServiceError(422, "invalid_maintenance", "Unknown maintenance strategy.")
    inp = _validate(ctx.db, inp)
    if owner_id is not None and ctx.db.get(Person, owner_id) is None:
        raise ServiceError(422, "owner_not_found", "That person does not exist.")
    item = KnowledgeItem(
        display_id=next_display_ids(ctx.db, "knowledge_display_seq", "KN", 1)[0],
        status="draft",
        maintenance=maintenance,
        owner_id=owner_id,
        topic=(topic or "").strip() or None,
        review_interval_days=review_interval_days,
        created_by=ctx.principal.person_id,
    )
    ctx.db.add(item)
    ctx.db.flush()
    _event(
        ctx,
        "knowledge.item_created",
        item,
        {
            "from": origin,
            "maintenance": maintenance,
            "sources": {
                t: sum(1 for s in sources if s.source_type == t) for t in {s.source_type for s in sources}
            },
            "owner_assigned": owner_id is not None,
        },
        key=f"knowledge.item_created:{item.id}",
    )
    rev = _add_revision(ctx, item, inp, None, None)
    _add_sources(ctx, item, rev, sources)
    return item


def create_from_proposal(ctx: Ctx, proposal_id: uuid.UUID, inp: RevisionInput | None = None) -> KnowledgeItem:
    """Draft an item from an *accepted* candidate. Accepting a candidate established nothing about
    accuracy or disclosure, so the draft starts with unknown applicability and disclosure."""
    _require_curation(ctx)
    p = ctx.db.get(Proposal, proposal_id, with_for_update=True)
    if p is None:
        raise not_found("Suggestion")
    if p.status not in ACCEPTED_PROPOSAL:
        raise conflict(
            "candidate_not_accepted",
            "Accept the suggestion first. Only accepted ones become drafts.",
            {"status": p.status},
        )
    if p.knowledge_item_id is not None:
        existing = ctx.db.get(KnowledgeItem, p.knowledge_item_id)
        shown = existing is not None and _visible_item(ctx, existing.id)
        raise conflict(
            "candidate_already_drafted",
            "This suggestion already has a draft statement.",
            {"item_id": str(existing.id), "display_id": existing.display_id}
            if shown and existing is not None
            else {},
        )
    answers = list(
        ctx.db.scalars(
            select(ProposalSource.answer_version_id).where(ProposalSource.proposal_id == p.id)
        ).all()
    )
    if p.wording_source_id is not None:
        answers.append(p.wording_source_id)
    # The suggestion's own wording can be restricted although its sources are not: a reviewer rewrote it, or
    # marked it. The draft says what the suggestion says, so it is no more open than that.
    restricted = bool(_restricted_sources(ctx.db, answers)) or bool(RESTRICTED_FLAGS & set(p.flags))
    if restricted and not ctx.principal.restricted_access:
        raise ServiceError(
            403, "restricted_sources", "Some sources are restricted. Ask someone with restricted access."
        )
    base = inp or RevisionInput(statement=p.edited_statement or p.proposed_statement)
    if restricted and base.disclosure == "unknown":
        base.disclosure = "restricted"  # the draft must not expose restricted wording to other readers
    srcs = [SourceRef("proposal", p.id)] + [SourceRef("historical_answer", a) for a in dict.fromkeys(answers)]
    item = create(ctx, base, origin="proposal", sources=srcs)
    p.knowledge_item_id = item.id
    return item


def accepted_without_item(ctx: Ctx) -> list[uuid.UUID]:
    """Suggestions accepted before review led straight to a statement, which nobody has written down yet.
    Those with restricted wording or sources are counted only for people who may read them."""
    if not ctx.principal.curation_access:
        return []
    stmt = select(Proposal.id).where(
        Proposal.status.in_(ACCEPTED_PROPOSAL), Proposal.knowledge_item_id.is_(None)
    )
    if not ctx.principal.restricted_access:
        open_ = select(AnswerRestriction.answer_version_id).where(AnswerRestriction.restricted.is_(False))
        closed = select(ProposalSource.proposal_id).where(ProposalSource.answer_version_id.notin_(open_))
        stmt = stmt.where(
            ~Proposal.flags.overlap(list(RESTRICTED_FLAGS)),
            Proposal.id.notin_(closed),
            or_(Proposal.wording_source_id.is_(None), Proposal.wording_source_id.in_(open_)),
        )
    return list(ctx.db.scalars(stmt.order_by(Proposal.display_id)))


def create_from_accepted(ctx: Ctx) -> int:
    """A draft for each of them that this person can see. Accepting said nothing about accuracy or sharing,
    so each still needs both approvals."""
    waiting = accepted_without_item(ctx)[:MAX_FROM_ACCEPTED]
    for proposal_id in waiting:
        create_from_proposal(ctx, proposal_id)
    return len(waiting)


def create_from_history(ctx: Ctx, answer_ids: Sequence[uuid.UUID], inp: RevisionInput) -> KnowledgeItem:
    """Draft an item from explicitly selected historical answers. The operator writes the statement:
    previously submitted wording is not authoritative."""
    _require_curation(ctx)
    ids = list(dict.fromkeys(answer_ids))
    if not ids:
        raise ServiceError(422, "sources_required", "Select at least one historical answer.")
    found = set(
        ctx.db.scalars(
            select(AnswerVersion.id).where(AnswerVersion.id.in_(ids), AnswerVersion.origin == "historical")
        )
    )
    if found != set(ids):
        raise not_found("Historical answer")
    restricted = _restricted_sources(ctx.db, ids)
    if restricted and not ctx.principal.restricted_access:
        raise ServiceError(
            403, "restricted_sources", "Some sources are restricted. Ask someone with restricted access."
        )
    if restricted and inp.disclosure == "unknown":
        inp.disclosure = "restricted"
    return create(
        ctx, inp, origin="historical_answer", sources=[SourceRef("historical_answer", a) for a in ids]
    )


def revise(
    ctx: Ctx,
    item_id: uuid.UUID,
    base_revision_id: uuid.UUID,
    inp: RevisionInput,
    reason: str | None = None,
    sources: Sequence[SourceRef] = (),
) -> tuple[KnowledgeItem, KnowledgeRevision | None]:
    item = _load(ctx, item_id, lock=True)
    if item.status == "archived":
        raise conflict("item_archived", "Bring the statement back before changing it.")
    if item.latest_revision_id != base_revision_id:
        raise conflict(
            "revision_superseded",
            "Someone else changed this statement. Look at the current version first.",
            {"latest_revision_id": str(item.latest_revision_id)},
        )
    latest = ctx.db.get(KnowledgeRevision, item.latest_revision_id)
    assert latest is not None
    new = _validate(ctx.db, inp)
    if not _visible(ctx, latest) or not can_view(new.disclosure, ctx.principal.restricted_access):
        raise not_found("Statement")
    if not _changed(RevisionInput.of(latest), new):
        if sources:
            _add_sources(ctx, item, latest, sources)
        return item, None
    rev = _add_revision(ctx, item, new, latest, reason)
    if sources:
        _add_sources(ctx, item, rev, sources)
    if item.status == "rejected":
        _status(ctx, item, "draft", "revised")
    return item, rev


def _check_material(rev: KnowledgeRevision, kind: str) -> None:
    if kind == "accuracy":
        return
    if rev.disclosure == "unknown":
        raise ServiceError(
            422, "disclosure_unknown", "Say who may see it before confirming that it is OK to share."
        )
    if rev.disclosure == "nda" and rev.nda_authorization == "unknown":
        raise ServiceError(
            422, "nda_authorization_unknown", "Say which customers may receive this under NDA."
        )
    if rev.applicability == "unknown":
        raise ServiceError(
            422,
            "applicability_unknown",
            "Say where this statement applies before confirming that it is OK to share.",
        )


def decide(
    ctx: Ctx, item_id: uuid.UUID, revision_id: uuid.UUID, kind: str, decision: str, comment: str | None = None
) -> KnowledgeItem:
    if kind not in ("accuracy", "disclosure") or decision not in ("approved", "rejected"):
        raise ServiceError(422, "invalid_decision", "Unknown approval kind or decision.")
    item = _load(ctx, item_id, lock=True)
    if item.status == "archived":
        raise conflict("item_archived", "Archived statements can't be approved.")
    if item.latest_revision_id != revision_id:
        raise conflict(
            "revision_superseded",
            "This version has been replaced. Look at the current one.",
            {"latest_revision_id": str(item.latest_revision_id)},
        )
    rev = ctx.db.get(KnowledgeRevision, revision_id)
    assert rev is not None
    fresh, approval_policy = policies(ctx.db)
    me = str(ctx.principal.person_id)
    current = approvers(ctx.db, [rev.id]).get(rev.id, {"accuracy": frozenset(), "disclosure": frozenset()})
    if decision == "approved":
        _check_material(rev, kind)
        if me in current[kind]:
            return item  # already approved by this person: idempotent
        other = "disclosure" if kind == "accuracy" else "accuracy"
        would = {kind: current[kind] | {me}, other: current[other]}
        facts = RevisionFacts(
            id=str(rev.id),
            disclosure=rev.disclosure,
            accuracy_approvers=would["accuracy"],
            disclosure_approvers=would["disclosure"],
        )
        if would[other] and not separation_satisfied(facts, approval_policy):
            raise conflict(
                "separation_required",
                "A different person has to confirm the other part.",
                {"kind": kind},
            )
        if would[other]:  # this approval completes the pair: refuse a known contradiction
            _serialize_contradiction_approvals(ctx.db, item)
            clash = contradictions(ctx.db, item, rev)
            if clash:
                raise conflict(
                    "contradiction_unresolved",
                    "This contradicts an approved statement about the same thing.",
                    _clash_details(ctx, clash),
                )
    ctx.db.add(
        KnowledgeApproval(
            revision_id=rev.id,
            kind=kind,
            decision=decision,
            approver_id=ctx.principal.person_id,
            comment=(comment or "").strip() or None,
        )
    )
    ctx.db.flush()
    _touch(item)
    _event(
        ctx,
        "knowledge.approval_recorded",
        item,
        {"revision_id": str(rev.id), "rev": rev.rev, "kind": kind, "decision": decision, "carried": False},
    )
    # Approving the accuracy of the revision already in force reconfirms it. Approving a pending
    # revision does not: the old revision stays in force and stays as fresh (or stale) as it was.
    if decision == "approved" and kind == "accuracy" and item.approved_revision_id == rev.id:
        _verified(ctx, item, "approval")
    now_approved = approvers(ctx.db, [rev.id])[rev.id]
    if decision == "approved" and now_approved["accuracy"] and now_approved["disclosure"]:
        _activate(ctx, item, rev)
    elif decision == "rejected" and item.approved_revision_id is None:
        _status(ctx, item, "rejected", f"{kind}_rejected", comment)
    return item


# Any 64-bit constant; names the "knowledge contradiction approval" lock.
_CONTRADICTION_LOCK = 0x5351_4B4E_4354_5244


def _serialize_contradiction_approvals(db: Session, item: KnowledgeItem) -> None:
    """Two items confirmed to contradict each other could each pass the contradiction check while the
    other is still unapproved, if both approvals commit concurrently. Completing an approval for an item
    that has any active contradiction relation therefore takes one transaction-scoped advisory lock;
    the second approval waits for the first to commit and then sees it. Retrieval also re-evaluates
    contradictions on every read, so even a state reached another way blocks both items."""
    has_relation = db.scalar(
        select(func.count())
        .select_from(KnowledgeRelation)
        .where(
            KnowledgeRelation.kind == "contradiction",
            KnowledgeRelation.active.is_(True),
            or_(KnowledgeRelation.item_a_id == item.id, KnowledgeRelation.item_b_id == item.id),
        )
    )
    if has_relation:
        db.execute(select(func.pg_advisory_xact_lock(_CONTRADICTION_LOCK)))


def _activate(ctx: Ctx, item: KnowledgeItem, rev: KnowledgeRevision) -> None:
    previous = item.approved_revision_id
    item.approved_revision_id = rev.id
    _touch(item)
    if previous != rev.id:
        _event(
            ctx,
            "knowledge.revision_approved",
            item,
            {
                "revision_id": str(rev.id),
                "rev": rev.rev,
                "previous_revision_id": str(previous) if previous else None,
            },
        )
        # A newly approved revision is verified when someone actually confirmed its accuracy. An accuracy
        # approval carried over from a disclosure-only edit keeps the previous verification date.
        confirmed = ctx.db.scalar(
            select(func.count())
            .select_from(KnowledgeApproval)
            .where(
                KnowledgeApproval.revision_id == rev.id,
                KnowledgeApproval.kind == "accuracy",
                KnowledgeApproval.decision == "approved",
                KnowledgeApproval.carried_from_id.is_(None),
            )
        )
        if confirmed:
            _verified(ctx, item, "approval")
    # A newly approved revision answers any open question about the old one.
    for flag in ctx.db.scalars(
        select(ReverificationFlag).where(
            ReverificationFlag.item_id == item.id, ReverificationFlag.resolved_at.is_(None)
        )
    ):
        _resolve(ctx, item, flag, "revised", "Resolved by approving a new version.")
    if item.status in ("draft", "rejected", "approved"):
        _status(ctx, item, "approved", "approved")


def suspend(ctx: Ctx, item_id: uuid.UUID, reason: str) -> KnowledgeItem:
    item = _load(ctx, item_id, lock=True)
    if item.status != "approved":
        raise conflict("not_approved", "Only approved statements can be suspended.", {"status": item.status})
    _status(ctx, item, "suspended", "suspended", reason)
    return item


def reinstate(ctx: Ctx, item_id: uuid.UUID, reason: str | None = None) -> KnowledgeItem:
    """Return a suspended item to use. Reinstating is a verification: the person confirms it is current."""
    item = _load(ctx, item_id, lock=True)
    if item.status != "suspended":
        raise conflict(
            "not_suspended", "Only suspended statements can be used again.", {"status": item.status}
        )
    rev = ctx.db.get(KnowledgeRevision, item.approved_revision_id) if item.approved_revision_id else None
    appr = approvers(ctx.db, [rev.id]).get(rev.id) if rev else None
    if rev is None or not appr or not appr["accuracy"] or not appr["disclosure"]:
        _status(ctx, item, "draft", "reinstated_without_approval", reason)
        return item
    _serialize_contradiction_approvals(ctx.db, item)
    clash = contradictions(ctx.db, item, rev)
    if clash:
        raise conflict(
            "contradiction_unresolved",
            "This contradicts an approved statement about the same thing.",
            _clash_details(ctx, clash),
        )
    _status(ctx, item, "approved", "reinstated", reason)
    _verified(ctx, item, "reinstatement")
    return item


def archive(ctx: Ctx, item_id: uuid.UUID, reason: str | None = None) -> KnowledgeItem:
    item = _load(ctx, item_id, lock=True)
    if item.status == "archived":
        return item
    _status(ctx, item, "archived", "retired", reason)
    return item


def reactivate(ctx: Ctx, item_id: uuid.UUID, reason: str | None = None) -> KnowledgeItem:
    """Bring an archived or rejected item back as a draft. Its old approvals do not come back with it:
    the latest revision must be approved again."""
    item = _load(ctx, item_id, lock=True)
    if item.status not in ("archived", "rejected"):
        raise conflict(
            "not_retired",
            "Only archived or rejected statements can be brought back.",
            {"status": item.status},
        )
    item.approved_revision_id = None
    item.consolidated_into_id = None
    # Approvals belong to revisions, so the item restarts on a fresh copy of its latest revision: nothing
    # recorded before reactivation counts, and earlier approvers can approve again.
    latest = ctx.db.get(KnowledgeRevision, item.latest_revision_id) if item.latest_revision_id else None
    if latest is not None:
        _add_revision(
            ctx, item, RevisionInput.of(latest), latest, "Reactivated: earlier approvals do not carry over."
        )
    _status(ctx, item, "draft", "reactivated", reason)
    _event(ctx, "knowledge.reactivated", item, {})
    return item


def verify(ctx: Ctx, item_id: uuid.UUID, note: str | None = None) -> KnowledgeItem:
    """On-demand reconfirmation: the person confirms the approved revision is still current."""
    item = _load(ctx, item_id, lock=True)
    if item.status != "approved" or item.approved_revision_id is None:
        raise conflict(
            "not_approved",
            "Only approved statements can be confirmed as still true.",
            {"status": item.status},
        )
    _verified(ctx, item, "reconfirmation")
    return item


def update_metadata(
    ctx: Ctx,
    item_id: uuid.UUID,
    version: int,
    *,
    owner_id: uuid.UUID | None = _UNSET,
    maintenance: str = _UNSET,
    review_interval_days: int | None = _UNSET,
    topic: str | None = _UNSET,
) -> KnowledgeItem:
    """Item-level, non-material metadata. Never creates a revision and never touches approvals."""
    item = _load(ctx, item_id, lock=True)
    if item.version != version:
        raise conflict(
            "item_changed", "This statement changed since you opened it.", {"version": item.version}
        )
    fresh, _ = policies(ctx.db)
    now = utcnow()
    was_stale = item.status == "approved" and is_stale(
        ItemFacts(item.status, None, item.maintenance, item.last_verified_at, item.review_interval_days),
        now,
        fresh,
    )
    if owner_id is not _UNSET and owner_id != item.owner_id:
        if owner_id is not None and ctx.db.get(Person, owner_id) is None:
            raise ServiceError(422, "owner_not_found", "That person does not exist.")
        before = item.owner_id
        item.owner_id = owner_id
        _event(
            ctx,
            "knowledge.owner_changed",
            item,
            {"from": str(before) if before else None, "to": str(owner_id) if owner_id else None},
        )
    if maintenance is not _UNSET and maintenance != item.maintenance:
        if maintenance not in MAINTENANCE:
            raise ServiceError(422, "invalid_maintenance", "Unknown maintenance strategy.")
        _event(ctx, "knowledge.maintenance_changed", item, {"from": item.maintenance, "to": maintenance})
        item.maintenance = maintenance
    if review_interval_days is not _UNSET and review_interval_days != item.review_interval_days:
        if review_interval_days is not None and not 1 <= review_interval_days <= 3650:
            raise ServiceError(422, "invalid_interval", "Review intervals are between 1 and 3650 days.")
        _event(
            ctx,
            "knowledge.review_interval_changed",
            item,
            {"from": item.review_interval_days, "to": review_interval_days},
        )
        item.review_interval_days = review_interval_days
    if was_stale and not is_stale(
        ItemFacts(item.status, None, item.maintenance, item.last_verified_at, item.review_interval_days),
        now,
        fresh,
    ):
        # Changing the schedule must not make stale knowledge current without anyone checking it.
        raise conflict(
            "reconfirm_first",
            "Its review is overdue. Confirm that it is still true before changing its review cycle.",
        )
    if topic is not _UNSET:
        new_topic = (topic or "").strip()[:120] or None
        if new_topic != item.topic:
            item.topic = new_topic
            _event(ctx, "knowledge.topic_changed", item, {"set": new_topic is not None})
    _touch(item)
    return item


def consolidate(
    ctx: Ctx, target_id: uuid.UUID, source_ids: Sequence[uuid.UUID], reason: str | None = None
) -> KnowledgeItem:
    """Fold items into a target. Each folded item is archived with a pointer to the target; its sources
    are copied to the target (marked as coming through it), so provenance is never lost. The target's
    statement is unchanged: revise it separately if the wording should change."""
    target = _load(ctx, target_id, lock=True)
    if target.status == "archived":
        raise conflict("item_archived", "Bring that statement back before merging into it.")
    ids = [i for i in dict.fromkeys(source_ids) if i != target.id]
    if not ids:
        raise ServiceError(422, "sources_required", "Choose at least one other statement to merge.")
    folded = 0
    for sid in ids:
        src = _load(ctx, sid, lock=True)
        if src.status == "archived":
            raise conflict("item_archived", f"{src.display_id} is already archived.")
        if _has_restricted_material(ctx.db, src) and not _target_restricted(ctx.db, target):
            # Folding would copy restricted provenance (notes, history links) under an item that people
            # without restricted access can read.
            raise conflict(
                "restricted_consolidation",
                f"{src.display_id} has restricted material. Consolidate it only into a restricted item.",
            )
        copies = [
            SourceRef(s.source_type, s.source_id, s.note)
            for s in ctx.db.scalars(select(KnowledgeSource).where(KnowledgeSource.item_id == src.id))
        ]
        latest = (
            ctx.db.get(KnowledgeRevision, target.latest_revision_id) if target.latest_revision_id else None
        )
        _add_sources(ctx, target, latest, [SourceRef("knowledge_item", src.id)])
        _add_sources(ctx, target, latest, copies, via_item_id=src.id)
        src.consolidated_into_id = target.id
        _status(ctx, src, "archived", "consolidated", reason)
        folded += 1
    _touch(target)
    _event(ctx, "knowledge.consolidated", target, {"folded": [str(i) for i in ids], "count": folded})
    return target


def _has_restricted_material(db: Session, item: KnowledgeItem) -> bool:
    restricted_rev = db.scalar(
        select(func.count())
        .select_from(KnowledgeRevision)
        .where(KnowledgeRevision.item_id == item.id, KnowledgeRevision.disclosure == "restricted")
    )
    if restricted_rev:
        return True
    hist = db.scalars(
        select(KnowledgeSource.source_id).where(
            KnowledgeSource.item_id == item.id, KnowledgeSource.source_type == "historical_answer"
        )
    ).all()
    return bool(_restricted_sources(db, [h for h in hist if h]))


def _target_restricted(db: Session, item: KnowledgeItem) -> bool:
    latest = db.get(KnowledgeRevision, item.latest_revision_id) if item.latest_revision_id else None
    approved = db.get(KnowledgeRevision, item.approved_revision_id) if item.approved_revision_id else None
    return all(r is None or r.disclosure == "restricted" for r in (latest, approved)) and latest is not None


# --------------------------------------------------------------------------------------------- flags


def open_flag(
    ctx: Ctx,
    item_id: uuid.UUID,
    trigger: str,
    note: str | None = None,
    evidence: dict[str, Any] | None = None,
) -> ReverificationFlag:
    if trigger not in FLAG_TRIGGERS:
        raise ServiceError(422, "invalid_trigger", "Unknown reason for flagging.")
    item = _load(ctx, item_id, lock=True)
    flag = ReverificationFlag(
        item_id=item.id,
        trigger=trigger,
        note=(note or "").strip() or None,
        evidence=evidence or {},
        opened_by=ctx.principal.person_id,
    )
    ctx.db.add(flag)
    ctx.db.flush()
    _touch(item)
    ctx.event(
        "reverification.opened",
        "knowledge_item",
        item.id,
        key=f"reverification.opened:{flag.id}",
        payload={"item_id": str(item.id), "flag_id": str(flag.id), "trigger": trigger},
    )
    return flag


def _resolve(
    ctx: Ctx, item: KnowledgeItem, flag: ReverificationFlag, resolution: str, note: str | None
) -> None:
    flag.resolved_at = utcnow()
    flag.resolution = resolution
    flag.resolved_by = ctx.principal.person_id
    if note:
        flag.note = f"{flag.note}\n{note}" if flag.note else note
    ctx.event(
        "reverification.resolved",
        "knowledge_item",
        item.id,
        key=f"reverification.resolved:{flag.id}",
        payload={
            "item_id": str(item.id),
            "flag_id": str(flag.id),
            "trigger": flag.trigger,
            "resolution": resolution,
        },
    )


def resolve_flag(ctx: Ctx, flag_id: uuid.UUID, resolution: str, note: str | None = None) -> KnowledgeItem:
    if resolution not in FLAG_RESOLUTIONS:
        raise ServiceError(422, "invalid_resolution", "Unknown resolution.")
    flag = ctx.db.get(ReverificationFlag, flag_id, with_for_update=True)
    if flag is None:
        raise not_found("Flag")
    item = _load(ctx, flag.item_id, lock=True)
    if flag.resolved_at is not None:
        raise conflict("flag_resolved", "This flag is already resolved.")
    if resolution == "verified" and (item.status != "approved" or item.approved_revision_id is None):
        raise conflict("not_approved", "Only an approved statement can be confirmed as still true.")
    _resolve(ctx, item, flag, resolution, note)
    if resolution == "verified":
        _verified(ctx, item, "flag_resolution")
    elif resolution == "suspended" and item.status == "approved":
        _status(ctx, item, "suspended", "flag_resolution", note)
    _touch(item)
    return item


# --------------------------------------------------------------------------------------------- relations


def decide_relation(
    ctx: Ctx, a_id: uuid.UUID, b_id: uuid.UUID, kind: str, note: str | None = None
) -> KnowledgeRelation:
    """Record what a person concluded about two items. Confirming a contradiction makes neither item
    usable externally while both are approved for overlapping scopes (eligibility reason
    `contradiction_unresolved`): it is surfaced, never silently tolerated."""
    if kind not in RELATION_KINDS:
        raise ServiceError(422, "invalid_relation", "Unknown relation.")
    if a_id == b_id:
        raise ServiceError(422, "same_item", "Choose two different statements.")
    a, b = sorted([_load(ctx, a_id, lock=True), _load(ctx, b_id, lock=True)], key=lambda i: str(i.id))
    for old in ctx.db.scalars(
        select(KnowledgeRelation).where(
            KnowledgeRelation.item_a_id == a.id,
            KnowledgeRelation.item_b_id == b.id,
            KnowledgeRelation.active.is_(True),
        )
    ):
        old.active = False  # one current conclusion per pair; earlier ones stay as history
    rel = KnowledgeRelation(
        item_a_id=a.id,
        item_b_id=b.id,
        kind=kind,
        note=(note or "").strip() or None,
        decided_by=ctx.principal.person_id,
    )
    ctx.db.add(rel)
    ctx.db.flush()
    for item in (a, b):
        _touch(item)
        _event(ctx, "knowledge.relation_recorded", item, {"relation_id": str(rel.id), "kind": kind})
    return rel


def withdraw_relation(ctx: Ctx, relation_id: uuid.UUID) -> None:
    rel = ctx.db.get(KnowledgeRelation, relation_id, with_for_update=True)
    if rel is None or not rel.active:
        raise not_found("Relation")
    for iid in (rel.item_a_id, rel.item_b_id):
        _load(ctx, iid)
    rel.active = False
    item = ctx.db.get(KnowledgeItem, rel.item_a_id)
    assert item is not None
    _event(ctx, "knowledge.relation_withdrawn", item, {"relation_id": str(rel.id), "kind": rel.kind})


# --------------------------------------------------------------------------------------------- grants


def grant_disclosure(
    ctx: Ctx, revision_id: uuid.UUID, questionnaire_id: uuid.UUID, reason: str | None
) -> DisclosureGrant:
    rev = ctx.db.get(KnowledgeRevision, revision_id)
    if rev is None:
        raise not_found("Version")
    item = _load(ctx, rev.item_id)
    qn = ctx.db.get(Questionnaire, questionnaire_id)
    if qn is None or qn.origin != "live":
        raise not_found("Questionnaire")
    g = DisclosureGrant(
        revision_id=rev.id,
        questionnaire_id=qn.id,
        granted_by=ctx.principal.person_id,
        reason=(reason or "").strip() or None,
    )
    ctx.db.add(g)
    ctx.db.flush()
    _event(
        ctx,
        "knowledge.disclosure_granted",
        item,
        {"revision_id": str(rev.id), "questionnaire_id": str(qn.id), "grant_id": str(g.id)},
    )
    return g


def revoke_grant(ctx: Ctx, grant_id: uuid.UUID) -> None:
    g = ctx.db.get(DisclosureGrant, grant_id, with_for_update=True)
    if g is None or g.revoked_at is not None:
        raise not_found("Grant")
    rev = ctx.db.get(KnowledgeRevision, g.revision_id)
    assert rev is not None
    item = _load(ctx, rev.item_id)
    g.revoked_at, g.revoked_by = utcnow(), ctx.principal.person_id
    _event(ctx, "knowledge.disclosure_grant_revoked", item, {"grant_id": str(g.id)})


# --------------------------------------------------------------------------------------------- persistence


PERSISTENCE = ("archive_only", "reuse_on_demand", "promote", "update_existing")


def persist_answer(
    ctx: Ctx,
    answer: AnswerVersion,
    decision: str,
    target_item_id: uuid.UUID | None = None,
    target_base_revision_id: uuid.UUID | None = None,
) -> KnowledgeItem | None:
    """Apply a completed answer's persistence decision. `archive_only` creates nothing and no maintenance
    obligation. Every other value creates a *draft*, never approved knowledge: the answer was approved for
    one questionnaire, which says nothing about reuse elsewhere."""
    if decision not in PERSISTENCE:
        raise ServiceError(422, "invalid_persistence", "Unknown persistence decision.")
    if decision == "archive_only":
        return None
    q = ctx.db.get(Question, answer.question_id)
    qn = ctx.db.get(Questionnaire, q.questionnaire_id) if q else None
    statement = answer.text.strip() or (answer.choice or "")
    if not statement:
        raise ServiceError(422, "nothing_to_keep", "The answer has no text to keep as knowledge.")
    customer = customer_key(qn.customer_ref if qn else None) or customer_key(qn.customer_name if qn else None)
    src = SourceRef("live_answer", answer.id)
    if decision == "update_existing":
        if target_item_id is None:
            raise ServiceError(422, "target_required", "Choose the statement to update.")
        item = _load(ctx, target_item_id, lock=True)
        latest = ctx.db.get(KnowledgeRevision, item.latest_revision_id)
        assert latest is not None
        if target_base_revision_id is not None and target_base_revision_id != latest.id:
            raise conflict(
                "revision_superseded",
                "The statement changed since you chose it. Look at its current version first.",
                {"latest_revision_id": str(latest.id)},
            )
        if item.approved_revision_id is not None and item.approved_revision_id != latest.id:
            raise conflict(
                "pending_revision",
                "This statement already has a version waiting for approval. Decide on that one first.",
            )
        # The answer was approved for one questionnaire: where it applies and who may receive it are
        # open questions again, so the proposal never inherits them.
        base = RevisionInput.of(latest)
        base.statement = statement
        base.applicability, base.scope_ids, base.customer_refs = "unknown", [], []
        keep_restricted = latest.disclosure == "restricted"  # never loosen a restriction by proposing
        base.disclosure = "restricted" if keep_restricted else "unknown"
        base.nda_authorization, base.nda_customer_refs = "unknown", []
        base.disclosure_restrictions = None
        _, rev = revise(ctx, item.id, latest.id, base, "Proposed from a completed answer.", sources=[src])
        _event(
            ctx,
            "knowledge.update_proposed",
            item,
            {"answer_version_id": str(answer.id), "revision_created": rev is not None},
        )
        return item
    # A case-specific answer is customer-specific until someone says otherwise: never general by default.
    inp = RevisionInput(statement=statement, applicability="unknown")
    item = create(
        ctx,
        inp,
        origin="live_answer",
        sources=[src],
        maintenance="maintained" if decision == "promote" else "on_demand",
    )
    if customer:
        item.metadata_ = {**(item.metadata_ or {}), "suggested_customer": customer}
    return item
