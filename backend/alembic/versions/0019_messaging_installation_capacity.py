"""Index bounded installation admission queries."""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "ix_messaging_job_installation_time",
        "messaging_jobs",
        ["installation_id", "provider", "created_at"],
    )


def downgrade():
    op.drop_index("ix_messaging_job_installation_time", table_name="messaging_jobs")
