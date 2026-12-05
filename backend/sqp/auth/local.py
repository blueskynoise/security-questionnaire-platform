"""Local password identity provider (development and synthetic evaluation; D3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from sqp.auth.identity import ExternalIdentity
from sqp.auth.passwords import DUMMY_HASH, hash_password, needs_rehash, verify_password
from sqp.auth.tokens import keyed_hash
from sqp.config import Settings
from sqp.models import IdentityLink, LocalCredential, LoginAttempt, Person

PROVIDER = "local"


def normalize_email(email: str) -> str:
    return email.strip().lower()


class LoginRejected(Exception):
    """Generic failure: callers must not reveal which check failed."""

    def __init__(self, reason: str, person_id: object | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.person_id = person_id


class LocalPasswordProvider:
    name = PROVIDER

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _keys(self, email: str, source: str) -> tuple[str, str]:
        secret = self.settings.secret_key.get_secret_value()
        return keyed_hash(secret, "acct:" + email), keyed_hash(secret, "src:" + source)

    def _rate_limited(self, session: Session, account_key: str, source_key: str) -> bool:
        window_start = datetime.now(UTC) - timedelta(minutes=self.settings.login_failure_window_minutes)
        per_source = session.scalar(
            select(func.count())
            .select_from(LoginAttempt)
            .where(LoginAttempt.source_key == source_key, LoginAttempt.attempted_at >= window_start)
        )
        per_account = session.scalar(
            select(func.count())
            .select_from(LoginAttempt)
            .where(LoginAttempt.account_key == account_key, LoginAttempt.attempted_at >= window_start)
        )
        return bool(
            (per_source or 0) >= self.settings.login_max_failures_per_source
            or (per_account or 0) >= self.settings.login_max_failures_per_account
        )

    def _serialize(self, session: Session, account_key: str, source_key: str) -> None:
        """Serialize attempts per account and per source until the request's transaction ends, so the
        count-then-record sequence cannot be raced by parallel requests. Always account first, then
        source: a consistent order cannot deadlock."""
        for key in (account_key, source_key):
            session.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})

    def _account_failures(self, session: Session, account_key: str) -> int:
        window_start = datetime.now(UTC) - timedelta(minutes=self.settings.login_failure_window_minutes)
        return int(
            session.scalar(
                select(func.count())
                .select_from(LoginAttempt)
                .where(LoginAttempt.account_key == account_key, LoginAttempt.attempted_at >= window_start)
            )
            or 0
        )

    def authenticate(self, session: Session, email: str, password: str, source: str) -> ExternalIdentity:
        email = normalize_email(email)
        account_key, source_key = self._keys(email, source)
        self._serialize(session, account_key, source_key)
        if self._rate_limited(session, account_key, source_key):
            verify_password(DUMMY_HASH, password)  # keep timing uniform
            raise LoginRejected("rate_limited")

        row = session.execute(
            select(Person, LocalCredential)
            .join(IdentityLink, IdentityLink.person_id == Person.id)
            .join(LocalCredential, LocalCredential.person_id == Person.id)
            .where(IdentityLink.provider == PROVIDER, IdentityLink.subject == email)
        ).first()

        if row is None:
            verify_password(DUMMY_HASH, password)
            self._fail(session, account_key, source_key)
            raise LoginRejected("unknown_account")
        person, cred = row
        now = datetime.now(UTC)
        if cred.locked_until and cred.locked_until > now:
            verify_password(DUMMY_HASH, password)
            raise LoginRejected("locked", person.id)
        if not verify_password(cred.password_hash, password):
            self._fail(session, account_key, source_key)
            session.flush()
            # Lockout is derived from the windowed ledger only, so old failures decay (review F8).
            if self._account_failures(session, account_key) >= self.settings.login_max_failures_per_account:
                cred.locked_until = now + timedelta(minutes=self.settings.login_lockout_minutes)
            raise LoginRejected("bad_password", person.id)
        if person.status != "active" or not person.login_enabled:
            raise LoginRejected("login_disabled", person.id)

        cred.locked_until = None
        if needs_rehash(cred.password_hash):
            cred.password_hash = hash_password(password)
        session.execute(delete(LoginAttempt).where(LoginAttempt.account_key == account_key))
        return ExternalIdentity(
            provider=PROVIDER,
            subject=email,
            email=email,
            display_name=person.display_name,
            email_verified=False,
        )

    def _fail(self, session: Session, account_key: str, source_key: str) -> None:
        session.add(LoginAttempt(account_key=account_key, source_key=source_key))


def clear_failures(session: Session, settings: Settings, email: str) -> None:
    """Forget an account's failure ledger and lockout, e.g. after an administrator resets its password."""
    account_key = keyed_hash(settings.secret_key.get_secret_value(), "acct:" + normalize_email(email))
    session.execute(delete(LoginAttempt).where(LoginAttempt.account_key == account_key))
