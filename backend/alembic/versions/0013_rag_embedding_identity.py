"""Track full embedding identity and enforce one active generation per model.

Revision ID: 0013
Revises: 0012

This migration is schema-only. Published prompt versions are immutable. Any
deployment that applied an earlier version of revision 0012 which rewrote
``ai_prompt_versions`` must review those rows manually; no automatic rollback
can reconstruct their original provider/model identity.
"""

from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "rag_embedding_models",
        sa.Column(
            "preprocessing_version",
            sa.String(length=64),
            nullable=False,
            server_default="unicode-nfc-v1",
        ),
    )
    op.execute(
        "UPDATE rag_index_versions SET status = 'retired' "
        "WHERE status = 'active' AND id IN ("
        "SELECT id FROM ("
        "SELECT id, row_number() OVER ("
        "PARTITION BY embedding_model_id "
        "ORDER BY switched_at DESC NULLS LAST, generation DESC"
        ") AS rank FROM rag_index_versions WHERE status = 'active'"
        ") ranked WHERE rank > 1)"
    )
    op.alter_column(
        "rag_embedding_models",
        "preprocessing_version",
        server_default=None,
    )
    op.create_index(
        "uq_rag_index_versions_active_model",
        "rag_index_versions",
        ["embedding_model_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
        sqlite_where=sa.text("status = 'active'"),
    )


def downgrade():
    op.drop_index("uq_rag_index_versions_active_model", table_name="rag_index_versions")
    op.drop_column("rag_embedding_models", "preprocessing_version")
