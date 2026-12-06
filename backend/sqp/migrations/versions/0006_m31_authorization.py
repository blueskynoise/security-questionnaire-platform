"""M3.1 completion: curation grant, stored answer restrictions, candidate cleared flags.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-06 23:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Default false: historical material is visible only to people explicitly granted curation.
    op.add_column(
        "people", sa.Column("curation_access", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.alter_column("people", "curation_access", server_default=None)
    op.add_column(
        "proposals",
        sa.Column(
            "cleared_flags",
            postgresql.ARRAY(sa.String(length=40)),
            nullable=False,
            server_default="{}",
        ),
    )
    op.alter_column("proposals", "cleared_flags", server_default=None)
    op.add_column("proposals", sa.Column("classifier_version", sa.String(length=40), nullable=True))
    op.create_table(
        "answer_restrictions",
        sa.Column("answer_version_id", sa.Uuid(), nullable=False),
        sa.Column("flags", postgresql.ARRAY(sa.String(length=40)), nullable=False),
        sa.Column("cleared_flags", postgresql.ARRAY(sa.String(length=40)), nullable=False),
        sa.Column("manual", sa.String(length=20), nullable=True),
        sa.Column("restricted", sa.Boolean(), nullable=False),
        sa.Column("classifier_version", sa.String(length=40), nullable=True),
        sa.Column("content_digest", sa.String(length=64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        # Append-only record of marks and clears with their reasons (shown only to restricted viewers).
        sa.Column("log", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "manual is null or manual = 'restricted'", name=op.f("ck_answer_restrictions_manual")
        ),
        sa.ForeignKeyConstraint(
            ["answer_version_id"],
            ["answer_versions.id"],
            name=op.f("fk_answer_restrictions_answer_version_id_answer_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["people.id"], name=op.f("fk_answer_restrictions_updated_by_people")
        ),
        sa.PrimaryKeyConstraint("answer_version_id", name=op.f("pk_answer_restrictions")),
    )
    op.create_index("ix_answer_restrictions_restricted", "answer_restrictions", ["restricted"])
    # Existing historical answers get no row: they count as restricted until the next ingestion or
    # normalization run classifies them (unknown is not permission).


def downgrade() -> None:
    op.drop_index("ix_answer_restrictions_restricted", table_name="answer_restrictions")
    op.drop_table("answer_restrictions")
    op.drop_column("proposals", "classifier_version")
    op.drop_column("proposals", "cleared_flags")
    op.drop_column("people", "curation_access")
