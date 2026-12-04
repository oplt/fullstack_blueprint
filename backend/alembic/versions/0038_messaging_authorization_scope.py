"""Add explicit messaging installation and job authorization scope.

Revision ID: 0038
Revises: 0037
"""

import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "messaging_installations",
        sa.Column("scope", sa.String(length=16), nullable=False, server_default="deployment"),
    )
    op.add_column(
        "messaging_installations", sa.Column("organization_id", sa.String(), nullable=True)
    )
    op.add_column("messaging_installations", sa.Column("project_id", sa.String(), nullable=True))
    op.add_column(
        "messaging_installations",
        sa.Column("allow_text", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_foreign_key(
        "fk_messaging_installation_organization",
        "messaging_installations",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_messaging_installation_scope",
        "messaging_installations",
        "scope IN ('deployment', 'personal', 'organization')",
    )
    op.create_index(
        "ix_messaging_installation_organization",
        "messaging_installations",
        ["organization_id"],
    )

    op.add_column("messaging_jobs", sa.Column("owner_user_id", sa.String(), nullable=True))
    op.add_column("messaging_jobs", sa.Column("tenant_id", sa.String(length=128), nullable=True))
    op.add_column("messaging_jobs", sa.Column("organization_id", sa.String(), nullable=True))
    op.add_column("messaging_jobs", sa.Column("project_id", sa.String(), nullable=True))
    op.add_column(
        "messaging_jobs", sa.Column("processing_policy", sa.String(length=16), nullable=True)
    )
    op.add_column(
        "messaging_jobs",
        sa.Column(
            "authorization_scope",
            sa.String(length=16),
            nullable=False,
            server_default="deployment",
        ),
    )
    op.add_column(
        "messaging_jobs",
        sa.Column("scope_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_messaging_jobs_owner_user_id", "messaging_jobs", ["owner_user_id"])
    op.create_index("ix_messaging_jobs_organization_id", "messaging_jobs", ["organization_id"])

    # Existing installations remain deployment-scoped (never organization) until
    # an administrator explicitly migrates them. Historical jobs get immutable
    # best-effort identity snapshots from their link/installation.
    op.execute(
        "UPDATE messaging_jobs j SET owner_user_id = l.user_id "
        "FROM messaging_links l WHERE j.link_id = l.id"
    )
    op.execute(
        "UPDATE messaging_jobs j SET tenant_id = COALESCE(i.tenant_id, 'deployment'), "
        "organization_id = i.organization_id, authorization_scope = i.scope, "
        "scope_version = j.installation_generation "
        "FROM messaging_installations i WHERE j.installation_id = i.id"
    )
    op.execute("UPDATE messaging_jobs SET tenant_id = 'deployment' WHERE tenant_id IS NULL")
    op.execute(
        "UPDATE messaging_jobs SET scope_version = installation_generation "
        "WHERE scope_version = 0 AND installation_generation > 0"
    )


def downgrade() -> None:
    op.drop_index("ix_messaging_jobs_organization_id", table_name="messaging_jobs")
    op.drop_index("ix_messaging_jobs_owner_user_id", table_name="messaging_jobs")
    op.drop_column("messaging_jobs", "scope_version")
    op.drop_column("messaging_jobs", "authorization_scope")
    op.drop_column("messaging_jobs", "processing_policy")
    op.drop_column("messaging_jobs", "project_id")
    op.drop_column("messaging_jobs", "organization_id")
    op.drop_column("messaging_jobs", "tenant_id")
    op.drop_column("messaging_jobs", "owner_user_id")

    op.drop_index("ix_messaging_installation_organization", table_name="messaging_installations")
    op.drop_constraint("ck_messaging_installation_scope", "messaging_installations", type_="check")
    op.drop_constraint(
        "fk_messaging_installation_organization",
        "messaging_installations",
        type_="foreignkey",
    )
    op.drop_column("messaging_installations", "allow_text")
    op.drop_column("messaging_installations", "project_id")
    op.drop_column("messaging_installations", "organization_id")
    op.drop_column("messaging_installations", "scope")
