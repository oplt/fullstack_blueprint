"""Enforce one usage record per AI run without discarding historical records.

If duplicates exist, reconcile them explicitly before retrying this migration.
"""

from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("LOCK TABLE ai_usage_records IN SHARE ROW EXCLUSIVE MODE")
    duplicate = op.get_bind().scalar(
        sa.text("SELECT run_id FROM ai_usage_records GROUP BY run_id HAVING count(*) > 1 LIMIT 1")
    )
    if duplicate:
        raise RuntimeError("Duplicate AI usage records exist; reconcile before migrating")
    op.create_unique_constraint("uq_ai_usage_record_run", "ai_usage_records", ["run_id"])
    op.execute(
        "UPDATE ai_evaluation_runs SET lease_expires_at = CURRENT_TIMESTAMP "
        "WHERE status = 'running' AND lease_expires_at IS NULL"
    )


def downgrade():
    op.drop_constraint("uq_ai_usage_record_run", "ai_usage_records", type_="unique")
