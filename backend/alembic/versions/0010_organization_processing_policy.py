"""Persist organization confidentiality policy.

Revision ID: 0010
Revises: 0009
"""

from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "organizations",
        sa.Column(
            "processing_policy", sa.String(16), nullable=False, server_default="cloud_allowed"
        ),
    )
    op.create_check_constraint(
        "ck_organizations_processing_policy",
        "organizations",
        "processing_policy IN ('local_only', 'hybrid', 'cloud_allowed')",
    )


def downgrade():
    op.drop_constraint("ck_organizations_processing_policy", "organizations", type_="check")
    op.drop_column("organizations", "processing_policy")
