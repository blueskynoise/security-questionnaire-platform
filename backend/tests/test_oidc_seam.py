"""D3: a future OIDC provider signs people in through the same linker and session path."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from sqp.auth.identity import ExternalIdentity, IdentityProvider
from sqp.auth.linker import NoLinkedPerson
from sqp.auth.sessions import SessionService
from sqp.core.authz import Action, Role, can
from sqp.models import IdentityLink, Person

ISSUER = "oidc:https://idp.example.test"


class StubOidcProvider:
    """Stands in for an OIDC client: returns a verified identity for a fixed subject."""

    name = ISSUER

    def __init__(self, subject: str) -> None:
        self.subject = subject

    def complete(self) -> ExternalIdentity:
        return ExternalIdentity(
            provider=ISSUER,
            subject=self.subject,
            email="person@example.test",
            display_name="IdP Person",
            email_verified=True,
        )


def _person(db: Session, roles: list[str]) -> Person:
    p = Person(display_name="IdP Person", email="person@example.test", login_enabled=True, roles=roles)
    db.add(p)
    db.flush()
    return p


def test_stub_satisfies_protocol() -> None:
    provider: IdentityProvider = StubOidcProvider("abc")  # type: ignore[assignment]
    assert provider.name == ISSUER


def test_linked_oidc_identity_gets_session_and_roles(db, settings) -> None:  # type: ignore[no-untyped-def]
    person = _person(db, [Role.APPROVER.value])
    db.add(IdentityLink(person_id=person.id, provider=ISSUER, subject="abc"))
    db.flush()
    service = SessionService(settings)
    issued = service.sign_in(db, StubOidcProvider("abc").complete())
    db.commit()
    resolved = service.resolve(db, issued.token)
    assert resolved is not None
    principal, row = resolved
    assert principal.person_id == person.id and row.provider == ISSUER
    assert principal.roles == frozenset({Role.APPROVER})  # roles come from the application, not the IdP
    assert can(principal, Action.PEOPLE_READ) and not can(principal, Action.PEOPLE_MANAGE)
    assert principal.must_change_password is False


def test_unlinked_identity_is_not_provisioned(db, settings) -> None:  # type: ignore[no-untyped-def]
    _person(db, [Role.ADMIN.value])  # same email, but no link: email alone never grants access
    with pytest.raises(NoLinkedPerson):
        SessionService(settings).sign_in(db, StubOidcProvider("unknown-subject").complete())


def test_disabled_person_cannot_sign_in_via_oidc(db, settings) -> None:  # type: ignore[no-untyped-def]
    person = _person(db, [Role.ADMIN.value])
    person.login_enabled = False
    db.add(IdentityLink(person_id=person.id, provider=ISSUER, subject="abc"))
    db.flush()
    with pytest.raises(NoLinkedPerson):
        SessionService(settings).sign_in(db, StubOidcProvider("abc").complete())
