"""Persist personal MCP connections and approved tool fingerprints."""
import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mcp_connections",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("owner_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("integration_id", sa.String(), sa.ForeignKey("tenant_integrations.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("server_name", sa.String(160), nullable=False),
        sa.Column("endpoint_hash", sa.String(64), nullable=False),
        sa.Column("catalog", sa.JSON(), nullable=False),
        sa.Column("approved", sa.JSON(), nullable=False),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("owner_id", "server_name", name="uq_mcp_owner_server"),
    )
    op.create_index("ix_mcp_connections_owner_id", "mcp_connections", ["owner_id"])


def downgrade():
    op.drop_index("ix_mcp_connections_owner_id", table_name="mcp_connections")
    op.drop_table("mcp_connections")
