"""Bind owner outbound retry IDs to reviewed phone bindings.

Revision ID: 0037
Revises: 0036
"""

import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "messaging_outbound_requests",
        sa.Column(
            "owner_user_id",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("request_id", sa.String(length=36), primary_key=True),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("job_id", sa.String(), sa.ForeignKey("messaging_jobs.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_messaging_outbound_request_expiry", "messaging_outbound_requests", ["expires_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_messaging_outbound_request_expiry", table_name="messaging_outbound_requests")
    op.drop_table("messaging_outbound_requests")
