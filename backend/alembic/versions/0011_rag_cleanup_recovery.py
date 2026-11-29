"""Track completed RAG cleanup for durable recovery.

Revision ID: 0011
Revises: 0010
"""

from alembic import op
import sqlalchemy as sa

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "rag_documents",
        sa.Column("cleanup_completed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_column("rag_documents", "cleanup_completed_at")
