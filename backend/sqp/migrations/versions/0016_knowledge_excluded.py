"""Which approved statements the workspace keeps from AI, stated in the policy itself.

Existing policies keep their meaning: what they covered was never internal-only wording.

Revision ID: 0016
Revises: 0015
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "processing_policies",
        sa.Column("knowledge_excluded", postgresql.JSONB(), nullable=False, server_default='["internal"]'),
    )


def downgrade() -> None:
    op.drop_column("processing_policies", "knowledge_excluded")
