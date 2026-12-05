"""M1 review fixes: lockout is derived from the windowed failure ledger (review F8).

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("local_credentials", "failed_attempts")


def downgrade() -> None:
    op.add_column(
        "local_credentials",
        sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
