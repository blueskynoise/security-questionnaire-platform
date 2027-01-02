"""Excluding a file from an import, reversibly.

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

OLD = (
    "queued",
    "processing",
    "extracted",
    "awaiting_mapping",
    "duplicate",
    "expanded",
    "unsupported",
    "failed",
    "rejected",
)


def _states(states: tuple[str, ...]) -> str:
    return "ingest_state is null or ingest_state in (" + ", ".join(repr(s) for s in states) + ")"


def upgrade() -> None:
    op.add_column("documents", sa.Column("exclusion", postgresql.JSONB(), nullable=True))
    op.drop_constraint(op.f("ck_documents_ingest_state"), "documents", type_="check")
    op.create_check_constraint(op.f("ck_documents_ingest_state"), "documents", _states((*OLD, "excluded")))


def downgrade() -> None:
    # An excluded file goes back to the state it was excluded from; the events keep who and why.
    op.execute("update documents set ingest_state = exclusion->>'from' where ingest_state = 'excluded'")
    op.drop_constraint(op.f("ck_documents_ingest_state"), "documents", type_="check")
    op.create_check_constraint(op.f("ck_documents_ingest_state"), "documents", _states(OLD))
    op.drop_column("documents", "exclusion")
