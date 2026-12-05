"""Prevent ambiguous duplicate Telegram generic webhook secrets.

Revision ID: 0050
Revises: 0049
"""

import sqlalchemy as sa
from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_messaging_installation_telegram_secret",
        "messaging_installations",
        ["webhook_secret_digest"],
        unique=True,
        postgresql_where=sa.text(
            "provider = 'telegram' AND webhook_secret_digest IS NOT NULL AND status != 'revoked'"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_messaging_installation_telegram_secret",
        table_name="messaging_installations",
    )
