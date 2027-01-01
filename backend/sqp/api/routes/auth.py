from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.api.deps import _resolve, get_db, public, require, source_of
from sqp.api.errors import ApiError
from sqp.api.routes._cookies import clear_session_cookies, set_session_cookies
from sqp.api.schemas import LoginIn, PasswordChangeIn, PersonOut, SessionOut
from sqp.auth.linker import NoLinkedPerson
from sqp.auth.local import LocalPasswordProvider, LoginRejected
from sqp.auth.passwords import PasswordPolicyError, check_policy, hash_password, verify_password
from sqp.auth.sessions import SESSION_COOKIE, SessionService
from sqp.branding.config import Branding, public_view
from sqp.config import Environment, Settings
from sqp.core.authz import Action, Principal, Role
from sqp.core.events import record_event
from sqp.ids import uuid7
from sqp.models import LocalCredential, Person, Workspace
from sqp.models._types import utcnow

router = APIRouter(prefix="/api/auth", tags=["auth"])

READINESS_NOTICE = (
    "Not approved for real organizational data. This deployment uses local authentication, which is "
    "intended for development and synthetic evaluation. Complete the production-readiness gate "
    "(OIDC sign-in and the deployment requirements) before importing real questionnaires."
)
GENERIC_LOGIN_FAILURE = (
    "The email or password is incorrect, or sign-in is temporarily unavailable for this account."
)


def session_payload(
    db: Session, settings: Settings, person: Person | None, provider: str | None, csrf: str | None
) -> SessionOut:
    ws = db.scalar(select(Workspace).where(Workspace.id == 1))
    out = SessionOut(
        authenticated=person is not None,
        environment=settings.environment.value,
        setup_required=ws is None,
        workspace_name=ws.name if ws else None,
        branding=public_view(Branding.model_validate(ws.branding if ws else {})),
    )
    if person is None:
        return out
    out.person = PersonOut.model_validate(person)
    out.csrf_token = csrf
    cred = db.get(LocalCredential, person.id) if provider == "local" else None
    out.must_change_password = bool(cred and cred.must_change)
    if (
        settings.environment is Environment.PRODUCTION
        and provider == "local"
        and Role.ADMIN.value in person.roles
    ):
        out.readiness_notice = READINESS_NOTICE
    return out


@router.get("/session", dependencies=[public("reports whether the caller is signed in")])
def get_session(request: Request, db: Session = Depends(get_db)) -> SessionOut:
    settings: Settings = request.app.state.settings
    resolved = _resolve(request, db)
    if resolved is None:
        db.commit()  # persist revocation of expired sessions
        return session_payload(db, settings, None, None, None)
    principal, row = resolved
    db.commit()
    person = db.get(Person, principal.person_id)
    return session_payload(db, settings, person, row.provider, row.csrf_token)


@router.post("/login", dependencies=[public("sign-in")])
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> SessionOut:
    settings: Settings = request.app.state.settings
    provider = LocalPasswordProvider(settings)
    service: SessionService = request.app.state.session_service
    try:
        identity = provider.authenticate(db, body.email, body.password, source_of(request))
        issued = service.sign_in(db, identity)
        service.revoke_token(db, request.cookies.get(SESSION_COOKIE))  # review F12: no lingering session
    except (LoginRejected, NoLinkedPerson) as exc:
        reason = exc.reason if isinstance(exc, LoginRejected) else "no_linked_person"
        person_id = exc.person_id if isinstance(exc, LoginRejected) else None
        record_event(
            db,
            type="auth.login_failed",
            category="audit",
            subject_type="auth",
            subject_id=str(person_id or "unknown"),
            idempotency_key=f"auth.login_failed:{uuid7()}",
            actor_type="user",
            actor_id=person_id,  # type: ignore[arg-type]
            payload={"reason": reason, "provider": provider.name},
        )
        db.commit()  # failure ledger and lockout must persist
        raise ApiError(401, "login_failed", GENERIC_LOGIN_FAILURE) from exc
    record_event(
        db,
        type="auth.login_succeeded",
        category="audit",
        subject_type="person",
        subject_id=issued.person.id,
        idempotency_key=f"auth.login_succeeded:{issued.session.id}",
        actor_type="user",
        actor_id=issued.person.id,
        payload={"provider": identity.provider, "session_id": str(issued.session.id)},
    )
    db.commit()
    set_session_cookies(response, settings, issued)
    return session_payload(db, settings, issued.person, identity.provider, issued.csrf_token)


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    principal: Principal = require(Action.ME_READ),
    db: Session = Depends(get_db),
) -> Response:
    service: SessionService = request.app.state.session_service
    assert principal.session_id is not None
    service.revoke(db, principal.session_id)
    record_event(
        db,
        type="auth.logout",
        category="audit",
        subject_type="person",
        subject_id=principal.person_id,
        idempotency_key=f"auth.logout:{principal.session_id}",
        actor_type="user",
        actor_id=principal.person_id,
        payload={"session_id": str(principal.session_id)},
    )
    db.commit()
    out = Response(status_code=204)
    clear_session_cookies(out, request.app.state.settings)
    return out


@router.post("/password", status_code=204)
def change_password(
    body: PasswordChangeIn,
    request: Request,
    principal: Principal = require(Action.PASSWORD_CHANGE),
    db: Session = Depends(get_db),
) -> Response:
    cred = db.get(LocalCredential, principal.person_id)
    person = db.get(Person, principal.person_id)
    if cred is None or person is None or principal.provider != "local":
        raise ApiError(409, "no_local_password", "This account does not sign in with a local password.")
    if not verify_password(cred.password_hash, body.current_password):
        raise ApiError(403, "current_password_incorrect", "The current password is incorrect.")
    if verify_password(cred.password_hash, body.new_password):
        # A temporary password must actually be replaced (review F1).
        raise ApiError(422, "password_reused", "Choose a password different from the current one.")
    try:
        check_policy(body.new_password, email=person.email)
    except PasswordPolicyError as exc:
        raise ApiError(422, "password_policy", str(exc)) from exc
    cred.password_hash = hash_password(body.new_password)
    cred.password_changed_at = utcnow()
    cred.must_change = False
    service: SessionService = request.app.state.session_service
    # Rotate: every session, including this one, is replaced by a fresh one (T12, review F7).
    service.revoke_all_for(db, principal.person_id)
    issued = service.sign_in_existing(db, person, principal.provider)
    record_event(
        db,
        type="auth.password_changed",
        category="audit",
        subject_type="person",
        subject_id=principal.person_id,
        idempotency_key=f"auth.password_changed:{uuid7()}",
        actor_type="user",
        actor_id=principal.person_id,
        payload={"by": "self"},
    )
    db.commit()
    out = Response(status_code=204)
    set_session_cookies(out, request.app.state.settings, issued)
    return out
