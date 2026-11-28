"""Evaluation recovery leases and keyset access path."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ai_evaluation_runs", sa.Column("execution_owner", sa.String(36), nullable=True))
    op.add_column(
        "ai_evaluation_runs",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "ai_evaluation_runs",
        sa.Column("execution_attempts", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_index(
        "ix_ai_evaluation_cases_keyset", "ai_evaluation_cases", ["dataset_id", "created_at", "id"]
    )


def downgrade():
    op.drop_index("ix_ai_evaluation_cases_keyset", table_name="ai_evaluation_cases")
    op.drop_column("ai_evaluation_runs", "execution_attempts")
    op.drop_column("ai_evaluation_runs", "lease_expires_at")
    op.drop_column("ai_evaluation_runs", "execution_owner")
