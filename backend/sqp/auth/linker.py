"""Links an ExternalIdentity to an existing Person. Never creates people or grants roles."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.auth.identity import ExternalIdentity
from sqp.models import IdentityLink, Person


class NoLinkedPerson(Exception):
    pass


def resolve_person(session: Session, identity: ExternalIdentity) -> Person:
    person = session.scalar(
        select(Person)
        .join(IdentityLink, IdentityLink.person_id == Person.id)
        .where(IdentityLink.provider == identity.provider, IdentityLink.subject == identity.subject)
    )
    if person is None or person.status != "active" or not person.login_enabled:
        # Just-in-time provisioning is deliberately absent: an admin links people explicitly.
        raise NoLinkedPerson(identity.provider)
    return person
