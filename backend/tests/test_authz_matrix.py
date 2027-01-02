"""INV-19: every API route declares an action or is explicitly public, and the policy is enforced."""

from __future__ import annotations

import re
import uuid

import pytest

from sqp.api.deps import route_declarations
from sqp.core.authz import GRANTS, POLICY, Action, Principal, Role, can
from tests.conftest import create_login_person, login, login_ready, new_client

# The reviewed contract. Adding or changing a route without updating this table fails the test.
EXPECTED: dict[tuple[str, str], str] = {
    ("GET", "/api/health"): "public",
    ("GET", "/api/setup"): "public",
    ("POST", "/api/setup"): "public",
    ("GET", "/api/auth/session"): "public",
    ("POST", "/api/auth/login"): "public",
    ("POST", "/api/auth/logout"): Action.ME_READ,
    ("POST", "/api/auth/password"): Action.PASSWORD_CHANGE,
    ("GET", "/api/people"): Action.PEOPLE_READ,
    ("POST", "/api/people"): Action.PEOPLE_MANAGE,
    ("PATCH", "/api/people/{person_id}"): Action.PEOPLE_MANAGE,
    ("GET", "/api/scopes"): Action.SCOPES_READ,
    ("POST", "/api/scopes"): Action.SCOPES_MANAGE,
    ("PATCH", "/api/scopes/{scope_id}"): Action.SCOPES_MANAGE,
    ("GET", "/api/settings"): Action.SETTINGS_READ,
    ("PATCH", "/api/settings"): Action.SETTINGS_MANAGE,
    ("GET", "/api/branding"): Action.SETTINGS_READ,
    ("PUT", "/api/branding"): Action.SETTINGS_MANAGE,
    ("POST", "/api/branding/preview"): Action.SETTINGS_MANAGE,
    ("POST", "/api/branding/assets"): Action.SETTINGS_MANAGE,
    # The sign-in page is branded, so these are readable by anyone.
    ("GET", "/api/branding/theme.css"): "public",
    ("GET", "/api/branding/icon"): "public",
    ("GET", "/api/branding/assets/{sha256}"): "public",
    ("GET", "/api/audit/events"): Action.AUDIT_READ,
    ("GET", "/api/jobs/summary"): Action.JOBS_READ,
    ("POST", "/api/imports"): Action.QUESTIONNAIRE_MANAGE,
    ("GET", "/api/imports"): Action.QUESTIONNAIRE_READ,
    ("GET", "/api/imports/{document_id}"): Action.QUESTIONNAIRE_MANAGE,
    ("POST", "/api/imports/{document_id}/preview"): Action.QUESTIONNAIRE_MANAGE,
    ("POST", "/api/imports/{document_id}/confirm"): Action.QUESTIONNAIRE_MANAGE,
    ("GET", "/api/questionnaires"): Action.QUESTIONNAIRE_READ,
    ("POST", "/api/questionnaires"): Action.QUESTIONNAIRE_MANAGE,
    ("GET", "/api/questionnaires/{questionnaire_id}"): Action.QUESTIONNAIRE_READ,
    ("PATCH", "/api/questionnaires/{questionnaire_id}"): Action.QUESTIONNAIRE_MANAGE,
    ("POST", "/api/questionnaires/{questionnaire_id}/complete"): Action.QUESTIONNAIRE_MANAGE,
    ("POST", "/api/questionnaires/{questionnaire_id}/reopen"): Action.QUESTIONNAIRE_MANAGE,
    ("GET", "/api/questionnaires/{questionnaire_id}/questions"): Action.QUESTIONNAIRE_READ,
    ("POST", "/api/questionnaires/{questionnaire_id}/questions"): Action.QUESTIONNAIRE_MANAGE,
    ("POST", "/api/questionnaires/{questionnaire_id}/questions/bulk"): Action.QUESTIONNAIRE_MANAGE,
    ("POST", "/api/questionnaires/{questionnaire_id}/statuses"): Action.ANSWER_EDIT,
    ("POST", "/api/questionnaires/{questionnaire_id}/approvals"): Action.ANSWER_APPROVE,
    ("PUT", "/api/questions/{question_id}/answer"): Action.ANSWER_EDIT,
    ("POST", "/api/questions/{question_id}/approve"): Action.ANSWER_APPROVE,
    ("POST", "/api/questions/{question_id}/reopen"): Action.ANSWER_APPROVE,
    ("POST", "/api/questions/{question_id}/status"): Action.ANSWER_EDIT,
    ("GET", "/api/questions/{question_id}/versions"): Action.QUESTIONNAIRE_READ,
    ("POST", "/api/questions/{question_id}/acknowledgments"): Action.VALUE_ACKNOWLEDGE,
    ("GET", "/api/questionnaires/{questionnaire_id}/original"): Action.EXPORT,
    ("POST", "/api/questionnaires/{questionnaire_id}/export-plan"): Action.EXPORT,
    ("POST", "/api/questionnaires/{questionnaire_id}/exports"): Action.EXPORT,
    ("GET", "/api/questionnaires/{questionnaire_id}/exports"): Action.QUESTIONNAIRE_READ,
    ("GET", "/api/exports/{export_id}/download"): Action.EXPORT,
    ("POST", "/api/exports/{export_id}/reimport-outcome"): Action.EXPORT,
    # M3
    ("GET", "/api/history/batches"): Action.HISTORY_READ,
    ("POST", "/api/history/batches"): Action.HISTORY_IMPORT,
    ("POST", "/api/history/batches/{batch_id}/files"): Action.HISTORY_IMPORT,
    ("GET", "/api/history/batches/{batch_id}"): Action.HISTORY_READ,
    ("PATCH", "/api/history/batches/{batch_id}"): Action.HISTORY_IMPORT,
    ("POST", "/api/history/files/exclude"): Action.HISTORY_IMPORT,
    ("POST", "/api/history/files/restore"): Action.HISTORY_IMPORT,
    ("GET", "/api/history/files/{document_id}"): Action.HISTORY_IMPORT,
    ("POST", "/api/history/files/customers"): Action.HISTORY_IMPORT,
    ("POST", "/api/history/files/{document_id}/preview"): Action.HISTORY_IMPORT,
    ("POST", "/api/history/files/{document_id}/confirm"): Action.HISTORY_IMPORT,
    ("POST", "/api/history/files/{document_id}/retry"): Action.HISTORY_IMPORT,
    ("GET", "/api/history/runs"): Action.HISTORY_READ,
    ("POST", "/api/history/runs"): Action.HISTORY_IMPORT,
    ("POST", "/api/history/runs/{run_id}/cancel"): Action.HISTORY_IMPORT,
    ("GET", "/api/history/library"): Action.HISTORY_READ,
    ("POST", "/api/history/library/build"): Action.HISTORY_IMPORT,
    ("GET", "/api/history/topics"): Action.HISTORY_READ,
    ("POST", "/api/history/topics/bulk"): Action.CANDIDATE_REVIEW,
    ("GET", "/api/history/topics/{topic_id}"): Action.HISTORY_READ,
    ("POST", "/api/history/topics/{topic_id}/settle"): Action.CANDIDATE_REVIEW,
    ("POST", "/api/history/topics/{topic_id}/ask"): Action.CANDIDATE_REVIEW,
    ("POST", "/api/history/topics/{topic_id}/defer"): Action.CANDIDATE_REVIEW,
    ("POST", "/api/history/topics/{topic_id}/reopen"): Action.CANDIDATE_REVIEW,
    ("GET", "/api/history/coverage"): Action.HISTORY_READ,
    ("GET", "/api/history/candidates"): Action.HISTORY_READ,
    ("GET", "/api/history/candidates/{proposal_id}"): Action.HISTORY_READ,
    ("POST", "/api/history/candidates/{proposal_id}/decision"): Action.CANDIDATE_REVIEW,
    ("POST", "/api/history/candidates/bulk-decision"): Action.CANDIDATE_REVIEW,
    ("POST", "/api/history/candidates/{proposal_id}/split"): Action.CANDIDATE_REVIEW,
    ("POST", "/api/history/candidates/merge"): Action.CANDIDATE_REVIEW,
    ("POST", "/api/history/candidates/promote"): Action.CANDIDATE_REVIEW,
    ("GET", "/api/history/search"): Action.HISTORY_READ,
    ("GET", "/api/history/search/grouped"): Action.HISTORY_READ,
    ("GET", "/api/search"): Action.SEARCH,
    ("POST", "/api/history/answers/{answer_version_id}/restriction"): Action.RESTRICTION_MARK,
    ("DELETE", "/api/history/answers/{answer_version_id}/restriction"): Action.RESTRICTION_CLEAR,
    ("POST", "/api/history/candidates/{proposal_id}/restriction"): Action.RESTRICTION_MARK,
    ("DELETE", "/api/history/candidates/{proposal_id}/restriction"): Action.RESTRICTION_CLEAR,
    # D27: external processing authorization (docs/12 §6)
    ("GET", "/api/processing/policy"): Action.PROCESSING_READ,
    ("POST", "/api/processing/policy"): Action.PROCESSING_MANAGE,
    ("POST", "/api/processing/policy/{version}/approve"): Action.PROCESSING_MANAGE,
    ("POST", "/api/processing/policy/{version}/reject"): Action.PROCESSING_RESTRICT,
    ("POST", "/api/processing/suspend"): Action.PROCESSING_RESTRICT,
    ("GET", "/api/processing/destinations"): Action.PROCESSING_READ,
    ("POST", "/api/processing/destinations"): Action.PROCESSING_DESTINATION_MANAGE,
    ("PUT", "/api/processing/destinations/{destination_id}"): Action.PROCESSING_DESTINATION_MANAGE,
    ("GET", "/api/processing/sources"): Action.PROCESSING_READ,
    ("POST", "/api/processing/sources"): Action.PROCESSING_MANAGE,
    ("POST", "/api/processing/sources/revoke"): Action.PROCESSING_RESTRICT,
    ("POST", "/api/processing/records"): Action.PROCESSING_MANAGE,
    ("POST", "/api/processing/records/revoke"): Action.PROCESSING_RESTRICT,
    ("GET", "/api/processing/holds"): Action.PROCESSING_READ,
    ("POST", "/api/processing/holds"): Action.PROCESSING_HOLD,
    ("POST", "/api/processing/holds/release"): Action.PROCESSING_MANAGE,
    ("GET", "/api/processing/decisions"): Action.PROCESSING_READ,
    # M4: governed knowledge corpus (docs/13)
    ("POST", "/api/questions/{question_id}/insert-knowledge"): Action.ANSWER_EDIT,
    ("GET", "/api/knowledge"): Action.KNOWLEDGE_READ,
    ("GET", "/api/knowledge/summary"): Action.KNOWLEDGE_READ,
    ("GET", "/api/knowledge/export.yaml"): Action.KNOWLEDGE_READ,
    ("POST", "/api/knowledge/related"): Action.KNOWLEDGE_READ,
    ("GET", "/api/knowledge/for-questionnaire/{questionnaire_id}"): Action.KNOWLEDGE_READ,
    ("GET", "/api/knowledge/{item_id}"): Action.KNOWLEDGE_READ,
    ("GET", "/api/knowledge/{item_id}/historical-conflicts"): Action.KNOWLEDGE_READ,
    ("POST", "/api/knowledge"): Action.KNOWLEDGE_EDIT,
    ("POST", "/api/knowledge/from-candidate"): Action.KNOWLEDGE_EDIT,
    ("POST", "/api/knowledge/from-accepted"): Action.KNOWLEDGE_EDIT,
    ("POST", "/api/knowledge/from-history"): Action.KNOWLEDGE_EDIT,
    ("POST", "/api/knowledge/{item_id}/revisions"): Action.KNOWLEDGE_EDIT,
    ("POST", "/api/knowledge/{item_id}/decisions"): Action.KNOWLEDGE_APPROVE,
    ("PATCH", "/api/knowledge/{item_id}"): Action.KNOWLEDGE_EDIT,
    ("POST", "/api/knowledge/{item_id}/suspend"): Action.KNOWLEDGE_SUSPEND,
    ("POST", "/api/knowledge/{item_id}/reinstate"): Action.KNOWLEDGE_APPROVE,
    ("POST", "/api/knowledge/{item_id}/archive"): Action.KNOWLEDGE_RETIRE,
    ("POST", "/api/knowledge/{item_id}/reactivate"): Action.KNOWLEDGE_RETIRE,
    ("POST", "/api/knowledge/{item_id}/verify"): Action.KNOWLEDGE_APPROVE,
    ("POST", "/api/knowledge/{item_id}/consolidate"): Action.KNOWLEDGE_EDIT,
    ("POST", "/api/knowledge/{item_id}/flags"): Action.KNOWLEDGE_SUSPEND,
    ("POST", "/api/knowledge/flags/{flag_id}/resolve"): Action.KNOWLEDGE_APPROVE,
    ("POST", "/api/knowledge/relations"): Action.KNOWLEDGE_EDIT,
    ("POST", "/api/knowledge/relations/{relation_id}/withdraw"): Action.KNOWLEDGE_EDIT,
    ("POST", "/api/knowledge/grants"): Action.KNOWLEDGE_APPROVE,
    ("POST", "/api/knowledge/grants/{grant_id}/revoke"): Action.KNOWLEDGE_SUSPEND,
    ("POST", "/api/knowledge/bulk"): Action.KNOWLEDGE_READ,
    # M5: AI-assisted generation (docs/14)
    ("GET", "/api/processing/ai-status"): Action.PROCESSING_READ,
    ("GET", "/api/processing/usage"): Action.PROCESSING_READ,
    ("POST", "/api/processing/records/bulk-knowledge"): Action.PROCESSING_MANAGE,
    ("POST", "/api/processing/sources/bulk"): Action.PROCESSING_MANAGE,
    ("GET", "/api/processing/setup"): Action.PROCESSING_READ,
    ("PUT", "/api/processing/setup"): Action.PROCESSING_MANAGE,
    ("POST", "/api/processing/setup/test"): Action.PROCESSING_DESTINATION_MANAGE,
    ("GET", "/api/processing/access"): Action.PROCESSING_READ,
    ("GET", "/api/processing/access/{kind}/{subject_id}"): Action.PROCESSING_READ,
    ("POST", "/api/processing/access/stop"): Action.PROCESSING_RESTRICT,
    ("POST", "/api/processing/access/allow"): Action.PROCESSING_MANAGE,
    ("GET", "/api/processing/activity"): Action.PROCESSING_READ,
    ("GET", "/api/generation/status/{questionnaire_id}"): Action.QUESTIONNAIRE_READ,
    ("POST", "/api/generation/runs"): Action.AI_GENERATE,
    ("GET", "/api/generation/runs/{run_id}"): Action.QUESTIONNAIRE_READ,
    ("POST", "/api/generation/runs/{run_id}/cancel"): Action.AI_GENERATE,
    ("GET", "/api/generation/questionnaires/{questionnaire_id}/results"): Action.QUESTIONNAIRE_READ,
    ("POST", "/api/generation/results/{result_id}/apply"): Action.AI_GENERATE,
    ("POST", "/api/generation/results/{result_id}/dismiss"): Action.AI_GENERATE,
    ("GET", "/api/generation/metrics"): Action.QUESTIONNAIRE_READ,
    ("GET", "/api/scenarios"): Action.SETTINGS_READ,
    ("GET", "/api/scenarios/files/{name}"): Action.SETTINGS_READ,
}
CATCH_ALL = "/api/{rest:path}"


