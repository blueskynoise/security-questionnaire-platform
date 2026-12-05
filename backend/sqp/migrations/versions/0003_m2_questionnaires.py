"""M2: documents, templates and mappings, questionnaires, questions, answers, approvals, exports.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

# Answer text and choice are append-only (03 §2): a version's content can never change after insert.
APPEND_ONLY = """
create function answer_versions_append_only() returns trigger language plpgsql as $$
begin
  if new.text is distinct from old.text or new.choice is distinct from old.choice
     or new.origin is distinct from old.origin or new.question_id is distinct from old.question_id
     or new.version is distinct from old.version or new.author_id is distinct from old.author_id
     or new.parent_version_id is distinct from old.parent_version_id then
    raise exception 'answer_versions content is append-only';
  end if;
  return new;
end $$;
create trigger answer_versions_append_only before update on answer_versions
  for each row execute function answer_versions_append_only();
"""


def upgrade() -> None:
    op.create_table(
        "format_templates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("adapter", sa.String(length=20), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=300), nullable=False),
        sa.Column("header_row", sa.Integer(), nullable=False),
        sa.Column("header", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("platform_label", sa.String(length=200), nullable=True),
        sa.Column("compatibility", sa.String(length=30), nullable=False),
        sa.Column("verification_evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "compatibility in ('structural', 'platform_verified')",
            name=op.f("ck_format_templates_compatibility"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_format_templates")),
        sa.UniqueConstraint("fingerprint", name=op.f("uq_format_templates_fingerprint")),
    )
    op.create_table(
        "template_mappings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("mapping", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("proposal_stats", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status in ('draft', 'approved', 'superseded')", name=op.f("ck_template_mappings_status")
        ),
        sa.ForeignKeyConstraint(
            ["approved_by"], ["people.id"], name=op.f("fk_template_mappings_approved_by_people")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["people.id"], name=op.f("fk_template_mappings_created_by_people")
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["format_templates.id"],
            name=op.f("fk_template_mappings_template_id_format_templates"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_template_mappings")),
        sa.UniqueConstraint("template_id", "version", name="template_version"),
    )
    op.create_table(
        "documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("origin", sa.String(length=20), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("filename", sa.String(length=300), nullable=True),
        sa.Column("media_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("blob_key", sa.String(length=100), nullable=True),
        sa.Column("adapter", sa.String(length=20), nullable=True),
        sa.Column("detected_type", sa.String(length=40), nullable=True),
        sa.Column("parse_status", sa.String(length=30), nullable=False),
        sa.Column("parse_error", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("format_profile", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("template_mapping_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("origin in ('live', 'historical')", name=op.f("ck_documents_origin")),
        sa.CheckConstraint(
            "parse_status in ('detected', 'awaiting_mapping', 'parsed', 'failed', 'unsupported_format')",
            name=op.f("ck_documents_parse_status"),
        ),
        sa.ForeignKeyConstraint(["created_by"], ["people.id"], name=op.f("fk_documents_created_by_people")),
        sa.ForeignKeyConstraint(
            ["template_mapping_id"],
            ["template_mappings.id"],
            name=op.f("fk_documents_template_mapping_id_template_mappings"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_documents")),
    )
    op.create_index("ix_documents_sha256", "documents", ["sha256"], unique=False)
    op.create_table(
        "questionnaires",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("display_id", sa.String(length=20), nullable=False),
        sa.Column("origin", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("customer_name", sa.String(length=300), nullable=True),
        sa.Column("customer_ref", sa.String(length=200), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("nda_in_place", sa.String(length=10), nullable=False),
        sa.Column("source_document_id", sa.Uuid(), nullable=True),
        sa.Column("template_mapping_id", sa.Uuid(), nullable=True),
        sa.Column("scope_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "nda_in_place in ('yes', 'no', 'unknown')", name=op.f("ck_questionnaires_nda_in_place")
        ),
        sa.CheckConstraint("origin in ('live', 'historical')", name=op.f("ck_questionnaires_origin")),
        sa.CheckConstraint(
            "status in ('open', 'completed', 'archived')", name=op.f("ck_questionnaires_status")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["people.id"], name=op.f("fk_questionnaires_created_by_people")
        ),
        sa.ForeignKeyConstraint(
            ["source_document_id"],
            ["documents.id"],
            name=op.f("fk_questionnaires_source_document_id_documents"),
        ),
        sa.ForeignKeyConstraint(
            ["template_mapping_id"],
            ["template_mappings.id"],
            name=op.f("fk_questionnaires_template_mapping_id_template_mappings"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_questionnaires")),
        sa.UniqueConstraint("display_id", name=op.f("uq_questionnaires_display_id")),
    )
    op.create_table(
        "source_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.String(length=60), nullable=True),
        sa.Column("source_ref", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("record_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind in ('preamble', 'header', 'question', 'section', 'blank', 'instruction', 'unknown')",
            name=op.f("ck_source_records_kind"),
        ),
        sa.CheckConstraint(
            "status in ('extracted', 'failed', 'needs_mapping', 'n/a')", name=op.f("ck_source_records_status")
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_source_records_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_records")),
        sa.UniqueConstraint("document_id", "ordinal", name="document_ordinal"),
    )
    op.create_table(
        "exports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("questionnaire_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("template_mapping_id", sa.Uuid(), nullable=False),
        sa.Column("source_document_id", sa.Uuid(), nullable=False),
        sa.Column("blob_key", sa.String(length=100), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("filename", sa.String(length=300), nullable=False),
        sa.Column("writes_count", sa.Integer(), nullable=False),
        sa.Column("structural_extensions", sa.Integer(), nullable=False),
        sa.Column("byte_identical_to_original", sa.Boolean(), nullable=False),
        sa.Column("validation_report", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("acknowledgments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind in ('working', 'completed')", name=op.f("ck_exports_kind")),
        sa.ForeignKeyConstraint(["created_by"], ["people.id"], name=op.f("fk_exports_created_by_people")),
        sa.ForeignKeyConstraint(
            ["questionnaire_id"],
            ["questionnaires.id"],
            name=op.f("fk_exports_questionnaire_id_questionnaires"),
        ),
        sa.ForeignKeyConstraint(
            ["source_document_id"], ["documents.id"], name=op.f("fk_exports_source_document_id_documents")
        ),
        sa.ForeignKeyConstraint(
            ["template_mapping_id"],
            ["template_mappings.id"],
            name=op.f("fk_exports_template_mapping_id_template_mappings"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exports")),
    )
    op.create_index(op.f("ix_exports_questionnaire_id"), "exports", ["questionnaire_id"], unique=False)
    op.create_table(
        "questions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("display_id", sa.String(length=20), nullable=False),
        sa.Column("questionnaire_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("section", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("guidance", sa.Text(), nullable=True),
        sa.Column("vendor_question_id", sa.String(length=200), nullable=True),
        sa.Column("constraints", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("targets", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_record_id", sa.Uuid(), nullable=True),
        sa.Column("assignee_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("is_follow_up", sa.Boolean(), nullable=False),
        sa.Column("current_answer_version_id", sa.Uuid(), nullable=True),
        sa.Column("approved_answer_version_id", sa.Uuid(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status in ('open', 'drafted', 'in_review', 'approved', 'not_applicable', 'restricted')",
            name=op.f("ck_questions_status"),
        ),
        sa.ForeignKeyConstraint(["assignee_id"], ["people.id"], name=op.f("fk_questions_assignee_id_people")),
        sa.ForeignKeyConstraint(
            ["questionnaire_id"],
            ["questionnaires.id"],
            name=op.f("fk_questions_questionnaire_id_questionnaires"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_record_id"],
            ["source_records.id"],
            name=op.f("fk_questions_source_record_id_source_records"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_questions")),
        sa.UniqueConstraint("display_id", name=op.f("uq_questions_display_id")),
        sa.UniqueConstraint("questionnaire_id", "ordinal", name="questionnaire_ordinal"),
    )
    op.create_index(op.f("ix_questions_questionnaire_id"), "questions", ["questionnaire_id"], unique=False)
    op.create_table(
        "answer_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("parent_version_id", sa.Uuid(), nullable=True),
        sa.Column("choice", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("origin", sa.String(length=20), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("persistence_decision", sa.String(length=20), nullable=True),
        sa.Column("display_id", sa.String(length=20), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "origin in ('historical', 'prefilled', 'manual', 'ai_draft', 'ai_draft_edited', "
            "'knowledge_insert', 'sme_derived')",
            name=op.f("ck_answer_versions_origin"),
        ),
        sa.CheckConstraint(
            "persistence_decision is null or persistence_decision in "
            "('archive_only', 'reuse_on_demand', 'promote', 'update_existing')",
            name=op.f("ck_answer_versions_persistence_decision"),
        ),
        sa.ForeignKeyConstraint(
            ["author_id"], ["people.id"], name=op.f("fk_answer_versions_author_id_people")
        ),
        sa.ForeignKeyConstraint(
            ["parent_version_id"],
            ["answer_versions.id"],
            name=op.f("fk_answer_versions_parent_version_id_answer_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["questions.id"],
            name=op.f("fk_answer_versions_question_id_questions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_answer_versions")),
        sa.UniqueConstraint("question_id", "version", name="question_version"),
    )
    op.create_index(op.f("ix_answer_versions_question_id"), "answer_versions", ["question_id"], unique=False)
    op.create_table(
        "reimport_outcomes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("export_id", sa.Uuid(), nullable=False),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "outcome in ('accepted', 'rejected', 'partial')", name=op.f("ck_reimport_outcomes_outcome")
        ),
        sa.ForeignKeyConstraint(
            ["export_id"], ["exports.id"], name=op.f("fk_reimport_outcomes_export_id_exports")
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by"], ["people.id"], name=op.f("fk_reimport_outcomes_recorded_by_people")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reimport_outcomes")),
    )
    op.create_index(op.f("ix_reimport_outcomes_export_id"), "reimport_outcomes", ["export_id"], unique=False)
    op.create_table(
        "answer_approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("answer_version_id", sa.Uuid(), nullable=False),
        sa.Column("approver_id", sa.Uuid(), nullable=False),
        sa.Column("decision", sa.String(length=20), nullable=False),
        sa.Column("reason_code", sa.String(length=40), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("bulk", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision in ('approved', 'rejected', 'reopened')", name=op.f("ck_answer_approvals_decision")
        ),
        sa.ForeignKeyConstraint(
            ["answer_version_id"],
            ["answer_versions.id"],
            name=op.f("fk_answer_approvals_answer_version_id_answer_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["approver_id"], ["people.id"], name=op.f("fk_answer_approvals_approver_id_people")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_answer_approvals")),
    )
    op.create_index(
        op.f("ix_answer_approvals_answer_version_id"), "answer_approvals", ["answer_version_id"], unique=False
    )
    op.create_table(
        "value_acknowledgments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=False),
        sa.Column("answer_version_id", sa.Uuid(), nullable=False),
        sa.Column("slot", sa.String(length=10), nullable=False),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind in ('formula', 'internal_reference')", name=op.f("ck_value_acknowledgments_kind")
        ),
        sa.ForeignKeyConstraint(
            ["answer_version_id"],
            ["answer_versions.id"],
            name=op.f("fk_value_acknowledgments_answer_version_id_answer_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["person_id"], ["people.id"], name=op.f("fk_value_acknowledgments_person_id_people")
        ),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["questions.id"],
            name=op.f("fk_value_acknowledgments_question_id_questions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_value_acknowledgments")),
        sa.UniqueConstraint("answer_version_id", "slot", "kind", name="version_slot_kind"),
    )
    op.execute("create sequence questionnaire_display_seq")
    op.execute("create sequence question_display_seq")
    op.execute(APPEND_ONLY)


def downgrade() -> None:
    op.execute("drop trigger answer_versions_append_only on answer_versions")
    op.execute("drop function answer_versions_append_only()")
    op.execute("drop sequence question_display_seq")
    op.execute("drop sequence questionnaire_display_seq")
    op.drop_table("value_acknowledgments")
    op.drop_index(op.f("ix_answer_approvals_answer_version_id"), table_name="answer_approvals")
    op.drop_table("answer_approvals")
    op.drop_index(op.f("ix_reimport_outcomes_export_id"), table_name="reimport_outcomes")
    op.drop_table("reimport_outcomes")
    op.drop_index(op.f("ix_answer_versions_question_id"), table_name="answer_versions")
    op.drop_table("answer_versions")
    op.drop_index(op.f("ix_questions_questionnaire_id"), table_name="questions")
    op.drop_table("questions")
    op.drop_index(op.f("ix_exports_questionnaire_id"), table_name="exports")
    op.drop_table("exports")
    op.drop_table("source_records")
    op.drop_table("questionnaires")
    op.drop_index("ix_documents_sha256", table_name="documents")
    op.drop_table("documents")
    op.drop_table("template_mappings")
    op.drop_table("format_templates")
