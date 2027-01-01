from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sqp.db import Base
from sqp.models._types import Timestamp


class Workspace(Base):
    """Singleton row (id = 1). One workspace per deployment (D1)."""

    __tablename__ = "workspace"
    __table_args__ = (
        CheckConstraint("id = 1", name="singleton"),
        CheckConstraint("environment in ('production', 'demo')", name="environment"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    name: Mapped[str] = mapped_column(String(200))
    # Immutable after creation; enforced by a trigger in the migration (INV-11 / T15).
    environment: Mapped[str] = mapped_column(String(20))
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Validated by sqp.branding.config.Branding. Separate from `settings`: part of it is public.
    branding: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[Timestamp]


class BrandAsset(Base):
    """An uploaded logo or font whose content passed validation. The bytes are in the blob store.

    Only blobs listed here can be used for branding, so a branding change can never publish some other
    stored file, such as a customer's questionnaire.
    """

    __tablename__ = "brand_assets"
    __table_args__ = (CheckConstraint("kind in ('image', 'font')", name="kind"),)

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    media_type: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str | None] = mapped_column(String(300))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("people.id"))
    created_at: Mapped[Timestamp]
