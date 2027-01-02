"""Authorization policies (02 §8). Deny by default; checked in the service layer and at routes.

Roles come from `people.roles`, never from an identity provider, so adding OIDC changes
authentication only.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    COMPLIANCE = "compliance"
    APPROVER = "approver"
    SME = "sme"
    VIEWER = "viewer"


class Action(StrEnum):
    ME_READ = "me.read"
    PASSWORD_CHANGE = "auth.password_change"  # noqa: S105 (action name, not a secret)
    SEARCH = "search"
    PEOPLE_READ = "people.read"
    PEOPLE_MANAGE = "people.manage"
    SCOPES_READ = "scopes.read"
    SCOPES_MANAGE = "scopes.manage"
    SETTINGS_READ = "settings.read"
    SETTINGS_MANAGE = "settings.manage"
    AUDIT_READ = "audit.read"
    JOBS_READ = "jobs.read"
    QUESTIONNAIRE_READ = "questionnaire.read"
    QUESTIONNAIRE_MANAGE = "questionnaire.manage"
    ANSWER_EDIT = "answer.edit"
    ANSWER_APPROVE = "answer.approve"
    EXPORT = "questionnaire.export"
    VALUE_ACKNOWLEDGE = "export.value_acknowledge"
    HISTORY_READ = "history.read"
    HISTORY_IMPORT = "history.import"
    CANDIDATE_REVIEW = "candidate.review"
    RESTRICTION_MARK = "history.restriction_mark"
    RESTRICTION_CLEAR = "history.restriction_clear"
    PROCESSING_READ = "processing.read"
    PROCESSING_MANAGE = "processing.manage"
    PROCESSING_RESTRICT = "processing.restrict"
    PROCESSING_HOLD = "processing.hold"
    PROCESSING_DESTINATION_MANAGE = "processing.destination_manage"
    KNOWLEDGE_READ = "knowledge.read"
    KNOWLEDGE_EDIT = "knowledge.edit"
    KNOWLEDGE_APPROVE = "knowledge.approve"
    KNOWLEDGE_SUSPEND = "knowledge.suspend"
    KNOWLEDGE_RETIRE = "knowledge.retire"
    AI_GENERATE = "ai.generate"


ANY_AUTHENTICATED = frozenset(Role)
# Actions on one's own session and credentials need no role: a person with no roles can still sign out.
SELF_SERVICE = frozenset({Action.ME_READ, Action.PASSWORD_CHANGE})
STAFF = frozenset({Role.ADMIN, Role.COMPLIANCE, Role.APPROVER, Role.VIEWER})

POLICY: dict[Action, frozenset[Role]] = {
    Action.ME_READ: ANY_AUTHENTICATED,
    Action.PASSWORD_CHANGE: ANY_AUTHENTICATED,
    # Every section of a search checks its own right as well.
    Action.SEARCH: ANY_AUTHENTICATED,
    Action.PEOPLE_READ: frozenset({Role.ADMIN, Role.COMPLIANCE, Role.APPROVER}),
    Action.PEOPLE_MANAGE: frozenset({Role.ADMIN}),
    Action.SCOPES_READ: STAFF,
    Action.SCOPES_MANAGE: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    Action.SETTINGS_READ: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    Action.SETTINGS_MANAGE: frozenset({Role.ADMIN}),
    Action.AUDIT_READ: frozenset({Role.ADMIN}),
    Action.JOBS_READ: frozenset({Role.ADMIN}),
    # M2. SMEs answer through their own inbox (M6), not the workspace.
    Action.QUESTIONNAIRE_READ: STAFF,
    Action.QUESTIONNAIRE_MANAGE: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    Action.ANSWER_EDIT: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    Action.ANSWER_APPROVE: frozenset({Role.ADMIN, Role.COMPLIANCE, Role.APPROVER}),
    Action.EXPORT: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    # R1: formula-like values and internal-reference overrides need an approver or admin (11 §5.5).
    Action.VALUE_ACKNOWLEDGE: frozenset({Role.ADMIN, Role.APPROVER}),
    # M3. Historical material and candidates also need the explicit curation grant (GRANTS below):
    # a role alone never opens the historical corpus (M3.1 completion). Restricted content further
    # needs the restricted-access grant (see sqp.history.restriction).
    Action.HISTORY_READ: STAFF,
    Action.HISTORY_IMPORT: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    # Accepting a candidate is not approval of knowledge (M4) and never authorizes disclosure.
    Action.CANDIDATE_REVIEW: frozenset({Role.ADMIN, Role.COMPLIANCE, Role.APPROVER}),
    # Marking material restricted only narrows access, so any curator who can review may do it.
    Action.RESTRICTION_MARK: frozenset({Role.ADMIN, Role.COMPLIANCE, Role.APPROVER}),
    # Clearing a restriction widens access: it needs restricted access as well (GRANTS) and a reason.
    Action.RESTRICTION_CLEAR: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    # D27 (docs/12). Administering external processing needs the explicit processing grant (GRANTS).
    Action.PROCESSING_READ: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    Action.PROCESSING_MANAGE: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    # Restricting (suspending processing, rejecting a pending expansion, revoking a source or record
    # authorization) only narrows what may leave the deployment, so it needs no processing-specific
    # grant. It still needs an administrative role; reversing it needs PROCESSING_MANAGE (12 §6).
    Action.PROCESSING_RESTRICT: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    # A hold narrows processing of records the person can see (curation grant).
    Action.PROCESSING_HOLD: frozenset({Role.ADMIN, Role.COMPLIANCE, Role.APPROVER}),
    # Configuring a destination (provider, model, credential reference) authorizes nothing: any change
    # lapses the policy's authorization of that destination.
    Action.PROCESSING_DESTINATION_MANAGE: frozenset({Role.ADMIN}),
    # M4 (docs/13). Reading approved knowledge is staff-wide; `restricted` statements additionally need the
    # restricted-access grant, and historical provenance the curation grant (checked in the service).
    Action.KNOWLEDGE_READ: STAFF,
    # Creating and revising drafts, metadata, consolidation, relations, flags. Drafting from historical
    # material also needs the curation grant (service).
    Action.KNOWLEDGE_EDIT: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    # Factual-accuracy and disclosure decisions, reconfirmation, reinstatement and disclosure grants. The
    # same person may make both decisions unless separation is configured (D7).
    Action.KNOWLEDGE_APPROVE: frozenset({Role.ADMIN, Role.COMPLIANCE, Role.APPROVER}),
    # Suspension only narrows use, so approvers may do it at once; reinstatement needs KNOWLEDGE_APPROVE.
    Action.KNOWLEDGE_SUSPEND: frozenset({Role.ADMIN, Role.COMPLIANCE, Role.APPROVER}),
    # Retiring (archive) and bringing items back.
    Action.KNOWLEDGE_RETIRE: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    # M5. Starting AI drafting for a live questionnaire: the people who edit answers. Whether anything
    # may be sent to a provider is decided separately, per request, by the D27 boundary.
    Action.AI_GENERATE: frozenset({Role.ADMIN, Role.COMPLIANCE}),
}

assert set(POLICY) == set(Action), "every action needs an explicit policy"


class Grant(StrEnum):
    """Per-person grants, set explicitly by an administrator and never implied by a role."""

    CURATION = "curation"  # see historical source material and unverified candidates
    RESTRICTED = "restricted"  # see content marked or classified as restricted
    PROCESSING = "processing"  # administer external AI processing authorization (D27)


# Actions that need grants in addition to a role. A classifier never grants anything: it can only
# restrict further.
GRANTS: dict[Action, frozenset[Grant]] = {
    Action.HISTORY_READ: frozenset({Grant.CURATION}),
    Action.HISTORY_IMPORT: frozenset({Grant.CURATION}),
    Action.CANDIDATE_REVIEW: frozenset({Grant.CURATION}),
    Action.RESTRICTION_MARK: frozenset({Grant.CURATION}),
    Action.RESTRICTION_CLEAR: frozenset({Grant.CURATION, Grant.RESTRICTED}),
    Action.PROCESSING_READ: frozenset({Grant.PROCESSING}),
    Action.PROCESSING_MANAGE: frozenset({Grant.PROCESSING}),
    Action.PROCESSING_HOLD: frozenset({Grant.CURATION}),
}


@dataclass(frozen=True)
class Principal:
    person_id: uuid.UUID
    display_name: str
    roles: frozenset[Role]
    restricted_access: bool = False
    curation_access: bool = False
    processing_access: bool = False
    session_id: uuid.UUID | None = None
    provider: str = "local"
    must_change_password: bool = False
    grants: frozenset[str] = field(default_factory=frozenset)


def can(principal: Principal | None, action: Action) -> bool:
    if principal is None:
        return False
    allowed = POLICY.get(action)
    if allowed is None:  # unreachable by the assert above; deny by default regardless
        return False
    if action in SELF_SERVICE:
        return True
    return bool(principal.roles & allowed) and GRANTS.get(action, frozenset()) <= held_grants(principal)


def held_grants(principal: Principal) -> frozenset[Grant]:
    held = set()
    if principal.curation_access:
        held.add(Grant.CURATION)
    if principal.restricted_access:
        held.add(Grant.RESTRICTED)
    if principal.processing_access:
        held.add(Grant.PROCESSING)
    return frozenset(held)


def parse_roles(values: list[str]) -> frozenset[Role]:
    out = set()
    for v in values:
        try:
            out.add(Role(v))
        except ValueError:
            continue  # unknown role strings grant nothing
    return frozenset(out)