def _routes(app):  # type: ignore[no-untyped-def]
    return [(m, p, a, r) for m, p, a, r in route_declarations(app) if p != CATCH_ALL]


def test_every_route_is_declared_and_matches_contract(app) -> None:  # type: ignore[no-untyped-def]
    actual = {(m, p): ("public" if r else a) for m, p, a, r in _routes(app)}
    assert all(v is not None for v in actual.values())
    assert actual == EXPECTED


def test_every_action_has_a_policy() -> None:
    assert set(POLICY) == set(Action)


def test_route_walk_fails_closed_on_unsupported_include(settings) -> None:  # type: ignore[no-untyped-def]
    from fastapi import APIRouter, FastAPI

    from sqp.api.deps import verify_route_actions

    bare = FastAPI()
    r = APIRouter()

    @r.get("/thing")
    def thing() -> dict[str, str]:
        return {}

    bare.include_router(r, prefix="/api")
    with pytest.raises(RuntimeError):
        verify_route_actions(bare)


def test_undeclared_route_fails_startup() -> None:
    from fastapi import APIRouter, FastAPI

    from sqp.api.deps import verify_route_actions

    bare = FastAPI()
    r = APIRouter(prefix="/api/x")

    @r.get("")
    def thing() -> dict[str, str]:
        return {}

    bare.include_router(r)
    with pytest.raises(RuntimeError, match="without a declared authorization action"):
        verify_route_actions(bare)


