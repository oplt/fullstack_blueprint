"""Add assistant turn state and approval execution leases.

Revision ID: 0047
Revises: 0046
"""

import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_turn_requests",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.add_column("ai_turn_requests", sa.Column("error_code", sa.String(length=64), nullable=True))
    op.add_column(
        "ai_turn_requests",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.alter_column(
        "ai_turn_requests",
        "status",
        server_default="admitted",
        existing_type=sa.String(length=24),
    )
    op.create_index(
        "ix_ai_turn_requests_status_updated",
        "ai_turn_requests",
        ["status", "updated_at"],
    )
    op.add_column(
        "ai_tool_approvals",
        sa.Column("execution_lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "ai_tool_approvals",
        sa.Column(
            "execution_attempts",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.create_index(
        "ix_ai_tool_approvals_execution_lease_expires_at",
        "ai_tool_approvals",
        ["execution_lease_expires_at"],
    )
    # Old admissions were committed before run creation. They have no durable
    # terminal state and cannot be resumed safely; surface them as retriable
    # failures instead of leaving a duplicate request stuck forever.
    op.execute(
        sa.text(
            "UPDATE ai_turn_requests SET status = 'failed', "
            "error_code = 'legacy_admission', updated_at = now() "
            "WHERE run_id IS NULL AND status IN ('running', 'admitted', 'streaming')"
        )
    )
    # Existing executing approvals have no lease. Make them immediately
    # recoverable rather than leaving them stuck forever.
    op.execute(
        sa.text(
            "UPDATE ai_tool_approvals SET execution_lease_expires_at = now() "
            "WHERE status = 'executing' AND execution_lease_expires_at IS NULL"
        )
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ai_tool_approvals_execution_lease_expires_at",
        table_name="ai_tool_approvals",
    )
    op.drop_column("ai_tool_approvals", "execution_attempts")
    op.drop_column("ai_tool_approvals", "execution_lease_expires_at")
    op.drop_index("ix_ai_turn_requests_status_updated", table_name="ai_turn_requests")
    op.drop_column("ai_turn_requests", "lease_expires_at")
    op.drop_column("ai_turn_requests", "error_code")
    op.drop_column("ai_turn_requests", "updated_at")
