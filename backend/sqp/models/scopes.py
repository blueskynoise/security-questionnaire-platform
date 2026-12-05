from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sqp.db import Base
from sqp.models._types import Timestamp, UUIDPk

SCOPE_KINDS = ("product", "team", "business_unit", "service", "other")


class ScopeEntity(Base):
    """Progressive organizational taxonomy (W3). Nothing is pre-populated."""

    __tablename__ = "scope_entities"
    __table_args__ = (
        CheckConstraint("kind in ('product', 'team', 'business_unit', 'service', 'other')", name="kind"),
        UniqueConstraint("kind", "name", name="kind_name"),
    )

    id: Mapped[UUIDPk]
    kind: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("scope_entities.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | archived
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp]