def can_role(role: Role, action: Action, *, curation: bool = False, restricted: bool = False) -> bool:
    return can(
        Principal(
            person_id=uuid.uuid4(),
            display_name="x",
            roles=frozenset({role}),
            curation_access=curation,
            restricted_access=restricted,
        ),
        action,
    )


def _url(path: str) -> str:
    return re.sub(r"\{[a-z_]+_id\}", lambda _: str(uuid.uuid4()), path)


HISTORY_ACTIONS = {a for a, g in GRANTS.items() if g}


def test_no_role_alone_opens_historical_material() -> None:
    """Separation of authorization from roles and classification (M3.1 completion): every history and
    candidate action needs the explicit curation grant; clearing a restriction also needs restricted
    access. Restricted access alone opens nothing."""
    assert {Action.HISTORY_READ, Action.HISTORY_IMPORT, Action.CANDIDATE_REVIEW} <= HISTORY_ACTIONS
    for role in Role:
        for action in HISTORY_ACTIONS:
            assert not can_role(role, action), (role, action)
            assert not can_role(role, action, restricted=True), (role, action)
    assert not can_role(Role.ADMIN, Action.RESTRICTION_CLEAR, curation=True)
    assert can_role(Role.ADMIN, Action.RESTRICTION_CLEAR, curation=True, restricted=True)
    for role in (Role.SME, Role.VIEWER):
        assert not can_role(role, Action.CANDIDATE_REVIEW, curation=True, restricted=True)


