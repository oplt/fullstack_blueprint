"""Add durable assistant turn admission.

Revision ID: 0043
Revises: 0042
"""

import sqlalchemy as sa
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_turn_requests",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "actor_id",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("scope_key", sa.String(length=128), nullable=False),
        sa.Column("client_request_id", sa.String(length=64), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "run_id",
            sa.String(),
            sa.ForeignKey("ai_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("conversation_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="running"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "actor_id", "scope_key", "client_request_id", name="uq_ai_turn_admission"
        ),
    )
    op.create_index("ix_ai_turn_requests_actor_id", "ai_turn_requests", ["actor_id"])
    op.create_index("ix_ai_turn_requests_run_id", "ai_turn_requests", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_ai_turn_requests_run_id", table_name="ai_turn_requests")
    op.drop_index("ix_ai_turn_requests_actor_id", table_name="ai_turn_requests")
    op.drop_table("ai_turn_requests")
