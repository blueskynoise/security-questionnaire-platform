from __future__ import annotations

from typing import Any

from sqlalchemy import CheckConstraint, Integer, String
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
    created_at: Mapped[Timestamp]
