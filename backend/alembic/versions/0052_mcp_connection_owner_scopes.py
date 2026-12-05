"""MCP-B02: owner scopes for MCP connections and multi-account credentials.

Adds explicit personal/organization ownership to MCP connections, a stable
per-account discriminator, and partial unique indexes so generic non-MCP
integrations keep their previous one-row-per-tenant uniqueness.

Revision ID: 0052
Revises: 0051
"""

import sqlalchemy as sa
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "mcp_connections",
        sa.Column("organization_id", sa.String(), nullable=True),
    )
    op.add_column(
        "mcp_connections",
        sa.Column("label", sa.String(120), nullable=True),
    )
    op.add_column(
        "mcp_connections",
        sa.Column("provider_account_id", sa.String(128), nullable=True),
    )
    # Existing personal rows keep their identity; each becomes its own account
    # under a generated connection key (manual bearer tokens have no verified
    # provider subject yet).
    op.execute(
        "UPDATE mcp_connections "
        "SET provider_account_id = 'manual-' || gen_random_uuid()::text "
        "WHERE provider_account_id IS NULL"
    )
    op.alter_column("mcp_connections", "provider_account_id", nullable=False)
    op.create_foreign_key(
        "fk_mcp_connections_organization",
        "mcp_connections",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint("uq_mcp_owner_server", "mcp_connections", type_="unique")
    op.create_check_constraint(
        "ck_mcp_owner_scope",
        "mcp_connections",
        "(owner_id IS NULL) <> (organization_id IS NULL)",
    )
    op.create_index(
        "uq_mcp_personal_server_account",
        "mcp_connections",
        ["owner_id", "server_name", "provider_account_id"],
        unique=True,
        postgresql_where=sa.text("owner_id IS NOT NULL"),
    )
    op.create_index(
        "uq_mcp_organization_server_account",
        "mcp_connections",
        ["organization_id", "server_name", "provider_account_id"],
        unique=True,
        postgresql_where=sa.text("organization_id IS NOT NULL"),
    )
    op.create_index(
        "ix_mcp_organization_status_page",
        "mcp_connections",
        ["organization_id", "status", "created_at", "id"],
    )
    op.add_column(
        "tenant_integrations",
        sa.Column("provider_account_id", sa.String(128), nullable=True),
    )
    op.drop_constraint("uq_tenant_integration", "tenant_integrations", type_="unique")
    op.create_index(
        "uq_tenant_integration",
        "tenant_integrations",
        ["tenant_id", "integration_definition_id"],
        unique=True,
        postgresql_where=sa.text("provider_account_id IS NULL"),
    )
    op.create_index(
        "uq_tenant_integration_account",
        "tenant_integrations",
        ["tenant_id", "integration_definition_id", "provider_account_id"],
        unique=True,
        postgresql_where=sa.text("provider_account_id IS NOT NULL"),
    )


def downgrade() -> None:
    # Best effort only: rows that already use multiple accounts per
    # owner/server cannot map back to uq_mcp_owner_server and must be pruned
    # before downgrading.
    op.drop_index("uq_tenant_integration_account", table_name="tenant_integrations")
    op.drop_index("uq_tenant_integration", table_name="tenant_integrations")
    op.create_unique_constraint(
        "uq_tenant_integration",
        "tenant_integrations",
        ["tenant_id", "integration_definition_id"],
    )
    op.drop_column("tenant_integrations", "provider_account_id")
    op.drop_index("ix_mcp_organization_status_page", table_name="mcp_connections")
    op.drop_index("uq_mcp_organization_server_account", table_name="mcp_connections")
    op.drop_index("uq_mcp_personal_server_account", table_name="mcp_connections")
    op.drop_constraint("ck_mcp_owner_scope", "mcp_connections", type_="check")
    op.create_unique_constraint(
        "uq_mcp_owner_server", "mcp_connections", ["owner_id", "server_name"]
    )
    op.drop_constraint("fk_mcp_connections_organization", "mcp_connections", type_="foreignkey")
    op.drop_column("mcp_connections", "provider_account_id")
    op.drop_column("mcp_connections", "label")
    op.drop_column("mcp_connections", "organization_id")