@pytest.mark.parametrize("role", list(Role))
def test_role_matrix_with_grants(app, admin_client, role: Role) -> None:  # type: ignore[no-untyped-def]
    from tests.conftest import grant

    email = f"granted-{role.value}@example.test"
    pid = create_login_person(admin_client, email, [role.value], password="role matrix password 9")
    grant(admin_client, pid, curation=True, restricted=True)
    c = new_client(app)
    login_ready(c, email, "role matrix password 9")
    for method, path, action, _ in _routes(app):
        if action is None or Action(action) not in HISTORY_ACTIONS:
            continue
        r = c.request(method, _url(path), json={})
        allowed = can_role(role, Action(action), curation=True, restricted=True)
        if allowed:
            assert r.status_code not in (401, 403), (role, method, path, r.status_code, r.text)
        else:
            assert r.status_code == 403, (role, method, path, r.status_code)


def test_unauthenticated_requests_are_rejected(app, client) -> None:  # type: ignore[no-untyped-def]
    for method, path, action, _ in _routes(app):
        if action is None:
            continue
        r = client.request(method, _url(path), json={})
        assert r.status_code == 401, (method, path, r.status_code)


@pytest.mark.parametrize("role", list(Role))
def test_role_matrix(app, admin_client, role: Role) -> None:  # type: ignore[no-untyped-def]
    email = f"role-{role.value}@example.test"
    create_login_person(admin_client, email, [role.value], password="role matrix password 9")
    c = new_client(app)
    login_ready(c, email, "role matrix password 9")
    for method, path, action, _ in _routes(app):
        if action is None or path == "/api/auth/logout":
            continue
        r = c.request(method, _url(path), json={})
        allowed = can_role(role, Action(action))
        if allowed:
            assert r.status_code not in (401, 403), (role, method, path, r.status_code, r.text)
        else:
            assert r.status_code == 403, (role, method, path, r.status_code)
            assert r.json()["error"]["code"] == "forbidden"


