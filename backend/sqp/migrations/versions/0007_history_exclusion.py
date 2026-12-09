"""Historical files can be excluded by an operator (ingest state `excluded`).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-08 22:00:00
"""

from __future__ import annotations

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

_BASE = (
    "'queued', 'processing', 'extracted', 'awaiting_mapping', 'duplicate', 'expanded', "
    "'unsupported', 'failed', 'rejected'"
)


def _constraint(states: str) -> None:
    op.drop_constraint(op.f("ck_documents_ingest_state"), "documents", type_="check")
    op.create_check_constraint(
        op.f("ck_documents_ingest_state"),
        "documents",
        f"ingest_state is null or ingest_state in ({states})",
    )


def upgrade() -> None:
    _constraint(_BASE + ", 'excluded'")


def downgrade() -> None:
    # An excluded file returns to the state it had before the exclusion.
    op.execute(
        "update documents set "
        "ingest_state = coalesce(format_profile->'exclusion'->>'previous_state', 'failed'), "
        "format_profile = format_profile - 'exclusion' where ingest_state = 'excluded'"
    )
    _constraint(_BASE)
