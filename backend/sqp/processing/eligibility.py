"""Processing eligibility: a pure function from a snapshot of authorization state to a decision (D27).

No database, no network, no clock. `sqp.processing.boundary` builds the snapshot and is the only
caller in the product. See docs/12-data-processing-policy.md §5.2 for the rules in order.

Principles enforced here:
- every required authorization defaults to absent, and absent means not eligible;
- sensitivity classification only subtracts: no flag, or no classification, never authorizes;
- every base source of every item must be eligible (derived content never gains rights);
- explicit holds and manual restrictions override every authorization.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class Mode(StrEnum):
    DISABLED = "disabled"
    EXPLICIT_RECORDS = "explicit_records"
    AUTHORIZED_SOURCES = "authorized_sources"


class Workload(StrEnum):
    NORMALIZATION = "normalization"
    EMBEDDINGS = "embeddings"
    INTERPRETATION = "interpretation"
    GENERATION = "generation"
    VALIDATION = "validation"
    SME_TRANSLATION = "sme_translation"


class Sensitivity(StrEnum):
    WITHHOLD_FLAGGED = "withhold_flagged"  # flagged or unclassified answers stay local
    NOT_APPLIED = "not_applied"  # flags do not affect processing (they still affect access and review)


class Identifiers(StrEnum):
    PSEUDONYMIZE = "pseudonymize"
    ORIGINAL = "original"


class Reason(StrEnum):
    # Request level
    ENVIRONMENT_MISMATCH = "environment_mismatch"
    POLICY_MISSING = "policy_missing"
    PROCESSING_DISABLED = "processing_disabled"
    DESTINATION_UNKNOWN = "destination_unknown"
    DESTINATION_DISABLED = "destination_disabled"
    DESTINATION_UNAUTHORIZED = "destination_unauthorized"
    DESTINATION_CONFIG_CHANGED = "destination_config_changed"
    WORKLOAD_UNAUTHORIZED = "workload_unauthorized"
    NO_ITEMS = "no_items"
    ITEMS_INELIGIBLE = "items_ineligible"
    # Item level
    RECORD_MISSING = "record_missing"
    HELD = "held"
    ACCESS_RESTRICTED = "access_restricted"
    RECORD_UNAUTHORIZED = "record_unauthorized"
    RECORD_CHANGED = "record_changed"
    RECORD_REVOKED = "record_revoked"
    TEXT_NOT_AUTHORIZED = "text_not_authorized"
    EXCLUDED_BY_POLICY = "excluded_by_policy"
    SOURCE_UNAUTHORIZED = "source_unauthorized"
    SOURCE_REVOKED = "source_revoked"
    SOURCE_WORKLOAD = "source_workload"
    SENSITIVITY_WITHHELD = "sensitivity_withheld"
    UNCLASSIFIED = "unclassified"
    EXCERPT_MISMATCH = "excerpt_mismatch"
    PROVENANCE_MISSING = "provenance_missing"
    METADATA_FIELD = "metadata_field"


Subject = tuple[str, str]  # (kind, id)

# Who may see a statement and whether AI may read it are two decisions. The second is made in the policy, for
# approved statements as a whole. These are the classes it can leave out, and the ones it never covers.
EXCLUDABLE = ("nda", "internal")
NEVER_COVERED = frozenset({"restricted", "unknown"})


@dataclass(frozen=True)
class DestinationGrant:
    workloads: frozenset[str]
    config_digest: str


@dataclass(frozen=True)
class PolicyState:
    version: int
    mode: Mode
    sensitivity: Sensitivity = Sensitivity.WITHHOLD_FLAGGED
    identifiers: Identifiers = Identifiers.PSEUDONYMIZE
    destinations: Mapping[str, DestinationGrant] = field(default_factory=dict)
    # Kind -> workloads authorized for every record of the kind ("knowledge", "questionnaire",
    # "import_batch"), in authorized_sources mode only. Revocations and holds win over it.
    standing: Mapping[str, frozenset[str]] = field(default_factory=dict)
    # Classes of approved statements the standing authorization of "knowledge" leaves out.
    knowledge_excluded: frozenset[str] = frozenset({"internal"})
    # Since when each of them has been left out without a break. Allowing one statement is an exception
    # to that only if it came later: an older permission must not outlive the decision to leave them out.
    excluded_since: Mapping[str, datetime] = field(default_factory=dict)


@dataclass(frozen=True)
class DestinationState:
    id: str
    enabled: bool
    config_digest: str


@dataclass(frozen=True)
class SourceAuth:
    authorized: bool  # False: revoked
    workloads: frozenset[str] | None  # None: every workload the policy authorizes


@dataclass(frozen=True)
class RecordAuth:
    authorized: bool
    content_digest: str
    at: datetime | None = None


@dataclass(frozen=True)
class BaseRecord:
    """A base source (question, answer version or questionnaire metadata) with its ancestry.

    `digest` is None when the record does not exist. `flags` are the uncleared restricting flags of an
    answer version; None means not classified. Only answer versions are classified; other kinds pass
    `flags=frozenset()` and are not subject to sensitivity withholding."""

    kind: str
    id: str
    digest: str | None
    lineage: tuple[Subject, ...]  # the record itself first, then its ancestors (for holds)
    questionnaire_id: str | None
    batch_id: str | None
    flags: frozenset[str] | None = frozenset()
    manual_restricted: bool = False
    # Knowledge statements only. `approved`: this is the wording in force, or it was folded into it. Only
    # approved statements are covered by a standing authorization, minus the classes the policy leaves out.
    approved: bool = False
    disclosure: str = "unknown"


@dataclass(frozen=True)
class ItemState:
    """One content item of a request, resolved to every base source it derives from."""

    kind: str
    id: str
    digest: str | None
    bases: tuple[BaseRecord, ...]
    hold_subjects: tuple[Subject, ...] = ()  # derived-artifact subjects (proposal, cluster, parents)
    integrity: Reason | None = None
    # Classification of the item's own text (a reviewer-written candidate statement); None = unclassified.
    flags: frozenset[str] | None = frozenset()
    manual_restricted: bool = False
    # Text written by a person rather than taken from the sources (an edited candidate statement). In
    # explicit_records mode only individually authorized records may be sent, so such text is refused.
    unpinned_text: bool = False


@dataclass(frozen=True)
class Snapshot:
    workload: str
    destination_id: str
    environment_ok: bool
    policy: PolicyState | None
    destination: DestinationState | None
    items: tuple[ItemState, ...]
    holds: frozenset[Subject] = frozenset()  # subjects with an active hold
    source_auths: Mapping[Subject, SourceAuth] = field(default_factory=dict)
    record_auths: Mapping[Subject, RecordAuth] = field(default_factory=dict)


@dataclass(frozen=True)
class ItemDecision:
    kind: str
    id: str
    digest: str | None
    reasons: tuple[Reason, ...]

    @property
    def eligible(self) -> bool:
        return not self.reasons


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reasons: tuple[Reason, ...]
    items: tuple[ItemDecision, ...]
    policy_version: int | None


def _request_reasons(s: Snapshot) -> list[Reason]:
    out: list[Reason] = []
    if not s.environment_ok:
        out.append(Reason.ENVIRONMENT_MISMATCH)
    p = s.policy
    if p is None:
        out.append(Reason.POLICY_MISSING)
        return out
    if p.mode is Mode.DISABLED:
        out.append(Reason.PROCESSING_DISABLED)
        return out
    d = s.destination
    if d is None:
        out.append(Reason.DESTINATION_UNKNOWN)
        return out
    if not d.enabled:
        out.append(Reason.DESTINATION_DISABLED)
    grant = p.destinations.get(s.destination_id)
    if grant is None:
        out.append(Reason.DESTINATION_UNAUTHORIZED)
        return out
    if grant.config_digest != d.config_digest:
        out.append(Reason.DESTINATION_CONFIG_CHANGED)
    if s.workload not in grant.workloads:
        out.append(Reason.WORKLOAD_UNAUTHORIZED)
    return out


def _source_reasons(b: BaseRecord, s: Snapshot, p: PolicyState) -> list[Reason]:
    """Authorization of one base source under `authorized_sources`: questionnaire or batch level."""
    levels = {
        "questionnaire": s.source_auths.get(("questionnaire", b.questionnaire_id))
        if b.questionnaire_id
        else None,
        "import_batch": s.source_auths.get(("import_batch", b.batch_id)) if b.batch_id else None,
    }
    if any(a is not None and not a.authorized for a in levels.values()):
        return [Reason.SOURCE_REVOKED]  # a revocation at either level wins
    allowed = {
        kind: a.workloads is None or s.workload in a.workloads for kind, a in levels.items() if a is not None
    }
    # A standing authorization works at the level a source belongs to: the import for past answers, the
    # questionnaire for live ones. It adds workloads at that level; a narrower authorization of one
    # questionnaire inside an import still bounds it.
    own = "import_batch" if b.batch_id else "questionnaire"
    if s.workload in p.standing.get(own, frozenset()):
        allowed[own] = True
    if not allowed:
        return [Reason.SOURCE_UNAUTHORIZED]
    # Every level present bounds the workloads: a narrower questionnaire authorization restricts a broader
    # batch authorization, and never the reverse.
    if not all(allowed.values()):
        return [Reason.SOURCE_WORKLOAD]
    out: list[Reason] = []
    if p.sensitivity is Sensitivity.WITHHOLD_FLAGGED and b.kind == "answer_version":
        if b.flags is None:
            out.append(Reason.UNCLASSIFIED)
        elif b.flags:
            out.append(Reason.SENSITIVITY_WITHHELD)
    return out


def left_out(disclosure: str, excluded: frozenset[str]) -> Reason | None:
    """Why a policy that covers approved statements does not cover this one."""
    if disclosure in excluded:
        return Reason.EXCLUDED_BY_POLICY
    if disclosure in NEVER_COVERED or disclosure not in ("external", *EXCLUDABLE):
        return Reason.RECORD_UNAUTHORIZED
    return None


def is_exception(disclosure: str, at: datetime | None, since: Mapping[str, datetime]) -> bool:
    """Whether allowing one statement at that time was an exception to a policy that leaves its kind out."""
    began = since.get(disclosure)
    return began is None or (at is not None and at >= began)


def _base_reasons(b: BaseRecord, s: Snapshot, p: PolicyState | None) -> list[Reason]:
    if b.digest is None:
        return [Reason.RECORD_MISSING]
    out: list[Reason] = []
    if any(subject in s.holds for subject in b.lineage):
        out.append(Reason.HELD)
    if b.manual_restricted:
        out.append(Reason.ACCESS_RESTRICTED)
    if p is None or p.mode is Mode.DISABLED:
        return out  # the request-level reason already denies; nothing below can authorize
    ra = s.record_auths.get((b.kind, b.id))
    if b.kind == "knowledge_revision":
        # A curated statement has no import batch: it is authorized individually, at its current text, in
        # every active mode, or by the policy's standing authorization of approved statements. Being cleared
        # for customers authorizes nothing by itself. Its sources are separate bases and must be eligible too.
        standing = (
            p.mode is Mode.AUTHORIZED_SOURCES
            and b.approved
            and s.workload in p.standing.get("knowledge", frozenset())
        )
        if left_out(b.disclosure, frozenset()) is not None:
            out.append(Reason.RECORD_UNAUTHORIZED)  # restricted or undecided: no permission covers it
            return out
        # A kind that is left out is left out in every mode, also where statements are allowed one by one.
        excluded = left_out(b.disclosure, p.knowledge_excluded)
        if ra is not None and not ra.authorized:
            out.append(Reason.RECORD_UNAUTHORIZED)
        elif excluded is not None and (ra is None or not is_exception(b.disclosure, ra.at, p.excluded_since)):
            out.append(excluded)
        elif standing and excluded is None:
            pass
        elif ra is None:
            out.append(Reason.RECORD_UNAUTHORIZED)
        elif ra.content_digest != b.digest:
            out.append(Reason.RECORD_CHANGED)
        return out
    source_revoked = any(
        a is not None and not a.authorized
        for a in (
            s.source_auths.get(("questionnaire", b.questionnaire_id)) if b.questionnaire_id else None,
            s.source_auths.get(("import_batch", b.batch_id)) if b.batch_id else None,
        )
    )
    if p.mode is Mode.EXPLICIT_RECORDS:
        if ra is None or not ra.authorized:
            out.append(Reason.RECORD_UNAUTHORIZED)
        elif ra.content_digest != b.digest:
            out.append(Reason.RECORD_CHANGED)
        if source_revoked:  # revocations restrict in every mode
            out.append(Reason.SOURCE_REVOKED)
    elif p.mode is Mode.AUTHORIZED_SOURCES:
        out.extend(_source_reasons(b, s, p))
        if ra is not None and not ra.authorized:  # revocations restrict in every mode
            out.append(Reason.RECORD_REVOKED)
    else:  # pragma: no cover - exhaustive over Mode; unknown modes authorize nothing
        out.append(Reason.PROCESSING_DISABLED)
    return out


def _item(it: ItemState, s: Snapshot) -> ItemDecision:
    reasons: list[Reason] = []
    if it.integrity is not None:
        reasons.append(it.integrity)
    if it.digest is None and Reason.RECORD_MISSING not in reasons:
        reasons.append(Reason.RECORD_MISSING)
    if not it.bases:
        reasons.append(Reason.PROVENANCE_MISSING)
    if any(subject in s.holds for subject in it.hold_subjects):
        reasons.append(Reason.HELD)
    p = s.policy
    if it.manual_restricted:
        reasons.append(Reason.ACCESS_RESTRICTED)
    if p is not None and p.mode is Mode.AUTHORIZED_SOURCES and p.sensitivity is Sensitivity.WITHHOLD_FLAGGED:
        if it.flags is None:
            reasons.append(Reason.UNCLASSIFIED)
        elif it.flags:
            reasons.append(Reason.SENSITIVITY_WITHHELD)
    if p is not None and p.mode is Mode.EXPLICIT_RECORDS and it.unpinned_text:
        reasons.append(Reason.TEXT_NOT_AUTHORIZED)
    for b in it.bases:
        for r in _base_reasons(b, s, s.policy):
            if r not in reasons:
                reasons.append(r)
    return ItemDecision(it.kind, it.id, it.digest, tuple(reasons))


def evaluate(s: Snapshot) -> Decision:
    reasons = _request_reasons(s)
    items = tuple(_item(it, s) for it in s.items)
    if not items:
        reasons.append(Reason.NO_ITEMS)
    if any(not i.eligible for i in items):
        reasons.append(Reason.ITEMS_INELIGIBLE)
    return Decision(
        allowed=not reasons,
        reasons=tuple(reasons),
        items=items,
        policy_version=s.policy.version if s.policy else None,
    )
