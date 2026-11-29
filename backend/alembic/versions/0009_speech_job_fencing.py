"""Add job fencing, retry backoff, reprocess parent and durable deletion targets.

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-29
"""

from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "speech_jobs", sa.Column("parent_transcript_id", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "speech_jobs",
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "speech_deletion_targets",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("recording_id", sa.String(length=64), nullable=True),
        sa.Column("object_key", sa.String(length=1024), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=256), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_speech_deletion_targets_recording_id",
        "speech_deletion_targets",
        ["recording_id"],
    )
    op.create_index(
        "ix_speech_deletion_targets_due",
        "speech_deletion_targets",
        ["status", "next_attempt_at"],
    )


def downgrade():
    op.drop_index("ix_speech_deletion_targets_due", table_name="speech_deletion_targets")
    op.drop_index(
        "ix_speech_deletion_targets_recording_id", table_name="speech_deletion_targets"
    )
    op.drop_table("speech_deletion_targets")
    op.drop_column("speech_jobs", "next_attempt_at")
    op.drop_column("speech_jobs", "parent_transcript_id")
