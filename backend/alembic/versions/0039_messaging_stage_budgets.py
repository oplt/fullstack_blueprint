"""Split generation and delivery budgets with immutable deadlines.

Revision ID: 0039
Revises: 0038
"""

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "messaging_jobs",
        sa.Column("generation_attempt_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "messaging_jobs",
        sa.Column("delivery_attempt_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "messaging_jobs",
        sa.Column("admission_deferrals", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "messaging_jobs",
        sa.Column(
            "deadline_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now() + interval '30 days'"),
        ),
    )
    op.add_column("messaging_jobs", sa.Column("ai_run_phase", sa.String(length=16), nullable=True))
    op.add_column("messaging_jobs", sa.Column("prompt_version_id", sa.String(), nullable=True))

    # Conservative migration: never grant fresh retries to legacy or uncertain
    # work. The old shared counter is charged against both stage budgets.
    op.execute(
        "UPDATE messaging_jobs SET generation_attempt_count = attempt_count, "
        "delivery_attempt_count = attempt_count"
    )
    op.execute(
        "UPDATE messaging_jobs j SET prompt_version_id = r.prompt_version_id, "
        "ai_run_phase = CASE WHEN j.reply IS NOT NULL THEN 'completed' ELSE 'reserved' END "
        "FROM ai_runs r WHERE j.ai_run_id = r.id"
    )


def downgrade() -> None:
    op.drop_column("messaging_jobs", "prompt_version_id")
    op.drop_column("messaging_jobs", "ai_run_phase")
    op.drop_column("messaging_jobs", "deadline_at")
    op.drop_column("messaging_jobs", "admission_deferrals")
    op.drop_column("messaging_jobs", "delivery_attempt_count")
    op.drop_column("messaging_jobs", "generation_attempt_count")
