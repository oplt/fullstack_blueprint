"""Harden speech job idempotency, upload accounting and transcript lineage.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-29
"""

from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "speech_recordings",
        sa.Column("total_audio_bytes", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "speech_recordings",
        sa.Column("transcript_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "speech_transcripts",
        sa.Column("parent_transcript_id", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_speech_transcripts_parent",
        "speech_transcripts",
        ["parent_transcript_id"],
    )
    op.add_column(
        "speech_jobs",
        sa.Column("organization_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "speech_jobs",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "speech_jobs",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.drop_constraint("uq_speech_jobs_idempotency", "speech_jobs", type_="unique")
    op.create_unique_constraint(
        "uq_speech_jobs_recording_operation_key",
        "speech_jobs",
        ["recording_id", "job_type", "idempotency_key"],
    )
    op.create_index(
        "ix_speech_jobs_claim",
        "speech_jobs",
        ["status", "lease_expires_at"],
    )


def downgrade():
    op.drop_index("ix_speech_jobs_claim", table_name="speech_jobs")
    op.drop_constraint(
        "uq_speech_jobs_recording_operation_key", "speech_jobs", type_="unique"
    )
    op.create_unique_constraint(
        "uq_speech_jobs_idempotency", "speech_jobs", ["idempotency_key"]
    )
    op.drop_column("speech_jobs", "heartbeat_at")
    op.drop_column("speech_jobs", "lease_expires_at")
    op.drop_column("speech_jobs", "organization_id")
    op.drop_index("ix_speech_transcripts_parent", table_name="speech_transcripts")
    op.drop_column("speech_transcripts", "parent_transcript_id")
    op.drop_column("speech_recordings", "transcript_version")
    op.drop_column("speech_recordings", "total_audio_bytes")
