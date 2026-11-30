"""Scope messaging dedupe by immutable installation identity and reconcile receipts.

Revision ID: 0021
Revises: 0020
"""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "messaging_installations",
        sa.Column("account_scope", sa.String(length=128), nullable=False, server_default="legacy"),
    )
    op.execute("UPDATE messaging_installations SET account_scope = COALESCE(remote_account_id, id)")

    for table in ("messaging_links", "messaging_jobs", "messaging_inbox", "messaging_receipts"):
        op.add_column(
            table,
            sa.Column(
                "installation_scope", sa.String(length=128), nullable=False, server_default="legacy"
            ),
        )

    op.add_column(
        "messaging_links",
        sa.Column("binding_epoch", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "messaging_jobs",
        sa.Column("binding_epoch", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "messaging_jobs",
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.execute(
        """
        UPDATE messaging_links l
        SET installation_scope = COALESCE(i.account_scope, 'legacy')
        FROM messaging_installations i
        WHERE l.installation_id = i.id
        """
    )
    op.execute(
        "UPDATE messaging_links SET installation_scope = 'legacy' WHERE installation_id IS NULL"
    )
    op.execute(
        """
        UPDATE messaging_jobs j
        SET installation_scope = COALESCE(i.account_scope, l.installation_scope)
        FROM messaging_links l
        LEFT JOIN messaging_installations i ON i.id = l.installation_id
        WHERE j.link_id = l.id
        """
    )
    op.execute(
        """
        UPDATE messaging_jobs j
        SET installation_scope = COALESCE(i.account_scope, 'legacy')
        FROM messaging_installations i
        WHERE j.installation_id = i.id AND j.installation_scope = 'legacy'
        """
    )
    for table in ("messaging_inbox", "messaging_receipts"):
        if table == "messaging_inbox":
            op.execute(
                """
                UPDATE messaging_inbox t
                SET installation_scope = COALESCE(i.account_scope, 'legacy')
                FROM messaging_installations i
                WHERE t.installation_id = i.id
                """
            )
            op.execute(
                "UPDATE messaging_inbox SET installation_scope = 'legacy' "
                "WHERE installation_id IS NULL"
            )
        else:
            op.execute(
                """
                UPDATE messaging_receipts t
                SET installation_scope = COALESCE(i.account_scope, 'legacy')
                FROM messaging_installations i
                WHERE t.installation_id = i.id
                """
            )
            op.execute(
                "UPDATE messaging_receipts SET installation_scope = 'legacy' "
                "WHERE installation_id IS NULL"
            )

    op.add_column("messaging_receipts", sa.Column("job_id", sa.String(length=36), nullable=True))
    op.add_column(
        "messaging_receipts", sa.Column("read_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.alter_column(
        "messaging_receipts", "applied_at", existing_type=sa.DateTime(timezone=True), nullable=True
    )
    op.create_foreign_key(
        "fk_messaging_receipts_job_id",
        "messaging_receipts",
        "messaging_jobs",
        ["job_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.drop_constraint("uq_messaging_provider_address", "messaging_links", type_="unique")
    op.create_index(
        "uq_messaging_provider_address_active",
        "messaging_links",
        ["provider", "address"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.drop_constraint("uq_messaging_event", "messaging_jobs", type_="unique")
    op.create_unique_constraint(
        "uq_messaging_event",
        "messaging_jobs",
        ["installation_scope", "provider", "event_key"],
    )
    op.drop_constraint("uq_messaging_inbox_event", "messaging_inbox", type_="unique")
    op.create_unique_constraint(
        "uq_messaging_inbox_event",
        "messaging_inbox",
        ["installation_scope", "provider", "event_key"],
    )
    op.drop_constraint("uq_messaging_receipt", "messaging_receipts", type_="unique")
    op.create_unique_constraint(
        "uq_messaging_receipt",
        "messaging_receipts",
        ["installation_scope", "provider", "provider_message_id", "status"],
    )
    op.drop_constraint(
        "uq_messaging_installation_remote", "messaging_installations", type_="unique"
    )
    op.create_index(
        "uq_messaging_installation_remote_active",
        "messaging_installations",
        ["provider", "remote_account_id"],
        unique=True,
        postgresql_where=sa.text("status != 'revoked'"),
    )
    op.create_index(
        "uq_messaging_installation_scope_active",
        "messaging_installations",
        ["provider", "account_scope"],
        unique=True,
        postgresql_where=sa.text("status != 'revoked'"),
    )
    op.create_index(
        "ix_messaging_receipt_unapplied",
        "messaging_receipts",
        ["installation_scope", "provider", "provider_message_id"],
        postgresql_where=sa.text("applied_at IS NULL"),
    )


def downgrade():
    op.drop_index("ix_messaging_receipt_unapplied", table_name="messaging_receipts")
    op.drop_index("uq_messaging_installation_scope_active", table_name="messaging_installations")
    op.drop_index("uq_messaging_installation_remote_active", table_name="messaging_installations")
    op.create_unique_constraint(
        "uq_messaging_installation_remote",
        "messaging_installations",
        ["provider", "remote_account_id"],
    )
    op.drop_constraint("uq_messaging_receipt", "messaging_receipts", type_="unique")
    op.create_unique_constraint(
        "uq_messaging_receipt",
        "messaging_receipts",
        ["provider", "provider_message_id", "status"],
    )
    op.drop_constraint("uq_messaging_inbox_event", "messaging_inbox", type_="unique")
    op.create_unique_constraint(
        "uq_messaging_inbox_event",
        "messaging_inbox",
        ["provider", "event_key"],
    )
    op.drop_constraint("uq_messaging_event", "messaging_jobs", type_="unique")
    op.create_unique_constraint(
        "uq_messaging_event",
        "messaging_jobs",
        ["provider", "event_key"],
    )
    op.drop_index("uq_messaging_provider_address_active", table_name="messaging_links")
    op.create_unique_constraint(
        "uq_messaging_provider_address",
        "messaging_links",
        ["provider", "address"],
    )
    op.drop_constraint("fk_messaging_receipts_job_id", "messaging_receipts", type_="foreignkey")
    op.drop_column("messaging_receipts", "read_at")
    op.drop_column("messaging_receipts", "job_id")
    op.alter_column(
        "messaging_receipts",
        "applied_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )
    op.drop_column("messaging_jobs", "binding_epoch")
    op.drop_column("messaging_jobs", "read_at")
    op.drop_column("messaging_links", "binding_epoch")
    for table in ("messaging_receipts", "messaging_inbox", "messaging_jobs", "messaging_links"):
        op.drop_column(table, "installation_scope")
    op.drop_column("messaging_installations", "account_scope")
