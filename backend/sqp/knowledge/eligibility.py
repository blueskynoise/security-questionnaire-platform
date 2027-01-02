"""Eligibility of a knowledge revision for external use in one questionnaire (docs/03 §4, D7, D8, A9).

A pure function over facts: no database, no clock (the caller passes `now`). One implementation, used by
retrieval, insertion, answer approval and the API; the truth-table test is exhaustive over its inputs.

Every failing reason is returned, so the interface can say *all* of what stands in the way. Unknown
values never authorize: unknown disclosure, NDA authorization, applicability, customer or scope each
deny on their own, and a missing verification date means stale.

This decides **disclosure** eligibility only. Internal access is checked by the caller (`can_view`), and
external AI processing is decided separately by the D27 boundary: none of the three implies another.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class Reason(StrEnum):
    NOT_APPROVED = "not_approved"  # item is not in the approved state (draft, suspended, archived...)
    NOT_CURRENT_REVISION = "not_current_revision"  # an older or newer revision than the one in force
    ACCURACY_UNAPPROVED = "accuracy_unapproved"
    DISCLOSURE_UNAPPROVED = "disclosure_unapproved"
    SEPARATION_REQUIRED = "separation_required"  # both approvals by one person while separation is on
    DISCLOSURE_UNKNOWN = "disclosure_unknown"
    NOT_EXTERNAL = "not_external"  # internal or restricted
    NDA_REQUIRED = "nda_required"
    NDA_AUTHORIZATION_UNKNOWN = "nda_authorization_unknown"
    NDA_CUSTOMER_NOT_AUTHORIZED = "nda_customer_not_authorized"
    NDA_GRANT_REQUIRED = "nda_grant_required"
    RESTRICTION_GRANT_REQUIRED = "restriction_grant_required"
    APPLICABILITY_UNKNOWN = "applicability_unknown"
    CUSTOMER_UNKNOWN = "customer_unknown"
    CUSTOMER_MISMATCH = "customer_mismatch"
    QUESTIONNAIRE_SCOPE_UNKNOWN = "questionnaire_scope_unknown"
    SCOPE_MISMATCH = "scope_mismatch"
    NEEDS_REVERIFICATION = "needs_reverification"  # an open reverification flag
    CONTRADICTION_UNRESOLVED = "contradiction_unresolved"
    STALE = "stale"


# What permission for one questionnaire settles. Nothing else that blocks a statement can be waved through.
GRANTABLE = frozenset(
    {Reason.NDA_CUSTOMER_NOT_AUTHORIZED, Reason.NDA_GRANT_REQUIRED, Reason.RESTRICTION_GRANT_REQUIRED}
)

# Plain-language labels for the interface (badges show text, never color alone).
LABELS: dict[Reason, str] = {
    Reason.NOT_APPROVED: "Not approved",
    Reason.NOT_CURRENT_REVISION: "Not the approved version",
    Reason.ACCURACY_UNAPPROVED: "Not confirmed as accurate",
    Reason.DISCLOSURE_UNAPPROVED: "Not confirmed as OK to share",
    Reason.SEPARATION_REQUIRED: "Needs a second approver",
    Reason.DISCLOSURE_UNKNOWN: "Sharing not decided",
    Reason.NOT_EXTERNAL: "Internal only",
    Reason.NDA_REQUIRED: "Needs an NDA",
    Reason.NDA_AUTHORIZATION_UNKNOWN: "NDA customers not decided",
    Reason.NDA_CUSTOMER_NOT_AUTHORIZED: "Not for this customer's NDA",
    Reason.NDA_GRANT_REQUIRED: "Needs permission for this questionnaire",
    Reason.RESTRICTION_GRANT_REQUIRED: "Conditions apply: needs permission",
    Reason.APPLICABILITY_UNKNOWN: "Where it applies is not decided",
    Reason.CUSTOMER_UNKNOWN: "Customer unknown",
    Reason.CUSTOMER_MISMATCH: "Other customer only",
    Reason.QUESTIONNAIRE_SCOPE_UNKNOWN: "Products of this questionnaire not known",
    Reason.SCOPE_MISMATCH: "Different scope",
    Reason.NEEDS_REVERIFICATION: "Flagged, needs checking",
    Reason.CONTRADICTION_UNRESOLVED: "Unresolved contradiction",
    Reason.STALE: "Review overdue",
}


@dataclass(frozen=True)
class FreshnessPolicy:
    on_demand_days: int = 365
    maintained_days: int = 180


@dataclass(frozen=True)
class ApprovalPolicy:
    separate_approvers: bool = False
    separate_for_disclosure: frozenset[str] = frozenset()  # disclosure classes needing two people


@dataclass(frozen=True)
class RevisionFacts:
    id: str
    disclosure: str = "unknown"
    nda_authorization: str = "unknown"
    nda_customer_refs: frozenset[str] = frozenset()
    has_restrictions: bool = False
    applicability: str = "unknown"
    scope_ids: frozenset[str] = frozenset()
    customer_refs: frozenset[str] = frozenset()
    # People whose *latest* decision of each kind on this revision is "approved".
    accuracy_approvers: frozenset[str] = frozenset()
    disclosure_approvers: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ItemFacts:
    status: str
    approved_revision_id: str | None
    maintenance: str = "on_demand"
    last_verified_at: datetime | None = None
    review_interval_days: int | None = None
    open_flags: int = 0
    # A confirmed contradiction with another *approved* item whose scope overlaps this revision's.
    blocking_contradiction: bool = False


@dataclass(frozen=True)
class QuestionnaireFacts:
    customer_key: str | None  # normalized customer reference, or None when unknown
    nda_in_place: str = "unknown"  # yes | no | unknown
    scope_ids: frozenset[str] = frozenset()
    granted_revision_ids: frozenset[str] = frozenset()  # unrevoked disclosure grants


@dataclass(frozen=True)
class Eligibility:
    reasons: tuple[Reason, ...]

    @property
    def eligible(self) -> bool:
        return not self.reasons

    @property
    def labels(self) -> list[str]:
        return [LABELS[r] for r in self.reasons]


def customer_key(value: str | None) -> str | None:
    """The normalized form customers are compared in. Empty means unknown."""
    if value is None:
        return None
    key = " ".join(value.split()).casefold()
    return key or None


def effective_interval_days(item: ItemFacts, policy: FreshnessPolicy) -> int:
    if item.review_interval_days:
        return item.review_interval_days
    return policy.maintained_days if item.maintenance == "maintained" else policy.on_demand_days


def review_due_at(item: ItemFacts, policy: FreshnessPolicy) -> datetime | None:
    """When the item becomes stale; None when it has never been verified (it is stale already)."""
    if item.last_verified_at is None:
        return None
    return item.last_verified_at + timedelta(days=effective_interval_days(item, policy))


def is_stale(item: ItemFacts, now: datetime, policy: FreshnessPolicy) -> bool:
    due = review_due_at(item, policy)
    return due is None or now > due


def can_view(disclosure: str, restricted_access: bool) -> bool:
    """Internal access: a `restricted` statement is visible only with the restricted-access grant."""
    return disclosure != "restricted" or restricted_access


def separation_satisfied(rev: RevisionFacts, policy: ApprovalPolicy) -> bool:
    if not (policy.separate_approvers or rev.disclosure in policy.separate_for_disclosure):
        return True
    return any(a != d for a in rev.accuracy_approvers for d in rev.disclosure_approvers)


def evaluate(
    rev: RevisionFacts,
    item: ItemFacts,
    qn: QuestionnaireFacts,
    now: datetime,
    freshness: FreshnessPolicy,
    approvals: ApprovalPolicy,
) -> Eligibility:
    out: list[Reason] = []
    if item.status != "approved":
        out.append(Reason.NOT_APPROVED)
    if item.approved_revision_id != rev.id:
        out.append(Reason.NOT_CURRENT_REVISION)
    if not rev.accuracy_approvers:
        out.append(Reason.ACCURACY_UNAPPROVED)
    if not rev.disclosure_approvers:
        out.append(Reason.DISCLOSURE_UNAPPROVED)
    if rev.accuracy_approvers and rev.disclosure_approvers and not separation_satisfied(rev, approvals):
        out.append(Reason.SEPARATION_REQUIRED)

    granted = rev.id in qn.granted_revision_ids
    if rev.disclosure == "unknown":
        out.append(Reason.DISCLOSURE_UNKNOWN)
    elif rev.disclosure in ("internal", "restricted"):
        out.append(Reason.NOT_EXTERNAL)
    elif rev.disclosure == "nda":  # D8: an NDA alone authorizes nothing
        if qn.nda_in_place != "yes":
            out.append(Reason.NDA_REQUIRED)
        if rev.nda_authorization == "unknown":
            out.append(Reason.NDA_AUTHORIZATION_UNKNOWN)
        elif rev.nda_authorization == "listed_customers":
            if (qn.customer_key is None or qn.customer_key not in rev.nda_customer_refs) and not granted:
                out.append(Reason.NDA_CUSTOMER_NOT_AUTHORIZED)
        elif rev.nda_authorization == "case_by_case" and not granted:
            out.append(Reason.NDA_GRANT_REQUIRED)
    elif rev.disclosure != "external":  # an unrecognized class authorizes nothing
        out.append(Reason.DISCLOSURE_UNKNOWN)
    if rev.has_restrictions and not granted:
        out.append(Reason.RESTRICTION_GRANT_REQUIRED)

    if rev.applicability == "unknown":
        out.append(Reason.APPLICABILITY_UNKNOWN)
    elif rev.applicability == "scoped":
        if not qn.scope_ids:
            out.append(Reason.QUESTIONNAIRE_SCOPE_UNKNOWN)
        elif not qn.scope_ids <= rev.scope_ids:
            out.append(Reason.SCOPE_MISMATCH)
    elif rev.applicability == "customer_specific":
        if qn.customer_key is None:
            out.append(Reason.CUSTOMER_UNKNOWN)
        elif qn.customer_key not in rev.customer_refs:
            out.append(Reason.CUSTOMER_MISMATCH)
    elif rev.applicability != "general":
        out.append(Reason.APPLICABILITY_UNKNOWN)

    if item.open_flags:
        out.append(Reason.NEEDS_REVERIFICATION)
    if item.blocking_contradiction:
        out.append(Reason.CONTRADICTION_UNRESOLVED)
    if is_stale(item, now, freshness):
        out.append(Reason.STALE)
    return Eligibility(tuple(out))
