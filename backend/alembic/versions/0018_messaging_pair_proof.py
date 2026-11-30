"""Bind pairing proofs to their installation generation and actual inbound time."""

import sqlalchemy as sa

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "messaging_pairs",
        sa.Column("installation_generation", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "messaging_pairs", sa.Column("proof_received_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "messaging_pairs", sa.Column("provider_event_at", sa.DateTime(timezone=True), nullable=True)
    )
    # Old proofs have no trustworthy provider time/generation. Require a new proof.
    op.execute(
        "UPDATE messaging_pairs SET status = 'expired' WHERE status IN ('pending', 'pending_confirmation')"
    )


def downgrade():
    op.drop_column("messaging_pairs", "provider_event_at")
    op.drop_column("messaging_pairs", "proof_received_at")
    op.drop_column("messaging_pairs", "installation_generation")
