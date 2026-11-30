"""Fence messaging sends and quarantine ambiguous historical identities.

Revision ID: 0022
Revises: 0021
"""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("messaging_pairs", sa.Column("installation_scope", sa.String(128), nullable=False, server_default="legacy"))
    op.create_index("ix_messaging_receipts_job_id", "messaging_receipts", ["job_id"])
    op.add_column("messaging_receipts", sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")))
    op.add_column(
        "messaging_installations",
        sa.Column("webhook_status", sa.String(32), nullable=False, server_default="unknown"),
    )
    op.add_column(
        "messaging_installations",
        sa.Column("last_webhook_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "messaging_jobs",
        sa.Column("installation_generation", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("messaging_jobs", sa.Column("recipient_address", sa.String(64), nullable=True))
    op.add_column("messaging_jobs", sa.Column("send_token", sa.String(36), nullable=True))
    # Never deliver historical queued work to a binding which may have changed.
    op.execute(
        "UPDATE messaging_jobs SET status='cancelled', error='binding_snapshot_missing', claim_token=NULL, lease_expires_at=NULL, completed_at=now() WHERE status IN ('pending','generating','ready_to_send')"
    )
    op.execute(
        "UPDATE messaging_jobs SET status='uncertain', delivery_status='uncertain', claim_token=NULL, lease_expires_at=NULL, completed_at=now() WHERE status='sending'"
    )
    # Old WhatsApp IDs included a Graph version. Quarantine colliding accounts
    # before normalizing; retain all rows and credentials for operator review.
    op.execute("""UPDATE messaging_installations SET status='revoked', error_code='ambiguous_account_scope', generation=generation+1
        WHERE (provider, split_part(remote_account_id, ':', 1)) IN (
            SELECT provider, split_part(remote_account_id, ':', 1) FROM messaging_installations
            WHERE status != 'revoked' AND remote_account_id IS NOT NULL
            GROUP BY provider, split_part(remote_account_id, ':', 1) HAVING count(*) > 1)""")
    op.execute(
        "UPDATE messaging_installations SET remote_account_id=split_part(remote_account_id, ':', 1), account_scope=split_part(remote_account_id, ':', 1) WHERE provider='whatsapp' AND remote_account_id ~ '^[0-9]+[:]v[0-9]+\\.[0-9]+$'"
    )
    # Scope historical records through their original installation, never through
    # a link whose address/installation may have been overwritten by re-pairing.
    for table in ("messaging_links", "messaging_jobs", "messaging_inbox", "messaging_receipts", "messaging_pairs"):
        op.execute(
            f"UPDATE {table} t SET installation_scope=CASE WHEN i.error_code='ambiguous_account_scope' THEN 'quarantine:' || i.id ELSE i.account_scope END FROM messaging_installations i WHERE t.installation_id=i.id"
        )
    op.execute("UPDATE messaging_jobs SET installation_scope='legacy' WHERE installation_id IS NULL")
    op.execute("UPDATE messaging_pairs SET status='cancelled', consumed_at=now() WHERE installation_id IS NULL AND status IN ('pending','pending_confirmation')")
    op.execute(
        "UPDATE messaging_links SET status='requires_repair', binding_epoch=binding_epoch+1 WHERE installation_id IS NULL OR installation_id IN (SELECT id FROM messaging_installations WHERE status='revoked')"
    )
    # Unknown receipts from the old implementation were incorrectly marked applied.
    op.execute("UPDATE messaging_receipts SET applied_at=NULL WHERE job_id IS NULL")
    # Historical duplicate correlations cannot be assigned safely. Preserve the
    # provider ID and outcome under a quarantined namespace.
    op.execute("""UPDATE messaging_jobs SET installation_scope='quarantine:' || id, delivery_status='uncertain', error='ambiguous_receipt_correlation'
        WHERE provider='whatsapp' AND (installation_scope,provider_message_id) IN (
            SELECT installation_scope,provider_message_id FROM messaging_jobs WHERE provider='whatsapp' AND provider_message_id IS NOT NULL
            GROUP BY installation_scope,provider_message_id HAVING count(*)>1)""")
    op.create_index(
        "uq_messaging_job_provider_correlation",
        "messaging_jobs",
        ["installation_scope", "provider", "provider_message_id"],
        unique=True,
        postgresql_where=sa.text("provider = 'whatsapp' AND provider_message_id IS NOT NULL"),
    )


def downgrade():
    raise RuntimeError(
        "Messaging fencing migration is forward-only; restore a reviewed backup to roll back"
    )
