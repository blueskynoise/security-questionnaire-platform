"""First-run setup: creates the workspace and its first administrator. Only while no workspace exists."""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sqp.api.deps import get_db, public
from sqp.api.errors import ApiError
from sqp.api.routes._cookies import set_session_cookies
from sqp.api.routes.auth import session_payload
from sqp.api.schemas import SessionOut, SetupIn
from sqp.auth.identity import ExternalIdentity
from sqp.auth.local import PROVIDER, normalize_email
from sqp.auth.passwords import PasswordPolicyError, check_policy, hash_password
from sqp.auth.sessions import SessionService
from sqp.config import Settings
from sqp.core.authz import Role
from sqp.core.events import record_event
from sqp.core.workspace_settings import WorkspaceSettings
from sqp.models import IdentityLink, LocalCredential, Person, Workspace

router = APIRouter(prefix="/api/setup", tags=["setup"])

SETUP_TOKEN_HEADER = "x-sqp-setup-token"  # noqa: S105 (a header name, not a secret)
_LOOPBACK = frozenset({"127.0.0.1", "::1"})
_FORWARD_HEADERS = ("x-forwarded-for", "x-real-ip", "forwarded")


def _token_required(request: Request, settings: Settings) -> bool:
    """A setup token is required when one is configured, or when the request does not come straight
    from this machine (any proxy in between means the visitor could be anyone)."""
    if settings.setup_token is not None:
        return True
    peer = request.client.host if request.client else ""
    return peer not in _LOOPBACK or any(h in request.headers for h in _FORWARD_HEADERS)


def _check_token(request: Request, settings: Settings) -> None:
    if not _token_required(request, settings):
        return
    if settings.setup_token is None:
        raise ApiError(
            403,
            "setup_token_not_configured",
            "Setup from this address needs a setup token. Set SQP_SETUP_TOKEN on the server, restart it, "
            "and enter the token here.",
        )
    given = request.headers.get(SETUP_TOKEN_HEADER, "")
    if not hmac.compare_digest(given.encode(), settings.setup_token.get_secret_value().encode()):
        raise ApiError(403, "setup_token_invalid", "The setup token is missing or wrong.")


@router.get("", dependencies=[public("the SPA must know whether first-run setup is needed")])
def setup_status(request: Request, db: Session = Depends(get_db)) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    exists = db.scalar(select(Workspace.id).where(Workspace.id == 1)) is not None
    return {
        "setup_required": not exists,
        "environment": settings.environment.value,
        "setup_token_required": (not exists) and _token_required(request, settings),
    }


@router.post(
    "", status_code=201, dependencies=[public("creates the first administrator; refused once set up")]
)
def run_setup(
    body: SetupIn, request: Request, response: Response, db: Session = Depends(get_db)
) -> SessionOut:
    settings: Settings = request.app.state.settings
    if db.scalar(select(Workspace.id).where(Workspace.id == 1)) is not None:
        raise ApiError(409, "already_set_up", "This workspace has already been set up.")
    _check_token(request, settings)
    email = normalize_email(str(body.admin_email))
    try:
        check_policy(body.admin_password, email=email)
    except PasswordPolicyError as exc:
        raise ApiError(422, "password_policy", str(exc)) from exc

    ws = Workspace(
        id=1,
        name=body.workspace_name.strip(),
        environment=settings.environment.value,
        settings=WorkspaceSettings().model_dump(mode="json"),
    )
    person = Person(
        display_name=body.admin_display_name.strip(),
        email=email,
        login_enabled=True,
        roles=[Role.ADMIN.value, Role.COMPLIANCE.value],
    )
    db.add_all([ws, person])
    try:
        db.flush()
    except IntegrityError as exc:  # concurrent setup won the race
        db.rollback()
        raise ApiError(409, "already_set_up", "This workspace has already been set up.") from exc
    db.add(IdentityLink(person_id=person.id, provider=PROVIDER, subject=email, email_at_link=email))
    db.add(LocalCredential(person_id=person.id, password_hash=hash_password(body.admin_password)))
    db.flush()

    record_event(
        db,
        type="workspace.created",
        category="audit",
        subject_type="workspace",
        subject_id=1,
        idempotency_key="workspace.created:1",
        actor_type="user",
        actor_id=person.id,
        payload={"environment": ws.environment},
    )
    record_event(
        db,
        type="person.created",
        category="audit",
        subject_type="person",
        subject_id=person.id,
        idempotency_key=f"person.created:{person.id}",
        actor_type="user",
        actor_id=person.id,
        payload={"login_enabled": True, "via": "setup"},
    )
    for role in person.roles:
        record_event(
            db,
            type="role.granted",
            category="audit",
            subject_type="person",
            subject_id=person.id,
            idempotency_key=f"role.granted:{person.id}:{role}:setup",
            actor_type="user",
            actor_id=person.id,
            payload={"role": role},
        )

    service: SessionService = request.app.state.session_service
    issued = service.sign_in(
        db, ExternalIdentity(provider=PROVIDER, subject=email, email=email, display_name=person.display_name)
    )
    record_event(
        db,
        type="auth.login_succeeded",
        category="audit",
        subject_type="person",
        subject_id=person.id,
        idempotency_key=f"auth.login_succeeded:{issued.session.id}",
        actor_type="user",
        actor_id=person.id,
        payload={"provider": PROVIDER, "session_id": str(issued.session.id)},
    )
    db.commit()
    set_session_cookies(response, settings, issued)
    return session_payload(db, settings, issued.person, issued.session.provider, issued.csrf_token)
