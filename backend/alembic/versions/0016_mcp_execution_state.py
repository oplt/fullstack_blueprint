"""Track MCP connection health and optimistic execution generations."""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("mcp_connections", sa.Column("status", sa.String(32), nullable=False, server_default="pending"))
    op.add_column("mcp_connections", sa.Column("generation", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("mcp_connections", sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("mcp_connections", sa.Column("error_code", sa.String(64), nullable=True))
    op.create_index("ix_mcp_connections_status", "mcp_connections", ["status"])
    op.execute("UPDATE mcp_connections SET status = 'connected' WHERE discovered_at IS NOT NULL")


def downgrade():
    op.drop_index("ix_mcp_connections_status", table_name="mcp_connections")
    op.drop_column("mcp_connections", "error_code")
    op.drop_column("mcp_connections", "last_checked_at")
    op.drop_column("mcp_connections", "generation")
    op.drop_column("mcp_connections", "status")
