"""Harden messaging installations, pairing proof and crash-safe queue state.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-01
"""

from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "messaging_installations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=True),
        sa.Column("tenant_id", sa.String(length=128), nullable=True),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("health_status", sa.String(length=24), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("encrypted_credentials", sa.Text(), nullable=True),
        sa.Column("remote_account_id", sa.String(length=128), nullable=True),
        sa.Column("remote_account_hint", sa.String(length=64), nullable=True),
        sa.Column("webhook_secret_digest", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider", "remote_account_id", name="uq_messaging_installation_remote"
        ),
    )
    op.create_index(
        "ix_messaging_installation_provider_status",
        "messaging_installations",
        ["provider", "status"],
    )
    op.create_index(
        "ix_messaging_installations_owner_user_id", "messaging_installations", ["owner_user_id"]
    )
    op.create_index(
        "ix_messaging_installations_tenant_id", "messaging_installations", ["tenant_id"]
    )
    op.create_index("ix_messaging_installations_status", "messaging_installations", ["status"])

    op.add_column("messaging_links", sa.Column("installation_id", sa.String(), nullable=True))
    op.add_column(
        "messaging_links",
        sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
    )
    op.add_column(
        "messaging_links", sa.Column("generation", sa.Integer(), nullable=False, server_default="0")
    )
    op.create_foreign_key(
        "fk_messaging_links_installation_id",
        "messaging_links",
        "messaging_installations",
        ["installation_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_messaging_links_installation_id", "messaging_links", ["installation_id"])
    op.create_index("ix_messaging_links_status", "messaging_links", ["status"])
    op.create_index(
        "ix_messaging_link_installation_address",
        "messaging_links",
        ["installation_id", "address"],
    )
    op.alter_column("messaging_links", "status", server_default=None)
    op.alter_column("messaging_links", "generation", server_default=None)

    op.add_column("messaging_pairs", sa.Column("installation_id", sa.String(), nullable=True))
    op.add_column(
        "messaging_pairs",
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
    )
    op.add_column(
        "messaging_pairs",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.add_column(
        "messaging_pairs", sa.Column("remote_address", sa.String(length=64), nullable=True)
    )
    op.add_column("messaging_pairs", sa.Column("remote_name", sa.String(length=120), nullable=True))
    op.add_column(
        "messaging_pairs", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "messaging_pairs", sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_foreign_key(
        "fk_messaging_pairs_installation_id",
        "messaging_pairs",
        "messaging_installations",
        ["installation_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_messaging_pairs_installation_id", "messaging_pairs", ["installation_id"])
    op.create_index("ix_messaging_pairs_status", "messaging_pairs", ["status"])
    op.create_index("ix_messaging_pair_user_status", "messaging_pairs", ["user_id", "status"])
    op.alter_column("messaging_pairs", "status", server_default=None)
    op.alter_column("messaging_pairs", "created_at", server_default=None)

    op.add_column("messaging_jobs", sa.Column("installation_id", sa.String(), nullable=True))
    op.add_column("messaging_jobs", sa.Column("claim_token", sa.String(length=36), nullable=True))
    op.add_column(
        "messaging_jobs", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "messaging_jobs",
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "messaging_jobs",
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("messaging_jobs", sa.Column("ai_run_id", sa.String(), nullable=True))
    op.add_column(
        "messaging_jobs", sa.Column("delivery_status", sa.String(length=32), nullable=True)
    )
    op.add_column(
        "messaging_jobs",
        sa.Column("provider_accepted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "messaging_jobs", sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "messaging_jobs", sa.Column("retry_after_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "messaging_jobs", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_foreign_key(
        "fk_messaging_jobs_installation_id",
        "messaging_jobs",
        "messaging_installations",
        ["installation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_messaging_jobs_installation_id", "messaging_jobs", ["installation_id"])
    op.create_index("ix_messaging_jobs_status", "messaging_jobs", ["status"])
    op.create_index("ix_messaging_jobs_claim_token", "messaging_jobs", ["claim_token"])
    op.create_index(
        "ix_messaging_job_ready",
        "messaging_jobs",
        ["status", "next_attempt_at", "created_at"],
    )
    op.create_index("ix_messaging_job_lease", "messaging_jobs", ["status", "lease_expires_at"])

    # Legacy statuses: never auto-resend work that may already have reached a
    # provider. queued had not started, so it is safe to process; processing and
    # sent are ambiguous/accepted respectively.
    op.execute(
        "UPDATE messaging_jobs SET next_attempt_at = created_at WHERE next_attempt_at IS NULL"
    )
    op.execute("UPDATE messaging_jobs SET status = 'pending' WHERE status = 'queued'")
    op.execute(
        "UPDATE messaging_jobs SET status = 'uncertain', error = 'legacy_interrupted' WHERE status = 'processing'"
    )
    op.execute(
        "UPDATE messaging_jobs SET status = 'accepted', delivery_status = 'accepted' WHERE status = 'sent'"
    )
    op.alter_column("messaging_jobs", "next_attempt_at", nullable=False)
    op.alter_column("messaging_jobs", "attempt_count", server_default=None)

    op.create_table(
        "messaging_inbox",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("installation_id", sa.String(), nullable=True),
        sa.Column("event_key", sa.String(length=255), nullable=False),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("job_id", sa.String(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["installation_id"], ["messaging_installations.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["job_id"], ["messaging_jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "event_key", name="uq_messaging_inbox_event"),
    )
    op.create_index("ix_messaging_inbox_received", "messaging_inbox", ["received_at"])
    op.create_index("ix_messaging_inbox_installation_id", "messaging_inbox", ["installation_id"])

    op.create_table(
        "messaging_receipts",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("installation_id", sa.String(), nullable=True),
        sa.Column("provider_message_id", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["installation_id"], ["messaging_installations.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider", "provider_message_id", "status", name="uq_messaging_receipt"
        ),
    )
    op.create_index(
        "ix_messaging_receipt_message", "messaging_receipts", ["provider", "provider_message_id"]
    )
    op.create_index(
        "ix_messaging_receipts_installation_id", "messaging_receipts", ["installation_id"]
    )


def downgrade():
    op.drop_index("ix_messaging_receipts_installation_id", table_name="messaging_receipts")
    op.drop_index("ix_messaging_receipt_message", table_name="messaging_receipts")
    op.drop_table("messaging_receipts")
    op.drop_index("ix_messaging_inbox_installation_id", table_name="messaging_inbox")
    op.drop_index("ix_messaging_inbox_received", table_name="messaging_inbox")
    op.drop_table("messaging_inbox")

    # Map new states back to the legacy vocabulary without resending anything.
    op.execute("UPDATE messaging_jobs SET status = 'queued' WHERE status = 'pending'")
    op.execute(
        "UPDATE messaging_jobs SET status = 'processing' WHERE status IN ('generating', 'ready_to_send', 'sending')"
    )
    op.execute("UPDATE messaging_jobs SET status = 'sent' WHERE status = 'accepted'")

    op.drop_index("ix_messaging_job_lease", table_name="messaging_jobs")
    op.drop_index("ix_messaging_job_ready", table_name="messaging_jobs")
    op.drop_index("ix_messaging_jobs_claim_token", table_name="messaging_jobs")
    op.drop_index("ix_messaging_jobs_status", table_name="messaging_jobs")
    op.drop_index("ix_messaging_jobs_installation_id", table_name="messaging_jobs")
    op.drop_constraint("fk_messaging_jobs_installation_id", "messaging_jobs", type_="foreignkey")
    for column in (
        "completed_at",
        "retry_after_at",
        "delivered_at",
        "provider_accepted_at",
        "delivery_status",
        "ai_run_id",
        "next_attempt_at",
        "attempt_count",
        "lease_expires_at",
        "claim_token",
        "installation_id",
    ):
        op.drop_column("messaging_jobs", column)

    op.drop_index("ix_messaging_pair_user_status", table_name="messaging_pairs")
    op.drop_index("ix_messaging_pairs_status", table_name="messaging_pairs")
    op.drop_index("ix_messaging_pairs_installation_id", table_name="messaging_pairs")
    op.drop_constraint("fk_messaging_pairs_installation_id", "messaging_pairs", type_="foreignkey")
    for column in (
        "consumed_at",
        "confirmed_at",
        "remote_name",
        "remote_address",
        "created_at",
        "status",
        "installation_id",
    ):
        op.drop_column("messaging_pairs", column)

    op.drop_index("ix_messaging_link_installation_address", table_name="messaging_links")
    op.drop_index("ix_messaging_links_status", table_name="messaging_links")
    op.drop_index("ix_messaging_links_installation_id", table_name="messaging_links")
    op.drop_constraint("fk_messaging_links_installation_id", "messaging_links", type_="foreignkey")
    for column in ("generation", "status", "installation_id"):
        op.drop_column("messaging_links", column)

    op.drop_index("ix_messaging_installations_status", table_name="messaging_installations")
    op.drop_index("ix_messaging_installations_tenant_id", table_name="messaging_installations")
    op.drop_index("ix_messaging_installations_owner_user_id", table_name="messaging_installations")
    op.drop_index("ix_messaging_installation_provider_status", table_name="messaging_installations")
    op.drop_table("messaging_installations")
