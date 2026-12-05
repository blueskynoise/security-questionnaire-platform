"""M2 closeout: a recorded decision to leave an approved value out of the customer's file.

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_value_acknowledgments_kind"), "value_acknowledgments", type_="check")
    op.create_check_constraint(
        op.f("ck_value_acknowledgments_kind"),
        "value_acknowledgments",
        "kind in ('formula', 'internal_reference', 'not_exported')",
    )


def downgrade() -> None:
    op.execute("delete from value_acknowledgments where kind = 'not_exported'")
    op.drop_constraint(op.f("ck_value_acknowledgments_kind"), "value_acknowledgments", type_="check")
    op.create_check_constraint(
        op.f("ck_value_acknowledgments_kind"),
        "value_acknowledgments",
        "kind in ('formula', 'internal_reference')",
    )
