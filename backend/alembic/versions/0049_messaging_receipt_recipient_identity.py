"""Scope receipt uniqueness by verified recipient identity.

Revision ID: 0049
Revises: 0048
"""

from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("uq_messaging_receipt", "messaging_receipts", type_="unique")
    op.create_unique_constraint(
        "uq_messaging_receipt",
        "messaging_receipts",
        [
            "installation_scope",
            "provider",
            "provider_message_id",
            "status",
            "recipient_address",
        ],
    )


def downgrade() -> None:
    op.drop_constraint("uq_messaging_receipt", "messaging_receipts", type_="unique")
    op.create_unique_constraint(
        "uq_messaging_receipt",
        "messaging_receipts",
        [
            "installation_scope",
            "provider",
            "provider_message_id",
            "status",
        ],
    )
