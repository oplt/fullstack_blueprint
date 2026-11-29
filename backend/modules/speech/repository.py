"""Persistence for speech recordings, assets, transcripts and jobs."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.speech.models import (
    SpeechAudioAsset,
    SpeechJob,
    SpeechRecording,
    SpeechSegment,
    SpeechTranscript,
)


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
        self, recording_id: str, user_id: str, *, include_deleted: bool = False
    ) -> SpeechRecording | None:
        conditions = [
            SpeechRecording.id == recording_id,
            SpeechRecording.user_id == user_id,
        ]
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

    async def list_recordings(
        self,
        user_id: str,
        *,
        limit: int,
        offset: int,
        mode: str | None = None,
        conversation_id: str | None = None,
        project_id: str | None = None,
    ) -> tuple[list[SpeechRecording], int]:
        conditions = [
            SpeechRecording.user_id == user_id,
            SpeechRecording.deleted_at.is_(None),
        ]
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
        recording.status = "recording"
        recording.updated_at = datetime.now(UTC)
        await self.db.flush()
        return asset

    async def list_assets(self, recording_id: str) -> list[SpeechAudioAsset]:
        result = await self.db.execute(
            select(SpeechAudioAsset)
            .where(SpeechAudioAsset.recording_id == recording_id)
            .order_by(SpeechAudioAsset.track_id, SpeechAudioAsset.sequence)
        )
        return list(result.scalars().all())

    async def next_transcript_version(self, recording_id: str) -> int:
        value = await self.db.scalar(
            select(func.max(SpeechTranscript.version)).where(
                SpeechTranscript.recording_id == recording_id
            )
        )
        return int(value or 0) + 1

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
        self, transcript_id: str, user_id: str
    ) -> SpeechTranscript | None:
        result = await self.db.execute(
            select(SpeechTranscript)
            .join(SpeechRecording, SpeechRecording.id == SpeechTranscript.recording_id)
            .where(
                SpeechTranscript.id == transcript_id,
                SpeechRecording.user_id == user_id,
                SpeechRecording.deleted_at.is_(None),
            )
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

    async def get_job(self, idempotency_key: str) -> SpeechJob | None:
        result = await self.db.execute(
            select(SpeechJob).where(SpeechJob.idempotency_key == idempotency_key)
        )
        return result.scalar_one_or_none()

    async def get_or_create_job(
        self, recording: SpeechRecording, *, idempotency_key: str, job_type: str
    ) -> tuple[SpeechJob, bool]:
        existing = await self.get_job(idempotency_key)
        if existing is not None:
            return existing, False
        job = SpeechJob(
            recording_id=recording.id,
            user_id=recording.user_id,
            job_type=job_type,
            idempotency_key=idempotency_key,
        )
        self.db.add(job)
        await self.db.flush()
        return job, True

    async def delete_recording_assets(self, recording_id: str) -> list[str]:
        assets = await self.list_assets(recording_id)
        keys = [asset.object_key for asset in assets]
        await self.db.execute(
            delete(SpeechAudioAsset).where(SpeechAudioAsset.recording_id == recording_id)
        )
        return keys
