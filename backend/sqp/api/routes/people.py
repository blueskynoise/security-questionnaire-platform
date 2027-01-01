from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sqp.api.deps import get_db, require
from sqp.api.errors import ApiError, not_found
from sqp.api.idempotency import run_idempotent
from sqp.api.schemas import PersonCreateIn, PersonOut, PersonUpdateIn
from sqp.auth.local import PROVIDER, clear_failures, normalize_email
from sqp.auth.passwords import PasswordPolicyError, check_policy, hash_password
from sqp.auth.sessions import SessionService
from sqp.core.authz import Action, Principal, Role
from sqp.core.events import record_event
from sqp.ids import uuid7
from sqp.models import IdentityLink, LocalCredential, Person
from sqp.models._types import utcnow

router = APIRouter(prefix="/api/people", tags=["people"])


def _policy(password: str, email: str | None) -> None:
    try:
        check_policy(password, email=email)
    except PasswordPolicyError as exc:
        raise ApiError(422, "password_policy", str(exc)) from exc


def _active_admins(db: Session) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Person)
            .where(
                Person.status == "active",
                Person.login_enabled.is_(True),
                Person.roles.contains([Role.ADMIN.value]),
            )
        )
        or 0
    )


def _role_events(db: Session, actor: Principal, person: Person, before: set[str], after: set[str]) -> None:
    op = uuid7()
    for role in sorted(after - before):
        record_event(
            db,
            type="role.granted",
            category="audit",
            subject_type="person",
            subject_id=person.id,
            idempotency_key=f"role.granted:{person.id}:{role}:{op}",
            actor_type="user",
            actor_id=actor.person_id,
            payload={"role": role},
        )
    for role in sorted(before - after):
        record_event(
            db,
            type="role.revoked",
            category="audit",
            subject_type="person",
            subject_id=person.id,
            idempotency_key=f"role.revoked:{person.id}:{role}:{op}",
            actor_type="user",
            actor_id=actor.person_id,
            payload={"role": role},
        )


@router.get("")
def list_people(
    principal: Principal = require(Action.PEOPLE_READ), db: Session = Depends(get_db)
) -> list[PersonOut]:
    rows = db.scalars(select(Person).order_by(Person.display_name, Person.id))
    return [PersonOut.model_validate(p) for p in rows]


@router.post("", status_code=201)
def create_person(
    body: PersonCreateIn,
    request: Request,
    principal: Principal = require(Action.PEOPLE_MANAGE),
    db: Session = Depends(get_db),
) -> JSONResponse:
    def handler() -> tuple[int, PersonOut]:
        email = normalize_email(str(body.email)) if body.email else None
        if body.login_enabled:
            if not email or not body.initial_password:
                raise ApiError(
                    422,
                    "login_requires_credentials",
                    "A person who can sign in needs an email and an initial password.",
                )
            _policy(body.initial_password, email)
        person = Person(
            display_name=body.display_name.strip(),
            email=email,
            slack_user_id=body.slack_user_id or None,
            login_enabled=body.login_enabled,
            roles=sorted({r.value for r in body.roles}),
            restricted_access=body.restricted_access,
            curation_access=body.curation_access,
            processing_access=body.processing_access,
            processing_granted_at=utcnow() if body.processing_access else None,
        )
        db.add(person)
        try:
            db.flush()
        except IntegrityError as exc:
            raise ApiError(
                409, "person_conflict", "Someone with that email or Slack ID already exists."
            ) from exc
        if body.login_enabled and email and body.initial_password:
            db.add(IdentityLink(person_id=person.id, provider=PROVIDER, subject=email, email_at_link=email))
            db.add(
                LocalCredential(
                    person_id=person.id, password_hash=hash_password(body.initial_password), must_change=True
                )
            )
        record_event(
            db,
            type="person.created",
            category="audit",
            subject_type="person",
            subject_id=person.id,
            idempotency_key=f"person.created:{person.id}",
            actor_type="user",
            actor_id=principal.person_id,
            payload={
                "login_enabled": person.login_enabled,
                "grants": {
                    "restricted_access": person.restricted_access,
                    "curation_access": person.curation_access,
                    "processing_access": person.processing_access,
                },
            },
        )
        _role_events(db, principal, person, set(), set(person.roles))
        db.flush()
        return 201, PersonOut.model_validate(person)

    return run_idempotent(request, db, principal, body.model_dump(mode="json"), handler)


