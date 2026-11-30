"""Persistent MCP server configurations."""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mcp_server_configurations",
        sa.Column("name", sa.String(80), primary_key=True),
        sa.Column("configuration", sa.JSON(), nullable=False),
        sa.Column("revision", sa.String(36), nullable=False),
        sa.Column(
            "updated_by",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
    )


def downgrade():
    op.drop_table("mcp_server_configurations")