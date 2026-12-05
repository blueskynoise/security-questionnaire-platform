"""Authentication boundary (D3, 02 §8).

An IdentityProvider only establishes *who* someone is. Linking to a Person, sessions and
authorization are provider-independent, so an OIDC provider plugs in without restructuring.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ExternalIdentity:
    provider: str  # "local" or "oidc:<issuer>"
    subject: str  # stable subject identifier from the provider
    email: str | None
    display_name: str | None
    email_verified: bool = False


class IdentityProvider(Protocol):
    name: str