@router.patch("/{person_id}")
def update_person(
    person_id: uuid.UUID,
    body: PersonUpdateIn,
    request: Request,
    principal: Principal = require(Action.PEOPLE_MANAGE),
    db: Session = Depends(get_db),
) -> PersonOut:
    # Serialize every person update so the last-admin check sees committed state (review F5): row locks
    # on the target alone let two admins demote each other concurrently.
    db.execute(text("select pg_advisory_xact_lock(hashtextextended('sqp:people-update', 0))"))
    person = db.get(Person, person_id, with_for_update=True)
    if person is None:
        raise not_found("Person")
    fields = body.model_fields_set
    before_roles = set(person.roles)
    revoke_sessions = False
    changed: list[str] = []

    if "display_name" in fields and body.display_name:
        person.display_name = body.display_name.strip()
        changed.append("display_name")
    if "slack_user_id" in fields:
        person.slack_user_id = body.slack_user_id or None
        changed.append("slack_user_id")
    if "email" in fields:
        person.email = normalize_email(str(body.email)) if body.email else None
        changed.append("email")
        link = db.scalar(
            select(IdentityLink).where(IdentityLink.person_id == person.id, IdentityLink.provider == PROVIDER)
        )
        if link is not None:
            if person.email is None:
                raise ApiError(422, "email_required", "A person with a local sign-in needs an email.")
            link.subject = person.email
            revoke_sessions = True
    if "roles" in fields and body.roles is not None:
        person.roles = sorted({r.value for r in body.roles})
    if "restricted_access" in fields and body.restricted_access is not None:
        person.restricted_access = body.restricted_access
        changed.append("restricted_access")
    if "curation_access" in fields and body.curation_access is not None:
        person.curation_access = body.curation_access
        changed.append("curation_access")
    if "processing_access" in fields and body.processing_access is not None:
        if body.processing_access and not person.processing_access:
            person.processing_granted_at = utcnow()  # dual approval: an approver's grant must predate
        person.processing_access = body.processing_access
        changed.append("processing_access")
    if "login_enabled" in fields and body.login_enabled is not None:
        if body.login_enabled and db.get(LocalCredential, person.id) is None and not body.reset_password:
            raise ApiError(422, "login_requires_credentials", "Set a password to enable sign-in.")
        if not body.login_enabled:
            revoke_sessions = True
        person.login_enabled = body.login_enabled
        changed.append("login_enabled")
    if "status" in fields and body.status:
        if body.status == "deactivated" and person.status != "deactivated":
            revoke_sessions = True
        person.status = body.status
        changed.append("status")
    if body.reset_password:
        if not person.email:
            raise ApiError(422, "email_required", "A person with a local sign-in needs an email.")
        _policy(body.reset_password, person.email)
        cred = db.get(LocalCredential, person.id)
        if cred is None:
            db.add(
                IdentityLink(
                    person_id=person.id, provider=PROVIDER, subject=person.email, email_at_link=person.email
                )
            )
            db.add(
                LocalCredential(
                    person_id=person.id, password_hash=hash_password(body.reset_password), must_change=True
                )
            )
        else:
            cred.password_hash = hash_password(body.reset_password)
            cred.password_changed_at = utcnow()
            cred.must_change = True
            cred.locked_until = None
        clear_failures(db, request.app.state.settings, person.email)
        revoke_sessions = True
        changed.append("password_reset")

    person.updated_at = utcnow()
    try:
        db.flush()
    except IntegrityError as exc:
        raise ApiError(409, "person_conflict", "Someone with that email or Slack ID already exists.") from exc
    if Role.ADMIN.value in before_roles and _active_admins(db) == 0:
        raise ApiError(409, "last_admin", "At least one active administrator who can sign in must remain.")
    if set(person.roles) - before_roles:
        revoke_sessions = True  # privilege increase: the person signs in again (T12 session rotation)
    if revoke_sessions:
        service: SessionService = request.app.state.session_service
        service.revoke_all_for(db, person.id)
    if changed:
        record_event(
            db,
            type="person.updated",
            category="audit",
            subject_type="person",
            subject_id=person.id,
            idempotency_key=f"person.updated:{person.id}:{uuid7()}",
            actor_type="user",
            actor_id=principal.person_id,
            payload={
                "fields": changed,
                "grants": {
                    "restricted_access": person.restricted_access,
                    "curation_access": person.curation_access,
                    "processing_access": person.processing_access,
                },
            },
        )
    _role_events(db, principal, person, before_roles, set(person.roles))
    db.commit()
    return PersonOut.model_validate(person)
