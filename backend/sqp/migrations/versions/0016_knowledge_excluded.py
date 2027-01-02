"""Which approved statements the workspace keeps from AI, stated in the policy itself.

Existing policies keep their meaning: what they covered was never internal-only wording.

Also: no spending limit has to be set any more. The release before this one wrote its default, $0, into every
workspace, which would go on blocking AI. Where no change of the limit was ever recorded it is removed, and
the deployment's limit applies. It stays where a paid connection is in force already, because there nobody
would be asked before the first request that costs money: the AI page says so and offers to remove it.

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
          and not exists (select 1 from processing_policies p
                          join ai_destinations d on p.destinations ? d.id::text
                          where p.version = (select max(version) from processing_policies
                                             where status = 'active')
                            and p.mode <> 'disabled' and d.provider <> 'deterministic')
        """
    )


def downgrade() -> None:
    # Without the limit the earlier release reads $0, which is what it was.
    op.drop_column("processing_policies", "knowledge_excluded")
