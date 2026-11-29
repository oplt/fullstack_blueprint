"""Persistence for speech recordings, assets, transcripts and jobs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.speech.models import (
    SpeechAudioAsset,
    SpeechJob,
    SpeechRecording,
    SpeechSegment,
    SpeechTranscript,
)

MAX_SPEECH_JOB_ATTEMPTS = 3
JOB_LEASE_SECONDS = 120


class SpeechRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create_recording(
        self,
        *,
        user_id: str,
        organization_id: str | None,
        project_id: str | None,
        conversation_id: str | None,
        mode: str,
        source: str,
        title: str | None,
        retention: str,
        metadata: dict[str, Any] | None = None,
    ) -> SpeechRecording:
        recording = SpeechRecording(
            user_id=user_id,
            organization_id=organization_id,
            project_id=project_id,
            conversation_id=conversation_id,
            mode=mode,
            source=source,
            title=title,
            retention=retention,
            metadata_json=metadata or {},
        )
        self.db.add(recording)
        await self.db.flush()
        return recording

    async def get_recording(
        self,
        recording_id: str,
        user_id: str,
        *,
        include_deleted: bool = False,
        organization_id: str | None = None,
    ) -> SpeechRecording | None:
        conditions = [
            SpeechRecording.id == recording_id,
            SpeechRecording.user_id == user_id,
        ]
        if organization_id is not None:
            conditions.append(SpeechRecording.organization_id == organization_id)
        if not include_deleted:
            conditions.append(SpeechRecording.deleted_at.is_(None))
        result = await self.db.execute(select(SpeechRecording).where(*conditions))
        return result.scalar_one_or_none()

    async def get_recording_unscoped(self, recording_id: str) -> SpeechRecording | None:
        result = await self.db.execute(
            select(SpeechRecording).where(
                SpeechRecording.id == recording_id,
                SpeechRecording.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def get_recording_for_update(
        self, recording_id: str, user_id: str
    ) -> SpeechRecording | None:
        result = await self.db.execute(
            select(SpeechRecording)
            .where(
                SpeechRecording.id == recording_id,
                SpeechRecording.user_id == user_id,
                SpeechRecording.deleted_at.is_(None),
            )
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def reserve_audio_bytes(self, recording_id: str, amount: int, limit: int) -> bool:
        result = await self.db.execute(
            update(SpeechRecording)
            .where(
                SpeechRecording.id == recording_id,
                SpeechRecording.deleted_at.is_(None),
                SpeechRecording.status.in_(("initialized", "recording")),
                SpeechRecording.total_audio_bytes + amount <= limit,
            )
            .values(total_audio_bytes=SpeechRecording.total_audio_bytes + amount)
            .returning(SpeechRecording.id)
        )
        return result.scalar_one_or_none() is not None

    async def release_audio_bytes(self, recording_id: str, amount: int) -> None:
        await self.db.execute(
            update(SpeechRecording)
            .where(SpeechRecording.id == recording_id)
            .values(total_audio_bytes=func.greatest(SpeechRecording.total_audio_bytes - amount, 0))
        )

    async def transition_recording(
        self,
        recording_id: str,
        *,
        from_statuses: tuple[str, ...],
        to_status: str,
        user_id: str | None = None,
    ) -> bool:
        conditions = [
            SpeechRecording.id == recording_id,
            SpeechRecording.deleted_at.is_(None),
            SpeechRecording.status.in_(from_statuses),
        ]
        if user_id is not None:
            conditions.append(SpeechRecording.user_id == user_id)
        result = await self.db.execute(
            update(SpeechRecording)
            .where(*conditions)
            .values(status=to_status, updated_at=datetime.now(UTC))
            .returning(SpeechRecording.id)
        )
        return result.scalar_one_or_none() is not None

    async def set_recording_status(
        self, recording_id: str, status: str, *, error_code: str | None = None
    ) -> None:
        values: dict[str, Any] = {"status": status, "updated_at": datetime.now(UTC)}
        if error_code is not None:
            values["error_code"] = error_code
        await self.db.execute(
            update(SpeechRecording).where(SpeechRecording.id == recording_id).values(**values)
        )

    async def list_recordings(
        self,
        user_id: str,
        *,
        limit: int,
        offset: int,
        mode: str | None = None,
        conversation_id: str | None = None,
        project_id: str | None = None,
        organization_id: str | None = None,
    ) -> tuple[list[SpeechRecording], int]:
        conditions = [
            SpeechRecording.user_id == user_id,
            SpeechRecording.deleted_at.is_(None),
        ]
        if organization_id is not None:
            conditions.append(SpeechRecording.organization_id == organization_id)
        if mode:
            conditions.append(SpeechRecording.mode == mode)
        if conversation_id:
            conditions.append(SpeechRecording.conversation_id == conversation_id)
        if project_id:
            conditions.append(SpeechRecording.project_id == project_id)
        total = await self.db.scalar(
            select(func.count()).select_from(SpeechRecording).where(*conditions)
        )
        result = await self.db.execute(
            select(SpeechRecording)
            .where(*conditions)
            .order_by(SpeechRecording.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all()), int(total or 0)

    async def get_asset(
        self, recording_id: str, track_id: str, sequence: int
    ) -> SpeechAudioAsset | None:
        result = await self.db.execute(
            select(SpeechAudioAsset).where(
                SpeechAudioAsset.recording_id == recording_id,
                SpeechAudioAsset.track_id == track_id,
                SpeechAudioAsset.sequence == sequence,
            )
        )
        return result.scalar_one_or_none()

    async def add_asset(
        self,
        recording: SpeechRecording,
        *,
        track_id: str,
        sequence: int,
        object_key: str,
        content_type: str,
        size_bytes: int,
        sha256: str,
        duration_ms: int | None = None,
        codec: str | None = None,
        channels: int | None = None,
        sample_rate: int | None = None,
        is_original: bool = True,
    ) -> SpeechAudioAsset:
        asset = SpeechAudioAsset(
            recording_id=recording.id,
            track_id=track_id,
            sequence=sequence,
            object_key=object_key,
            content_type=content_type,
            size_bytes=size_bytes,
            sha256=sha256,
            duration_ms=duration_ms,
            codec=codec,
            channels=channels,
            sample_rate=sample_rate,
            is_original=is_original,
        )
        self.db.add(asset)
        if is_original and recording.status in {"initialized", "recording"}:
            recording.status = "recording"
            recording.updated_at = datetime.now(UTC)
        await self.db.flush()
        return asset

    async def list_assets(
        self, recording_id: str, *, original_only: bool = False
    ) -> list[SpeechAudioAsset]:
        conditions = [SpeechAudioAsset.recording_id == recording_id]
        if original_only:
            conditions.append(SpeechAudioAsset.is_original.is_(True))
        result = await self.db.execute(
            select(SpeechAudioAsset)
            .where(*conditions)
            .order_by(SpeechAudioAsset.track_id, SpeechAudioAsset.sequence)
        )
        return list(result.scalars().all())

    async def next_transcript_version(self, recording_id: str) -> int:
        value = await self.db.execute(
            update(SpeechRecording)
            .where(SpeechRecording.id == recording_id)
            .values(transcript_version=SpeechRecording.transcript_version + 1)
            .returning(SpeechRecording.transcript_version)
        )
        return int(value.scalar_one())

    async def add_transcript(
        self,
        recording: SpeechRecording,
        *,
        text: str,
        kind: str,
        status: str,
        language: str | None,
        provider: str | None,
        model: str | None,
        revision: int,
        processing_ms: int | None,
        created_by_user_id: str | None,
        parent_transcript_id: str | None = None,
    ) -> SpeechTranscript:
        transcript = SpeechTranscript(
            recording_id=recording.id,
            version=await self.next_transcript_version(recording.id),
            kind=kind,
            status=status,
            text=text,
            language=language,
            provider=provider,
            model=model,
            revision=revision,
            processing_ms=processing_ms,
            parent_transcript_id=parent_transcript_id,
            created_by_user_id=created_by_user_id,
        )
        self.db.add(transcript)
        await self.db.flush()
        return transcript

    async def add_segments(
        self, transcript: SpeechTranscript, segments: list[dict[str, Any]]
    ) -> None:
        for index, segment in enumerate(segments):
            self.db.add(
                SpeechSegment(
                    transcript_id=transcript.id,
                    sequence=index,
                    start_ms=int(segment.get("start_ms") or 0),
                    end_ms=int(segment.get("end_ms") or 0),
                    text=str(segment.get("text") or ""),
                    speaker_id=segment.get("speaker_id"),
                    language=segment.get("language"),
                    confidence=segment.get("confidence"),
                    words_json=list(segment.get("words") or []),
                )
            )
        await self.db.flush()

    async def get_transcript(self, transcript_id: str) -> SpeechTranscript | None:
        result = await self.db.execute(
            select(SpeechTranscript).where(SpeechTranscript.id == transcript_id)
        )
        return result.scalar_one_or_none()

    async def get_transcript_for_user(
        self,
        transcript_id: str,
        user_id: str,
        *,
        organization_id: str | None = None,
    ) -> SpeechTranscript | None:
        conditions = [
            SpeechTranscript.id == transcript_id,
            SpeechRecording.user_id == user_id,
            SpeechRecording.deleted_at.is_(None),
        ]
        if organization_id is not None:
            conditions.append(SpeechRecording.organization_id == organization_id)
        result = await self.db.execute(
            select(SpeechTranscript)
            .join(SpeechRecording, SpeechRecording.id == SpeechTranscript.recording_id)
            .where(*conditions)
        )
        return result.scalar_one_or_none()

    async def list_transcripts(self, recording_id: str) -> list[SpeechTranscript]:
        result = await self.db.execute(
            select(SpeechTranscript)
            .where(SpeechTranscript.recording_id == recording_id)
            .order_by(SpeechTranscript.version)
        )
        return list(result.scalars().all())

    async def latest_transcript(
        self, recording_id: str, *, kind: str | None = None
    ) -> SpeechTranscript | None:
        conditions = [SpeechTranscript.recording_id == recording_id]
        if kind:
            conditions.append(SpeechTranscript.kind == kind)
        result = await self.db.execute(
            select(SpeechTranscript)
            .where(*conditions)
            .order_by(SpeechTranscript.version.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def list_segments(self, transcript_id: str) -> list[SpeechSegment]:
        result = await self.db.execute(
            select(SpeechSegment)
            .where(SpeechSegment.transcript_id == transcript_id)
            .order_by(SpeechSegment.sequence)
        )
        return list(result.scalars().all())

    async def get_job(
        self,
        recording_id: str,
        job_type: str,
        idempotency_key: str,
        *,
        user_id: str | None = None,
    ) -> SpeechJob | None:
        conditions = [
            SpeechJob.recording_id == recording_id,
            SpeechJob.job_type == job_type,
            SpeechJob.idempotency_key == idempotency_key,
        ]
        if user_id is not None:
            conditions.append(SpeechJob.user_id == user_id)
        result = await self.db.execute(select(SpeechJob).where(*conditions))
        return result.scalar_one_or_none()

    async def get_job_for_user(self, job_id: str, user_id: str) -> SpeechJob | None:
        result = await self.db.execute(
            select(SpeechJob).where(SpeechJob.id == job_id, SpeechJob.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def get_or_create_job(
        self, recording: SpeechRecording, *, idempotency_key: str, job_type: str
    ) -> tuple[SpeechJob, bool]:
        statement = (
            insert(SpeechJob)
            .values(
                recording_id=recording.id,
                user_id=recording.user_id,
                organization_id=recording.organization_id,
                job_type=job_type,
                idempotency_key=idempotency_key,
            )
            .on_conflict_do_nothing(constraint="uq_speech_jobs_recording_operation_key")
            .returning(SpeechJob.id)
        )
        created_id = (await self.db.execute(statement)).scalar_one_or_none()
        if created_id is not None:
            await self.db.flush()
            job = await self.db.get(SpeechJob, created_id)
            if job is None:
                raise RuntimeError("Created speech job could not be loaded")
            return job, True
        existing = await self.get_job(
            recording.id, job_type, idempotency_key, user_id=recording.user_id
        )
        if existing is None:
            raise RuntimeError("Speech job conflict could not be resolved")
        return existing, False

    async def claim_job(self, job_id: str) -> bool:
        now = datetime.now(UTC)
        result = await self.db.execute(
            update(SpeechJob)
            .where(
                SpeechJob.id == job_id,
                SpeechJob.attempts < MAX_SPEECH_JOB_ATTEMPTS,
                (
                    SpeechJob.status.in_(("pending", "failed"))
                    | ((SpeechJob.status == "running") & (SpeechJob.lease_expires_at < now))
                ),
            )
            .values(
                status="running",
                attempts=SpeechJob.attempts + 1,
                started_at=func.coalesce(SpeechJob.started_at, now),
                heartbeat_at=now,
                lease_expires_at=now + timedelta(seconds=JOB_LEASE_SECONDS),
                error_code=None,
            )
            .returning(SpeechJob.id)
        )
        return result.scalar_one_or_none() is not None

    async def renew_job_lease(self, job_id: str) -> bool:
        now = datetime.now(UTC)
        result = await self.db.execute(
            update(SpeechJob)
            .where(SpeechJob.id == job_id, SpeechJob.status == "running")
            .values(
                heartbeat_at=now,
                lease_expires_at=now + timedelta(seconds=JOB_LEASE_SECONDS),
            )
            .returning(SpeechJob.id)
        )
        return result.scalar_one_or_none() is not None

    async def finish_job(
        self,
        job_id: str,
        *,
        status: str,
        error_code: str | None = None,
        result: dict[str, Any] | None = None,
    ) -> None:
        values: dict[str, Any] = {
            "status": status,
            "error_code": error_code,
            "lease_expires_at": None,
            "heartbeat_at": datetime.now(UTC),
        }
        if result is not None:
            values["result_json"] = result
        if status in {"completed", "failed"}:
            values["finished_at"] = datetime.now(UTC)
        await self.db.execute(update(SpeechJob).where(SpeechJob.id == job_id).values(**values))

    async def list_expired_recordings(self, *, limit: int = 100) -> list[SpeechRecording]:
        temporary_cutoff = datetime.now(UTC) - timedelta(
            hours=settings.STT_TEMPORARY_RETENTION_HOURS
        )
        standard_cutoff = datetime.now(UTC) - timedelta(days=settings.STT_STANDARD_RETENTION_DAYS)
        result = await self.db.execute(
            select(SpeechRecording)
            .where(
                SpeechRecording.deleted_at.is_(None),
                (
                    (
                        SpeechRecording.retention.in_(("temporary", "private"))
                        & (SpeechRecording.created_at < temporary_cutoff)
                    )
                    | (
                        (SpeechRecording.retention == "standard")
                        & (SpeechRecording.created_at < standard_cutoff)
                    )
                ),
            )
            .order_by(SpeechRecording.created_at.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_recoverable_jobs(self, *, limit: int = 100) -> list[SpeechJob]:
        now = datetime.now(UTC)
        result = await self.db.execute(
            select(SpeechJob)
            .where(
                SpeechJob.attempts < MAX_SPEECH_JOB_ATTEMPTS,
                (
                    (SpeechJob.status == "pending")
                    | ((SpeechJob.status == "running") & (SpeechJob.lease_expires_at < now))
                ),
            )
            .order_by(SpeechJob.created_at.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def delete_recording_assets(self, recording_id: str) -> list[str]:
        assets = await self.list_assets(recording_id)
        keys = [asset.object_key for asset in assets]
        await self.db.execute(
            delete(SpeechAudioAsset).where(SpeechAudioAsset.recording_id == recording_id)
        )
        return keys
