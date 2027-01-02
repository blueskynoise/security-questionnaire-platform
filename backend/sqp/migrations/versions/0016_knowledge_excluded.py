"""Which approved statements the workspace keeps from AI, stated in the policy itself.

Existing policies keep their meaning: what they covered was never internal-only wording.

Also: no spending limit has to be set any more. The release before this one wrote its default, $0, into every
workspace, which would go on blocking AI. Where nobody ever changed the limit it is removed, and the
deployment's limit applies. A $0 that somebody chose stays.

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
    op.execute(
        """
        update workspace set settings = settings #- '{ai,monthly_limit_usd}'
        where (settings #>> '{ai,monthly_limit_usd}')::numeric = 0
          and not exists (select 1 from events where type = 'settings.changed'
                          and payload -> 'paths' ? 'ai.monthly_limit_usd')
        """
    )


def downgrade() -> None:
    # Without the limit the earlier release reads $0, which is what it was.
    op.drop_column("processing_policies", "knowledge_excluded")
