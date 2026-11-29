"""Persistent speech recording, transcript and job orchestration."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.storage import (
    ObjectStorage,
    ObjectStorageError,
    StorageNotConfiguredError,
    object_storage,
)
from backend.modules.ai.speech.media import AudioInfo, inspect_audio
from backend.modules.ai.speech.provider import (
    ConfigurableSpeechProvider,
    SpeechError,
    SpeechErrorKind,
    SpeechProvider,
    local_worker_count,
)
from backend.modules.speech.admission import reserve_speech_quota, transcription_slot
from backend.modules.speech.config import (
    RETENTION_POLICIES,
    SUPPORTED_SOURCES,
    mode_limits,
    normalize_mode,
)
from backend.modules.speech.models import (
    SpeechRecording,
    SpeechSegment,
    SpeechTranscript,
)
from backend.modules.speech.repository import SpeechRepository
from backend.modules.speech.schemas import (
    AudioAssetResponse,
    FinalizeResponse,
    RecordingCreate,
    RecordingDetail,
    RecordingResponse,
    SegmentResponse,
    TranscriptResponse,
)

logger = logging.getLogger(__name__)
_PRIVATE_CACHE_CONTROL = "private, no-store"
_CONTENT_TYPE_SUFFIX = {
    "audio/webm": "webm",
    "video/webm": "webm",
    "audio/mp4": "m4a",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/flac": "flac",
    "audio/ogg": "ogg",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/aac": "aac",
}
_DURABLE_ADMISSION_KEY = "rate_limit:speech:durable:leases"


def _suffix_for(content_type: str) -> str:
    return _CONTENT_TYPE_SUFFIX.get(content_type.split(";", 1)[0].strip().lower(), "bin")


def _owner_scope(organization_id: str | None, user_id: str) -> str:
    return hashlib.sha256(
        json.dumps([organization_id, user_id], separators=(",", ":")).encode()
    ).hexdigest()


class SpeechService:
    def __init__(
        self,
        db: AsyncSession,
        provider: SpeechProvider | None = None,
        inspector: Any | None = None,
        *,
        storage: ObjectStorage | None = None,
    ) -> None:
        self.db = db
        self.repo = SpeechRepository(db)
        self.provider = provider if provider is not None else ConfigurableSpeechProvider()
        self.inspector = inspector if inspector is not None else inspect_audio
        self.storage = storage if storage is not None else object_storage

    # ---- recordings -------------------------------------------------
    async def create_recording(
        self,
        *,
        user_id: str,
        organization_id: str | None,
        payload: RecordingCreate,
    ) -> RecordingResponse:
        mode = normalize_mode(payload.mode)
        source = payload.source.strip().lower()
        if source not in SUPPORTED_SOURCES:
            raise SpeechError(422, "Unsupported recording source")
        if payload.retention not in RETENTION_POLICIES:
            raise SpeechError(422, "Unsupported retention policy")
        recording = await self.repo.create_recording(
            user_id=user_id,
            organization_id=organization_id,
            project_id=payload.project_id,
            conversation_id=payload.conversation_id,
            mode=mode,
            source=source,
            title=payload.title,
            retention=payload.retention,
            metadata=payload.metadata,
        )
        await self.db.commit()
        return RecordingResponse.model_validate(recording)

    async def get_recording(self, recording_id: str, user_id: str) -> RecordingDetail:
        recording = await self._owned(recording_id, user_id)
        assets = await self.repo.list_assets(recording.id)
        transcripts = await self.repo.list_transcripts(recording.id)
        transcript_models = []
        for transcript in transcripts:
            segments = await self.repo.list_segments(transcript.id)
            transcript_models.append(self._transcript(transcript, segments))
        return RecordingDetail(
            **RecordingResponse.model_validate(recording).model_dump(),
            assets=[AudioAssetResponse.model_validate(a) for a in assets],
            transcripts=transcript_models,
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
    ) -> tuple[list[RecordingResponse], int]:
        normalized = normalize_mode(mode) if mode else None
        recordings, total = await self.repo.list_recordings(
            user_id,
            limit=limit,
            offset=offset,
            mode=normalized,
            conversation_id=conversation_id,
            project_id=project_id,
        )
        return [RecordingResponse.model_validate(item) for item in recordings], total

    async def upload_segment(
        self,
        *,
        recording_id: str,
        user_id: str,
        data: bytes,
        content_type: str,
        sequence: int,
        track_id: str = "track-0",
    ) -> AudioAssetResponse:
        recording = await self._owned(recording_id, user_id)
        if recording.status in {"completed", "deleted"}:
            raise SpeechError(409, "Recording is no longer accepting audio")
        if not data:
            raise SpeechError(422, "Audio segment is empty")
        limits = mode_limits(recording.mode)
        existing = await self.repo.list_assets(recording.id)
        total = sum(asset.size_bytes for asset in existing) + len(data)
        if total > limits.max_audio_bytes:
            raise SpeechError(413, "Recording is too large")
        self._require_storage()
        suffix = _suffix_for(content_type)
        key = (
            f"speech/{_owner_scope(recording.organization_id, user_id)}/"
            f"{recording.id}/{track_id}/{sequence:06d}-{uuid4().hex}.{suffix}"
        )
        try:
            await self.storage.upload_bytes(
                object_key=key,
                body=data,
                content_type=content_type,
                cache_control=_PRIVATE_CACHE_CONTROL,
            )
        except (ObjectStorageError, StorageNotConfiguredError) as exc:
            raise SpeechError(
                503, "Recording could not be saved", kind=SpeechErrorKind.UNAVAILABLE
            ) from exc
        asset = await self.repo.add_asset(
            recording,
            track_id=track_id,
            sequence=sequence,
            object_key=key,
            content_type=content_type,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
        )
        await self.db.commit()
        return AudioAssetResponse.model_validate(asset)

    async def finalize(
        self,
        *,
        recording_id: str,
        user_id: str,
        idempotency_key: str | None = None,
        transcribe: bool = True,
    ) -> FinalizeResponse:
        recording = await self._owned(recording_id, user_id)
        assets = await self.repo.list_assets(recording.id)
        if not assets:
            raise SpeechError(422, "Recording has no audio")
        if recording.status not in {"completed", "transcribing"}:
            recording.status = "finalized"
            await self.db.commit()
        transcript = None
        if transcribe:
            transcript = await self.transcribe(
                recording_id=recording.id,
                user_id=user_id,
                idempotency_key=idempotency_key,
            )
        refreshed = await self._owned(recording.id, user_id)
        return FinalizeResponse(
            recording=RecordingResponse.model_validate(refreshed),
            transcript=transcript,
        )

    async def transcribe(
        self,
        *,
        recording_id: str,
        user_id: str,
        idempotency_key: str | None = None,
        reprocess: bool = False,
    ) -> TranscriptResponse:
        recording = await self._owned(recording_id, user_id)
        default_key = (
            f"reprocess:{recording.id}:{recording.mode}"
            if reprocess
            else f"transcribe:{recording.id}"
        )
        key = idempotency_key or default_key
        job, created = await self.repo.get_or_create_job(
            recording, idempotency_key=key, job_type="reprocess" if reprocess else "transcribe"
        )
        if not created:
            existing = await self._completed_job_result(job.result_json)
            if existing is not None:
                return existing
            if job.status == "running":
                raise SpeechError(409, "Transcription is already running")
        job.status = "running"
        job.attempts += 1
        job.started_at = datetime.now(UTC)
        recording.status = "transcribing"
        await self.db.commit()

        try:
            transcript = await self._run_transcription(recording, user_id, reprocess=reprocess)
        except SpeechError as exc:
            await self._fail(recording, job, str(exc.status_code))
            raise
        except Exception as exc:
            logger.error("Speech transcription failed: %s", type(exc).__name__)
            await self._fail(recording, job, "provider_failed")
            raise SpeechError(
                502, "Speech transcription failed", kind=SpeechErrorKind.PROVIDER
            ) from exc

        job.status = "completed"
        job.finished_at = datetime.now(UTC)
        job.result_json = {
            "transcript_id": transcript.id,
            "recording_id": recording.id,
        }
        recording.status = "completed"
        recording.language = transcript.language
        recording.error_code = None
        await self.db.commit()
        segments = await self.repo.list_segments(transcript.id)
        return self._transcript(transcript, segments)

    async def _run_transcription(
        self, recording: SpeechRecording, user_id: str, *, reprocess: bool
    ) -> SpeechTranscript:
        self._enforce_processing_mode(recording)
        audio, filename = await self._assemble_audio(recording)
        limits = mode_limits(recording.mode)
        info = await self._inspect(audio, filename, limits)
        limit = (
            local_worker_count()
            if settings.stt_engine == "faster_whisper"
            else settings.STT_MAX_CONCURRENT_REQUESTS
        )
        async with transcription_slot(
            key=_DURABLE_ADMISSION_KEY,
            limit=limit,
            queue_timeout=settings.STT_PROVIDER_QUEUE_TIMEOUT_SECONDS,
        ):
            await reserve_speech_quota(
                user_id=user_id,
                organization_id=recording.organization_id,
                duration_seconds=info.duration_seconds,
                mode=recording.mode,
            )
            started = time.perf_counter()
            result = await self.provider.transcribe(
                info.normalized_audio,
                "recording.wav",
                "audio/wav",
                pcm=info.normalized_pcm or None,
            )
            processing_ms = int((time.perf_counter() - started) * 1000)
        transcript = await self.repo.add_transcript(
            recording,
            text=result.text,
            kind="revised" if reprocess else "original",
            status=result.status,
            language=result.language,
            provider=result.provider,
            model=result.model,
            revision=result.revision or 1,
            processing_ms=processing_ms,
            created_by_user_id=None,
        )
        await self.repo.add_segments(
            transcript,
            [segment.model_dump(mode="json") for segment in result.segments],
        )
        recording.duration_ms = round(info.duration_seconds * 1000)
        return transcript

    async def _assemble_audio(self, recording: SpeechRecording) -> tuple[bytes, str]:
        assets = await self.repo.list_assets(recording.id)
        if not assets:
            raise SpeechError(422, "Recording has no audio")
        self._require_storage()
        chunks: list[bytes] = []
        content_type = assets[0].content_type
        for asset in assets:
            try:
                chunks.append(await self.storage.download_bytes(asset.object_key))
            except (ObjectStorageError, StorageNotConfiguredError) as exc:
                raise SpeechError(
                    503, "Recording audio is unavailable", kind=SpeechErrorKind.UNAVAILABLE
                ) from exc
        audio = b"".join(chunks)
        suffix = _suffix_for(content_type)
        return audio, f"recording.{suffix}"

    async def _inspect(self, audio: bytes, filename: str, limits: Any) -> AudioInfo:
        try:
            return await self.inspector(
                audio,
                filename,
                max_audio_bytes=limits.max_audio_bytes,
                max_duration_seconds=limits.max_duration_seconds,
                max_normalized_bytes=limits.max_normalized_bytes,
            )
        except TypeError as exc:
            # Test/alternate inspectors may not accept the keyword limits.
            if "unexpected keyword" not in str(exc):
                raise
            return await self.inspector(audio, filename)

    # ---- transcripts -------------------------------------------------
    async def get_transcript(self, transcript_id: str, user_id: str) -> TranscriptResponse:
        transcript = await self.repo.get_transcript_for_user(transcript_id, user_id)
        if transcript is None:
            raise SpeechError(404, "Transcript not found")
        segments = await self.repo.list_segments(transcript.id)
        return self._transcript(transcript, segments)

    async def update_transcript(
        self, transcript_id: str, user_id: str, *, text: str, language: str | None
    ) -> TranscriptResponse:
        current = await self.repo.get_transcript_for_user(transcript_id, user_id)
        if current is None:
            raise SpeechError(404, "Transcript not found")
        recording = await self.repo.get_recording_unscoped(current.recording_id)
        if recording is None:
            raise SpeechError(404, "Recording not found")
        if len(text) > settings.STT_MAX_NORMALIZED_BYTES * 16:
            raise SpeechError(413, "Transcript is too large")
        transcript = await self.repo.add_transcript(
            recording,
            text=text,
            kind="user_edit",
            status="final",
            language=language or current.language,
            provider=current.provider,
            model=current.model,
            revision=current.revision + 1,
            processing_ms=None,
            created_by_user_id=user_id,
        )
        await self.db.commit()
        return self._transcript(transcript, [])

    async def reprocess(self, transcript_id: str, user_id: str) -> TranscriptResponse:
        current = await self.repo.get_transcript_for_user(transcript_id, user_id)
        if current is None:
            raise SpeechError(404, "Transcript not found")
        return await self.transcribe(
            recording_id=current.recording_id, user_id=user_id, reprocess=True
        )

    async def audio_url(self, recording_id: str, user_id: str) -> tuple[str, int]:
        recording = await self._owned(recording_id, user_id)
        assets = await self.repo.list_assets(recording.id)
        if not assets:
            raise SpeechError(404, "Recording audio not found")
        self._require_storage()
        expires_in = settings.STORAGE_SIGNED_URL_TTL_SECONDS
        try:
            url = await self.storage.presigned_download_url(
                assets[0].object_key, expires_in=expires_in
            )
        except (ObjectStorageError, StorageNotConfiguredError) as exc:
            raise SpeechError(
                503, "Recording audio is unavailable", kind=SpeechErrorKind.UNAVAILABLE
            ) from exc
        return url, expires_in

    async def delete_recording(self, recording_id: str, user_id: str) -> None:
        recording = await self._owned(recording_id, user_id)
        keys = await self.repo.delete_recording_assets(recording.id)
        recording.status = "deleted"
        recording.deleted_at = datetime.now(UTC)
        await self.db.commit()
        if self.storage.is_configured:
            for key in keys:
                await self.storage.delete_object(key)

    async def transcribe_upload(
        self,
        file: UploadFile,
        *,
        user_id: str,
        organization_id: str | None,
        mode: str = "dictation",
    ) -> Any:
        """Compatibility path for one-shot `/speech/transcriptions` uploads."""
        from backend.modules.ai.speech.service import SpeechService as OneShotService  # noqa: PLC0415

        return await OneShotService().transcribe(
            file,
            user_id=user_id,
            organization_id=organization_id,
            mode=normalize_mode(mode),
        )

    # ---- helpers -----------------------------------------------------
    async def _owned(self, recording_id: str, user_id: str) -> SpeechRecording:
        recording = await self.repo.get_recording(recording_id, user_id)
        if recording is None:
            raise SpeechError(404, "Recording not found")
        return recording

    async def _completed_job_result(self, result: dict[str, Any]) -> TranscriptResponse | None:
        transcript_id = result.get("transcript_id") if result else None
        if not transcript_id:
            return None
        transcript = await self.repo.get_transcript(str(transcript_id))
        if transcript is None:
            return None
        segments = await self.repo.list_segments(transcript.id)
        return self._transcript(transcript, segments)

    async def _fail(self, recording: SpeechRecording, job: Any, error_code: str) -> None:
        recording.status = "failed"
        recording.error_code = error_code
        job.status = "failed"
        job.error_code = error_code
        job.finished_at = datetime.now(UTC)
        await self.db.commit()

    @staticmethod
    def _enforce_processing_mode(recording: SpeechRecording) -> None:
        """Confidential recordings must never silently fall back to the cloud."""
        mode = str(recording.metadata_json.get("processing_mode", "")).lower()
        if mode in {"confidential", "local"} and settings.stt_engine != "faster_whisper":
            raise SpeechError(
                409,
                "Confidential recordings require local speech processing",
                kind=SpeechErrorKind.CONFIGURATION,
            )

    def _require_storage(self) -> None:
        if not self.storage.is_configured or settings.STORAGE_PUBLIC_READ:
            raise SpeechError(
                503, "Private speech storage is unavailable", kind=SpeechErrorKind.UNAVAILABLE
            )

    @staticmethod
    def _transcript(
        transcript: SpeechTranscript, segments: list[SpeechSegment]
    ) -> TranscriptResponse:
        return TranscriptResponse.model_validate(transcript).model_copy(
            update={"segments": [SegmentResponse.model_validate(segment) for segment in segments]}
        )
