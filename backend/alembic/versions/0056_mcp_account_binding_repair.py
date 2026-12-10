"""Repair legacy MCP credential bindings and nullable organization ownership."""

import sqlalchemy as sa
from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    db = op.get_bind()
    # Refuse conflicting identities before modifying either table.
    invalid = db.scalar(
        sa.text("""
        SELECT count(*) FROM mcp_connections c
        LEFT JOIN tenant_integrations t ON t.id = c.integration_id
        LEFT JOIN integration_definitions d ON d.id = t.integration_definition_id
        WHERE t.id IS NULL OR d.provider <> 'mcp'
           OR d.key <> 'mcp:' || c.server_name
           OR t.tenant_id <> coalesce(c.owner_id, c.organization_id)
           OR (c.owner_id IS NOT NULL AND t.installed_by_user_id <> c.owner_id)
           OR (t.provider_account_id IS NOT NULL
               AND t.provider_account_id <> c.provider_account_id)
    """)
    )
    if invalid:
        raise RuntimeError("MCP account binding conflict; export and repair identities first")
    conflict = db.scalar(
        sa.text("""
        SELECT count(*) FROM mcp_connections c
        JOIN tenant_integrations t ON t.id = c.integration_id
        JOIN tenant_integrations other
          ON other.tenant_id = t.tenant_id
         AND other.integration_definition_id = t.integration_definition_id
         AND other.provider_account_id = c.provider_account_id
         AND other.id <> t.id
    """)
    )
    if conflict:
        raise RuntimeError("MCP duplicate account binding; export and repair identities first")
    op.execute("""
        UPDATE tenant_integrations t SET provider_account_id = c.provider_account_id
        FROM mcp_connections c
        WHERE t.id = c.integration_id AND t.provider_account_id IS NULL
    """)
    op.alter_column("mcp_connections", "owner_id", existing_type=sa.String(), nullable=True)
    op.create_index("ix_mcp_connections_organization_id", "mcp_connections", ["organization_id"])


def downgrade() -> None:
    db = op.get_bind()
    if db.scalar(
        sa.text("""
        SELECT EXISTS(SELECT 1 FROM mcp_connections WHERE organization_id IS NOT NULL)
            OR EXISTS(SELECT 1 FROM mcp_connections
                      GROUP BY owner_id, server_name HAVING count(*) > 1)
            OR EXISTS(SELECT 1 FROM tenant_integrations
                      GROUP BY tenant_id, integration_definition_id HAVING count(*) > 1)
    """)
    ):
        raise RuntimeError(
            "MCP ownership cannot be downgraded safely; back up/export and use a forward migration"
        )
    op.drop_index("ix_mcp_connections_organization_id", table_name="mcp_connections")
    op.alter_column("mcp_connections", "owner_id", existing_type=sa.String(), nullable=False)
