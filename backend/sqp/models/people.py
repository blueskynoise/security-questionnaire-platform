from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from sqp.db import Base
from sqp.models._types import OptTimestamp, Timestamp, UUIDPk


class Person(Base):
    """Anyone the workspace knows about. SMEs need no login (G3). Roles live here, never in the IdP."""

    __tablename__ = "people"

    id: Mapped[UUIDPk]
    display_name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320), unique=True, nullable=True)
    slack_user_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    login_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    roles: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default=list)
    restricted_access: Mapped[bool] = mapped_column(Boolean, default=False)
    # Explicit grant to see historical source material and curate candidates (M3.1 completion).
    curation_access: Mapped[bool] = mapped_column(Boolean, default=False)
    # Explicit grant to administer external AI processing policy (D27).
    processing_access: Mapped[bool] = mapped_column(Boolean, default=False)
    # When the processing grant was last given; a dual-approval approver's grant must predate the proposal.
    processing_granted_at: Mapped[OptTimestamp]
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | deactivated
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp]


class IdentityLink(Base):
    """Maps an identity-provider subject to a person. Local now; OIDC issuers later (D3)."""

    __tablename__ = "identity_links"
    __table_args__ = (UniqueConstraint("provider", "subject", name="provider_subject"),)

    id: Mapped[UUIDPk]
    person_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("people.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(200))  # "local" | "oidc:<issuer>"
    subject: Mapped[str] = mapped_column(String(320))
    email_at_link: Mapped[str | None] = mapped_column(String(320), nullable=True)
    created_at: Mapped[Timestamp]


class LocalCredential(Base):
    __tablename__ = "local_credentials"

    person_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("people.id", ondelete="CASCADE"), primary_key=True
    )
    password_hash: Mapped[str] = mapped_column(String(255))  # Argon2id, never plaintext
    password_changed_at: Mapped[Timestamp]
    must_change: Mapped[bool] = mapped_column(Boolean, default=False)
    locked_until: Mapped[OptTimestamp]


class UserSession(Base):
    """Server-side, revocable session. Only a keyed hash of the token is stored."""

    __tablename__ = "sessions"

    id: Mapped[UUIDPk]
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    person_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("people.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(200))
    csrf_token: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[Timestamp]
    last_seen_at: Mapped[Timestamp]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[OptTimestamp]


class LoginAttempt(Base):
    """Failed-login ledger for rate limiting. Source is a keyed hash, never a raw IP."""

    __tablename__ = "login_attempts"
    __table_args__ = (Index("ix_login_attempts_at", "attempted_at"),)

    id: Mapped[UUIDPk]
    account_key: Mapped[str] = mapped_column(String(128), index=True)
    source_key: Mapped[str] = mapped_column(String(128), index=True)
    attempted_at: Mapped[Timestamp]
