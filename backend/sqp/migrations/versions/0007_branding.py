"""Workspace branding: the configuration, and the registry of validated logos and fonts.

Revision ID: 0007
Revises: 0006
Create Date: 2027-01-01 15:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspace",
        sa.Column("branding", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.alter_column("workspace", "branding", server_default=None)
    op.create_table(
        "brand_assets",
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("media_type", sa.String(length=50), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(length=300), nullable=True),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind in ('image', 'font')", name=op.f("ck_brand_assets_kind")),
        sa.ForeignKeyConstraint(
            ["uploaded_by"], ["people.id"], name=op.f("fk_brand_assets_uploaded_by_people")
        ),
        sa.PrimaryKeyConstraint("sha256", name=op.f("pk_brand_assets")),
    )


def downgrade() -> None:
    op.drop_table("brand_assets")
    op.drop_column("workspace", "branding")
