"""Add persistent speech recordings, audio assets, transcripts and jobs.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29
"""

from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "speech_recordings",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("organization_id", sa.String(length=128), nullable=True),
        sa.Column("project_id", sa.String(length=128), nullable=True),
        sa.Column("conversation_id", sa.String(length=64), nullable=True),
        sa.Column("mode", sa.String(length=24), nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("retention", sa.String(length=24), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_speech_recordings_user_id", "speech_recordings", ["user_id"])
    op.create_index(
        "ix_speech_recordings_user_created",
        "speech_recordings",
        ["user_id", "created_at"],
    )
    op.create_index(
        "ix_speech_recordings_org_created",
        "speech_recordings",
        ["organization_id", "created_at"],
    )

    op.create_table(
        "speech_audio_assets",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("recording_id", sa.String(length=64), nullable=False),
        sa.Column("track_id", sa.String(length=64), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("object_key", sa.String(length=1024), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("codec", sa.String(length=32), nullable=True),
        sa.Column("channels", sa.Integer(), nullable=True),
        sa.Column("sample_rate", sa.Integer(), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("is_original", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["recording_id"], ["speech_recordings.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "recording_id",
            "track_id",
            "sequence",
            name="uq_speech_audio_assets_track_sequence",
        ),
    )
    op.create_index(
        "ix_speech_audio_assets_recording_id", "speech_audio_assets", ["recording_id"]
    )

    op.create_table(
        "speech_transcripts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("recording_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("processing_ms", sa.Integer(), nullable=True),
        sa.Column("created_by_user_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["recording_id"], ["speech_recordings.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "recording_id", "version", name="uq_speech_transcripts_version"
        ),
    )
    op.create_index(
        "ix_speech_transcripts_recording_id", "speech_transcripts", ["recording_id"]
    )
    op.create_index(
        "ix_speech_transcripts_recording_kind",
        "speech_transcripts",
        ["recording_id", "kind"],
    )

    op.create_table(
        "speech_segments",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("transcript_id", sa.String(length=64), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("speaker_id", sa.String(length=64), nullable=True),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("words_json", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["transcript_id"], ["speech_transcripts.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "transcript_id", "sequence", name="uq_speech_segments_sequence"
        ),
    )
    op.create_index("ix_speech_segments_transcript_id", "speech_segments", ["transcript_id"])

    op.create_table(
        "speech_jobs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("recording_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["recording_id"], ["speech_recordings.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_speech_jobs_idempotency"),
    )
    op.create_index("ix_speech_jobs_recording_id", "speech_jobs", ["recording_id"])
    op.create_index("ix_speech_jobs_user_id", "speech_jobs", ["user_id"])


def downgrade():
    op.drop_index("ix_speech_jobs_user_id", table_name="speech_jobs")
    op.drop_index("ix_speech_jobs_recording_id", table_name="speech_jobs")
    op.drop_table("speech_jobs")
    op.drop_index("ix_speech_segments_transcript_id", table_name="speech_segments")
    op.drop_table("speech_segments")
    op.drop_index("ix_speech_transcripts_recording_kind", table_name="speech_transcripts")
    op.drop_index("ix_speech_transcripts_recording_id", table_name="speech_transcripts")
    op.drop_table("speech_transcripts")
    op.drop_index("ix_speech_audio_assets_recording_id", table_name="speech_audio_assets")
    op.drop_table("speech_audio_assets")
    op.drop_index("ix_speech_recordings_org_created", table_name="speech_recordings")
    op.drop_index("ix_speech_recordings_user_created", table_name="speech_recordings")
    op.drop_index("ix_speech_recordings_user_id", table_name="speech_recordings")
    op.drop_table("speech_recordings")
