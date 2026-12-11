"""Restore cyclic foreign keys omitted by the initial schema's table creation."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_foreign_key(
        "fk_template_active_version",
        "ai_prompt_templates",
        "ai_prompt_versions",
        ["active_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_rag_documents_current_revision",
        "rag_documents",
        "rag_document_revisions",
        ["current_revision_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_rag_documents_current_revision", "rag_documents", type_="foreignkey")
    op.drop_constraint("fk_template_active_version", "ai_prompt_templates", type_="foreignkey")
