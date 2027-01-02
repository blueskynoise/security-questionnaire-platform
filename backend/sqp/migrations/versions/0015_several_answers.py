"""A kind of decision for several answers to one question.

Revision ID: 0015
Revises: 0014
"""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

NAME = "ck_library_topics_category"
BEFORE = ("ready", "conflict", "outdated", "scope", "expert", "kept_out")


def _set(kinds: tuple[str, ...]) -> None:
    op.drop_constraint(op.f(NAME), "library_topics", type_="check")
    op.create_check_constraint(
        op.f(NAME), "library_topics", "category in (" + ", ".join(repr(k) for k in kinds) + ")"
    )


def upgrade() -> None:
    _set((BEFORE[0], "choice", *BEFORE[1:]))


def downgrade() -> None:
    op.execute("update library_topics set category = 'ready' where category = 'choice'")
    _set(BEFORE)
