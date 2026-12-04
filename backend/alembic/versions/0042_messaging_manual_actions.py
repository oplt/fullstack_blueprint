"""Add parent job correlation for explicitly gated resend.

Revision ID: 0042
Revises: 0041
"""

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("messaging_jobs", sa.Column("parent_job_id", sa.String(), nullable=True))
    op.create_foreign_key(
        "fk_messaging_job_parent",
        "messaging_jobs",
        "messaging_jobs",
        ["parent_job_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_messaging_jobs_parent_job_id", "messaging_jobs", ["parent_job_id"])


def downgrade() -> None:
    op.drop_index("ix_messaging_jobs_parent_job_id", table_name="messaging_jobs")
    op.drop_constraint("fk_messaging_job_parent", "messaging_jobs", type_="foreignkey")
    op.drop_column("messaging_jobs", "parent_job_id")
