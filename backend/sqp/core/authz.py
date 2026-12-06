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


ANY_AUTHENTICATED = frozenset(Role)
# Actions on one's own session and credentials need no role: a person with no roles can still sign out.
SELF_SERVICE = frozenset({Action.ME_READ, Action.PASSWORD_CHANGE})
STAFF = frozenset({Role.ADMIN, Role.COMPLIANCE, Role.APPROVER, Role.VIEWER})

POLICY: dict[Action, frozenset[Role]] = {
    Action.ME_READ: ANY_AUTHENTICATED,
    Action.PASSWORD_CHANGE: ANY_AUTHENTICATED,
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
    # M3. Reading history and the review queue; restricted content is further limited (see sqp.history).
    Action.HISTORY_READ: STAFF,
    Action.HISTORY_IMPORT: frozenset({Role.ADMIN, Role.COMPLIANCE}),
    # Accepting a candidate is not approval of knowledge (M4) and never authorizes disclosure.
    Action.CANDIDATE_REVIEW: frozenset({Role.ADMIN, Role.COMPLIANCE, Role.APPROVER}),
}

assert set(POLICY) == set(Action), "every action needs an explicit policy"


@dataclass(frozen=True)
class Principal:
    person_id: uuid.UUID
    display_name: str
    roles: frozenset[Role]
    restricted_access: bool = False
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
    return bool(principal.roles & allowed)


def parse_roles(values: list[str]) -> frozenset[Role]:
    out = set()
    for v in values:
        try:
            out.add(Role(v))
        except ValueError:
            continue  # unknown role strings grant nothing
    return frozenset(out)