def test_person_without_roles_is_denied_everything_but_self(app, admin_client) -> None:  # type: ignore[no-untyped-def]
    create_login_person(admin_client, "noroles@example.test", [], password="no roles password 77")
    c = new_client(app)
    login_ready(c, "noroles@example.test", "no roles password 77")
    for method, path, action, _ in _routes(app):
        if action is None or action in (Action.ME_READ, Action.PASSWORD_CHANGE):
            continue
        assert c.request(method, _url(path), json={}).status_code == 403, (method, path)


def test_denials_are_audited(app, admin_client, db) -> None:  # type: ignore[no-untyped-def]
    from sqp.core.events import events_of_type

    create_login_person(admin_client, "viewer@example.test", ["viewer"], password="plain long secret 123")
    c = new_client(app)
    login_ready(c, "viewer@example.test", "plain long secret 123")
    assert c.get("/api/audit/events").status_code == 403
    denied = events_of_type(db, "authz.denied")
    assert len(denied) == 1 and denied[0].subject_id == "audit.read"


def test_temporary_password_must_be_changed_first(app, admin_client) -> None:  # type: ignore[no-untyped-def]
    create_login_person(admin_client, "temp@example.test", ["admin"], password="brief while secret 42")
    c = new_client(app)
    assert login(c, "temp@example.test", "brief while secret 42").status_code == 200
    r = c.get("/api/people")
    assert r.status_code == 403 and r.json()["error"]["code"] == "password_change_required"


def test_unknown_api_path_is_404(client) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/api/nope").status_code == 404
