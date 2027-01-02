"""Server-side sessions: revocable, idle and absolute timeouts, rotation on sign-in."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from sqp.auth.identity import ExternalIdentity
from sqp.auth.linker import resolve_person
from sqp.auth.tokens import keyed_hash, new_token
from sqp.config import Settings
from sqp.core.authz import Principal, parse_roles
from sqp.models import LocalCredential, Person, UserSession

SESSION_COOKIE = "sqp_session"
CSRF_COOKIE = "sqp_csrf"
CSRF_HEADER = "x-csrf-token"


@dataclass(frozen=True)
class IssuedSession:
    token: str
    csrf_token: str
    session: UserSession
    person: Person


class SessionService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _hash(self, token: str) -> str:
        return keyed_hash(self.settings.secret_key.get_secret_value(), "session:" + token)

    def sign_in(self, db: Session, identity: ExternalIdentity) -> IssuedSession:
        """The single path from any identity provider to a session."""
        person = resolve_person(db, identity)
        return self.sign_in_existing(db, person, identity.provider)

    def sign_in_existing(self, db: Session, person: Person, provider: str) -> IssuedSession:
        """Issue a fresh session for an already authenticated person (sign-in or rotation)."""
        token, csrf = new_token(), new_token()
        now = datetime.now(UTC)
        row = UserSession(
            token_hash=self._hash(token),
            person_id=person.id,
            provider=provider,
            csrf_token=csrf,
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(hours=self.settings.session_absolute_hours),
        )
        db.add(row)
        db.flush()
        return IssuedSession(token=token, csrf_token=csrf, session=row, person=person)

    def resolve(self, db: Session, token: str | None) -> tuple[Principal, UserSession] | None:
        if not token:
            return None
        row = db.scalar(select(UserSession).where(UserSession.token_hash == self._hash(token)))
        if row is None or row.revoked_at is not None:
            return None
        now = datetime.now(UTC)
        idle_limit = row.last_seen_at + timedelta(minutes=self.settings.session_idle_minutes)
        if now >= row.expires_at or now >= idle_limit:
            row.revoked_at = now
            return None
        person = db.get(Person, row.person_id)
        if person is None or person.status != "active" or not person.login_enabled:
            row.revoked_at = now
            return None
        if (now - row.last_seen_at) > timedelta(minutes=1):
            row.last_seen_at = now
        cred = db.get(LocalCredential, person.id) if row.provider == "local" else None
        principal = Principal(
            person_id=person.id,
            display_name=person.display_name,
            roles=parse_roles(person.roles),
            restricted_access=person.restricted_access,
            curation_access=person.curation_access,
            processing_access=person.processing_access,
            session_id=row.id,
            provider=row.provider,
            must_change_password=bool(cred and cred.must_change),
        )
        return principal, row

    def revoke_token(self, db: Session, token: str | None) -> None:
        if token:
            db.execute(
                update(UserSession)
                .where(UserSession.token_hash == self._hash(token), UserSession.revoked_at.is_(None))
                .values(revoked_at=datetime.now(UTC))
            )

    def revoke(self, db: Session, session_id: uuid.UUID) -> None:
        db.execute(
            update(UserSession)
            .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )

    def revoke_all_for(
        self, db: Session, person_id: uuid.UUID, except_session: uuid.UUID | None = None
    ) -> None:
        stmt = update(UserSession).where(UserSession.person_id == person_id, UserSession.revoked_at.is_(None))
        if except_session is not None:
            stmt = stmt.where(UserSession.id != except_session)
        db.execute(stmt.values(revoked_at=datetime.now(UTC)))


def principal_of(db: Session, person_id: uuid.UUID) -> Principal | None:
    """Someone's access as it is now, for work done later on their behalf: losing it stops that work."""
    p = db.get(Person, person_id)
    if p is None or p.status != "active":
        return None
    return Principal(
        person_id=p.id,
        display_name=p.display_name,
        roles=parse_roles(p.roles),
        restricted_access=p.restricted_access,
        curation_access=p.curation_access,
        processing_access=p.processing_access,
    )
