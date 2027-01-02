"""Topics for the answer library, and stored results of arranging past answers with a model.

Every open or decided candidate belongs to a topic: one decision for a person. Existing candidates each
get a topic of their own; the next analysis groups the open ones.

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


RUNS = ("queued", "running", "completed", "failed", "cancelling", "cancelled")


def _states(states: tuple[str, ...]) -> str:
    return "status in (" + ", ".join(repr(s) for s in states) + ")"


def upgrade() -> None:
    op.create_table(
        "library_topics",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("display_id", sa.String(20), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("key", sa.String(40), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("area", sa.String(30), nullable=False, server_default="other"),
        sa.Column("relation", sa.String(20), nullable=False, server_default="single"),
        sa.Column("decide", sa.Text(), nullable=False, server_default=""),
        sa.Column("origin", sa.String(10), nullable=False, server_default="rules"),
        sa.Column("category", sa.String(20), nullable=False, server_default="ready"),
        sa.Column("score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("priority", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("context", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("asked_id", sa.Uuid(), nullable=True),
        sa.Column("outcome", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status in ('open', 'waiting', 'deferred', 'settled', 'superseded')",
            name=op.f("ck_library_topics_status"),
        ),
        sa.CheckConstraint(
            "category in ('ready', 'choice', 'conflict', 'outdated', 'scope', 'expert', 'kept_out')",
            name=op.f("ck_library_topics_category"),
        ),
        sa.CheckConstraint("origin in ('rules', 'ai')", name=op.f("ck_library_topics_origin")),
        sa.UniqueConstraint("display_id", name=op.f("uq_library_topics_display_id")),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["normalization_runs.id"],
            ondelete="SET NULL",
            name=op.f("fk_library_topics_run_id_normalization_runs"),
        ),
        sa.ForeignKeyConstraint(["asked_id"], ["people.id"], name=op.f("fk_library_topics_asked_id_people")),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["people.id"], name=op.f("fk_library_topics_decided_by_people")
        ),
    )
    op.create_index("ix_library_topics_queue", "library_topics", ["status", "category", "score"])
    op.create_index("ix_library_topics_key", "library_topics", ["key"])
    op.execute("create sequence topic_display_seq")
    op.create_table(
        "library_results",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("prompt_id", sa.String(60), nullable=False),
        sa.Column("prompt_digest", sa.String(64), nullable=False),
        sa.Column("model", sa.String(80), nullable=False),
        sa.Column("items", postgresql.JSONB(), nullable=False),
        sa.Column("output", postgresql.JSONB(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("key", "prompt_digest", "model", name="library_result"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["normalization_runs.id"],
            ondelete="SET NULL",
            name=op.f("fk_library_results_run_id_normalization_runs"),
        ),
    )
    op.add_column(
        "normalization_runs",
        sa.Column("blocks", postgresql.JSONB(), nullable=False, server_default="[]"),
    )
    op.add_column("normalization_runs", sa.Column("progress", postgresql.JSONB(), nullable=True))
    op.drop_constraint(op.f("ck_normalization_runs_status"), "normalization_runs", type_="check")
    op.create_check_constraint(op.f("ck_normalization_runs_status"), "normalization_runs", _states(RUNS))
    op.add_column("proposals", sa.Column("topic_id", sa.Uuid(), nullable=True))
    op.add_column("proposals", sa.Column("details", postgresql.JSONB(), nullable=False, server_default="{}"))
    op.add_column("proposals", sa.Column("digests", postgresql.JSONB(), nullable=False, server_default="[]"))
    op.create_foreign_key(
        op.f("fk_proposals_topic_id_library_topics"),
        "proposals",
        "library_topics",
        ["topic_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_proposals_topic_id", "proposals", ["topic_id"])
    # One topic per existing candidate, with the same id, so the link needs no second lookup.
    op.execute(
        """
        insert into library_topics (id, display_id, run_id, key, question, relation, category, score,
                                    priority, status, decided_by, decided_at, created_at)
        select p.id, 'T-' || nextval('topic_display_seq'), p.run_id, p.key,
               left(coalesce(p.edited_statement, p.proposed_statement), 200), 'single',
               case when p.flags && array['sensitive', 'customer_commitment', 'possible_gap',
                                          'embedded_instructions', 'manual']::varchar[] then 'kept_out'
                    when p.route = 'attention' then 'conflict' else 'ready' end,
               coalesce((p.priority->>'questionnaires')::int, 0), p.priority,
               case p.status when 'open' then 'open' when 'deferred' then 'deferred' else 'settled' end,
               p.decided_by, p.decided_at, p.created_at
        from proposals p where p.status not in ('superseded', 'merged') order by p.created_at, p.display_id
        """
    )
    op.execute("update proposals set topic_id = id where status not in ('superseded', 'merged')")


def downgrade() -> None:
    op.drop_index("ix_proposals_topic_id", table_name="proposals")
    op.drop_constraint(op.f("fk_proposals_topic_id_library_topics"), "proposals", type_="foreignkey")
    op.drop_column("proposals", "digests")
    op.drop_column("proposals", "details")
    op.drop_column("proposals", "topic_id")
    op.execute("update normalization_runs set status = 'failed' where status in ('cancelling', 'cancelled')")
    op.drop_constraint(op.f("ck_normalization_runs_status"), "normalization_runs", type_="check")
    op.create_check_constraint(op.f("ck_normalization_runs_status"), "normalization_runs", _states(RUNS[:4]))
    op.drop_column("normalization_runs", "progress")
    op.drop_column("normalization_runs", "blocks")
    op.drop_table("library_results")
    op.execute("drop sequence topic_display_seq")
    op.drop_table("library_topics")
