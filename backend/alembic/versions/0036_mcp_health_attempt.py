"""Fence overlapping MCP health and discovery requests.

Revision ID: 0036
Revises: 0035
"""

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "mcp_connections",
        sa.Column("health_attempt", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.execute(
        "UPDATE mcp_server_configurations "
        "SET configuration = "
        "(configuration::jsonb || jsonb_build_object('legacy_empty_epoch', true))::json "
        "WHERE jsonb_typeof(configuration::jsonb) = 'object' "
        "AND coalesce(configuration->>'authorization_revision', '') = ''"
    )
    op.create_index(
        "ix_mcp_owner_status_page", "mcp_connections", ["owner_id", "status", "created_at", "id"]
    )
    op.create_index(
        "ix_mcp_audit_activity_page",
        "integration_audit_events",
        ["tenant_id", "integration_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_mcp_audit_activity_page", table_name="integration_audit_events")
    op.drop_index("ix_mcp_owner_status_page", table_name="mcp_connections")
    op.execute(
        "UPDATE mcp_server_configurations "
        "SET configuration = (configuration::jsonb - 'legacy_empty_epoch')::json "
        "WHERE configuration::jsonb ? 'legacy_empty_epoch'"
    )
    op.drop_column("mcp_connections", "health_attempt")
