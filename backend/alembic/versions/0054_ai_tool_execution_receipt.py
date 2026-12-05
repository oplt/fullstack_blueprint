"""Add receipt_json column to ai_tool_executions for durable external write receipts."""

import sqlalchemy as sa
from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "ai_tool_executions", sa.Column("receipt_json", sa.JSON(), nullable=True)
    )


def downgrade():
    op.drop_column("ai_tool_executions", "receipt_json")
