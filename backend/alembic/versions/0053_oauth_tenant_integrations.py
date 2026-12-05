"""Add OAuth columns to tenant_integrations table.

Revision ID: 0053
Revises: 0052
"""

import sqlalchemy as sa
from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tenant_integrations", sa.Column("oauth_client_id", sa.String(256), nullable=True))
    op.add_column("tenant_integrations", sa.Column("oauth_client_secret_encrypted", sa.Text, nullable=True))
    op.add_column("tenant_integrations", sa.Column("oauth_refresh_token", sa.Text, nullable=True))
    op.add_column("tenant_integrations", sa.Column("oauth_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tenant_integrations", sa.Column("oauth_state", sa.String(128), nullable=True))
    op.add_column("tenant_integrations", sa.Column("oauth_pkce_verifier", sa.String(128), nullable=True))
    op.add_column("tenant_integrations", sa.Column("oauth_provider", sa.String(64), nullable=True))
    op.add_column("tenant_integrations", sa.Column("oauth_authorization_code", sa.Text, nullable=True))
    op.add_column("tenant_integrations", sa.Column("oauth_token_last_verified_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("tenant_integrations", "oauth_client_id")
    op.drop_column("tenant_integrations", "oauth_client_secret_encrypted")
    op.drop_column("tenant_integrations", "oauth_refresh_token")
    op.drop_column("tenant_integrations", "oauth_expires_at")
    op.drop_column("tenant_integrations", "oauth_state")
    op.drop_column("tenant_integrations", "oauth_pkce_verifier")
    op.drop_column("tenant_integrations", "oauth_provider")
    op.drop_column("tenant_integrations", "oauth_authorization_code")
    op.drop_column("tenant_integrations", "oauth_token_last_verified_at")
