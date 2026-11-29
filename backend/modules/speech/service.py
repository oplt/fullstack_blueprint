"""Persistent speech recording, transcript and job orchestration."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.storage import (
    ObjectStorage,
    ObjectStorageError,
    StorageNotConfiguredError,
    object_storage,
)
from backend.modules.speech.config import (
    RETENTION_POLICIES,
    SUPPORTED_SOURCES,
    mode_limits,
    normalize_mode,
)
from backend.modules.speech.engine import EngineResult, TranscriptionEngine
from backend.modules.speech.media import inspect_audio
from backend.modules.speech.models import (
    SpeechRecording,
    SpeechSegment,
    SpeechTranscript,
)
from backend.modules.speech.provider import (
    ConfigurableSpeechProvider,
    SpeechError,
    SpeechErrorKind,
    SpeechProvider,
)
from backend.modules.speech.repository import (
    JOB_LEASE_SECONDS,
    MAX_SPEECH_JOB_ATTEMPTS,
    SpeechRepository,
)
from backend.modules.speech.schemas import (
    AudioAssetResponse,
    FinalizeResponse,
    JobResponse,
    RecordingCreate,
    RecordingDetail,
    RecordingResponse,
    SegmentResponse,
    TranscriptResponse,
)

logger = logging.getLogger(__name__)
_PRIVATE_CACHE_CONTROL = "private, no-store"
_MAX_IDEMPOTENCY_KEY_LENGTH = 128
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


def _suffix_for(content_type: str) -> str:
    return _CONTENT_TYPE_SUFFIX.get(content_type.split(";", 1)[0].strip().lower(), "bin")


def _content_suffix(content_type: str) -> str:
    mime = content_type.split(";", 1)[0].strip().lower()
    suffix = _CONTENT_TYPE_SUFFIX.get(mime)
    if suffix is None:
        raise SpeechError(415, "Unsupported audio media type")
    return suffix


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
        self.engine = TranscriptionEngine(self.provider, self.inspector)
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

    async def get_recording(
        self, recording_id: str, user_id: str, organization_id: str | None = None
    ) -> RecordingDetail:
        recording = await self._owned(recording_id, user_id, organization_id)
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
        organization_id: str | None = None,
    ) -> tuple[list[RecordingResponse], int]:
        normalized = normalize_mode(mode) if mode else None
        recordings, total = await self.repo.list_recordings(
            user_id,
            limit=limit,
            offset=offset,
            mode=normalized,
            conversation_id=conversation_id,
            project_id=project_id,
            organization_id=organization_id,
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
        organization_id: str | None = None,
    ) -> AudioAssetResponse:
        recording = await self._owned(recording_id, user_id, organization_id)
        if recording.status not in {"initialized", "recording"}:
            raise SpeechError(409, "Recording is no longer accepting audio")
        if track_id != "track-0":
            raise SpeechError(422, "Multitrack uploads are not enabled yet")
        if not data:
            raise SpeechError(422, "Audio segment is empty")
        if len(data) > settings.STT_MAX_SEGMENT_BYTES:
            raise SpeechError(413, "Audio segment is too large")
        suffix = _content_suffix(content_type)
        limits = mode_limits(recording.mode)
        digest = hashlib.sha256(data).hexdigest()
        existing = await self.repo.get_asset(recording.id, track_id, sequence)
        if existing is not None:
            if existing.sha256 == digest:
                return AudioAssetResponse.model_validate(existing)
            raise SpeechError(409, "A different audio segment already uses this sequence")
        self._require_storage()
        reserved = await self.repo.reserve_audio_bytes(
            recording.id, len(data), limits.max_audio_bytes
        )
        if not reserved:
            await self.db.rollback()
            raise SpeechError(413, "Recording is too large or no longer accepts audio")
        key = (
            f"speech/{_owner_scope(recording.organization_id, user_id)}/"
            f"{recording.id}/{track_id}/{sequence:06d}.{suffix}"
        )
        try:
            await self.storage.upload_bytes(
                object_key=key,
                body=data,
                content_type=content_type,
                cache_control=_PRIVATE_CACHE_CONTROL,
            )
        except (ObjectStorageError, StorageNotConfiguredError) as exc:
            await self.repo.release_audio_bytes(recording.id, len(data))
            await self.db.rollback()
            raise SpeechError(
                503, "Recording could not be saved", kind=SpeechErrorKind.UNAVAILABLE
            ) from exc
        try:
            asset = await self.repo.add_asset(
                recording,
                track_id=track_id,
                sequence=sequence,
                object_key=key,
                content_type=content_type,
                size_bytes=len(data),
                sha256=digest,
            )
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            await self.repo.release_audio_bytes(recording.id, len(data))
            existing = await self.repo.get_asset(recording.id, track_id, sequence)
            if existing is not None and existing.sha256 == digest:
                return AudioAssetResponse.model_validate(existing)
            raise SpeechError(409, "Concurrent segment upload conflicted") from exc
        return AudioAssetResponse.model_validate(asset)

    async def finalize(
        self,
        *,
        recording_id: str,
        user_id: str,
        idempotency_key: str | None = None,
        transcribe: bool = True,
        organization_id: str | None = None,
    ) -> FinalizeResponse:
        del idempotency_key  # finalization uses one deterministic operation per recording
        recording = await self.repo.get_recording_for_update(recording_id, user_id)
        if (
            recording is not None
            and organization_id
            and recording.organization_id != organization_id
        ):
            recording = None
        if recording is None:
            raise SpeechError(404, "Recording not found")
        if recording.status == "deleted":
            raise SpeechError(409, "Recording was deleted")
        assets = await self.repo.list_assets(recording.id, original_only=True)
        if not assets:
            raise SpeechError(422, "Recording has no audio")
        self._validate_assets(assets)
        key = f"finalize:{recording.id}"
        job, created = await self.repo.get_or_create_job(
            recording, idempotency_key=key, job_type="transcribe"
        )
        if created:
            moved = await self.repo.transition_recording(
                recording.id,
                from_statuses=("initialized", "recording", "failed", "cancelled"),
                to_status="queued",
            )
            if not moved and recording.status not in {
                "finalized",
                "queued",
                "transcribing",
                "completed",
            }:
                await self.db.rollback()
                raise SpeechError(409, "Recording cannot be finalized in its current state")
            await self.db.commit()
            try:
                await self._build_final_audio(recording, assets)
            except Exception:
                logger.exception("Final audio assembly failed; recording=%s", recording.id)
            if transcribe:
                from backend.modules.speech.jobs import queue_recording_transcription  # noqa: PLC0415

                try:
                    await queue_recording_transcription(
                        recording_id=recording.id,
                        user_id=user_id,
                        job_id=job.id,
                    )
                except Exception:
                    # The job is already durable and stays pending for recovery.
                    logger.exception("Speech dispatch failed; job=%s", job.id)
        else:
            await self.db.commit()
        refreshed = await self._owned(recording.id, user_id)
        job = await self.repo.get_job_for_user(job.id, user_id)
        transcript = None
        if job is not None and job.status == "completed":
            transcript = await self._completed_job_result(job.result_json, refreshed, user_id)
        return FinalizeResponse(
            recording=RecordingResponse.model_validate(refreshed),
            transcript=transcript,
            job_id=job.id if job else None,
            job_status=job.status if job else None,
        )

    async def transcribe(
        self,
        *,
        recording_id: str,
        user_id: str,
        idempotency_key: str | None = None,
        reprocess: bool = False,
        organization_id: str | None = None,
    ) -> TranscriptResponse:
        recording = await self._owned(recording_id, user_id, organization_id)
        if reprocess:
            key = idempotency_key or f"reprocess:{recording.id}:{uuid4().hex}"
        else:
            key = idempotency_key or f"transcribe:{recording.id}"
        self._validate_key(key)
        job, _created = await self.repo.get_or_create_job(
            recording,
            idempotency_key=key,
            job_type="reprocess" if reprocess else "transcribe",
        )
        await self.db.commit()
        return await self.execute_job(job.id, user_id, reprocess=reprocess)

    async def execute_job(
        self, job_id: str, user_id: str, *, reprocess: bool = False
    ) -> TranscriptResponse:
        job = await self.repo.get_job_for_user(job_id, user_id)
        if job is None:
            raise SpeechError(404, "Speech job not found")
        if job.status == "completed":
            recording = await self._owned(job.recording_id, user_id)
            existing = await self._completed_job_result(job.result_json, recording, user_id)
            if existing is not None:
                return existing
            raise SpeechError(409, "Completed job has no valid transcript")
        if not await self.repo.claim_job(job_id):
            await self.db.rollback()
            job = await self.repo.get_job_for_user(job_id, user_id)
            if job is not None and job.status == "completed":
                recording = await self._owned(job.recording_id, user_id)
                existing = await self._completed_job_result(job.result_json, recording, user_id)
                if existing is not None:
                    return existing
            raise SpeechError(409, "Transcription job is already running or exhausted")
        await self.repo.set_recording_status(job.recording_id, "transcribing")
        await self.db.commit()

        heartbeat = asyncio.create_task(self._heartbeat_job(job_id))
        parent_id = None
        if reprocess:
            latest = await self.repo.latest_transcript(job.recording_id)
            parent_id = latest.id if latest else None
        try:
            recording = await self.repo.get_recording_unscoped(job.recording_id)
            if recording is None or recording.user_id != user_id:
                raise SpeechError(404, "Recording not found")
            transcript = await self._run_transcription(
                recording,
                user_id,
                reprocess=reprocess,
                parent_transcript_id=parent_id,
            )
            await self.repo.finish_job(
                job_id,
                status="completed",
                result={"transcript_id": transcript.id, "recording_id": recording.id},
            )
            recording.status = "completed"
            recording.language = transcript.language
            recording.error_code = None
            await self.db.commit()
        except SpeechError as exc:
            await self.db.rollback()
            current = await self.repo.get_job_for_user(job_id, user_id)
            retryable = exc.kind in {
                SpeechErrorKind.TIMEOUT,
                SpeechErrorKind.UNAVAILABLE,
                SpeechErrorKind.RATE_LIMIT,
            }
            attempts = current.attempts if current else MAX_SPEECH_JOB_ATTEMPTS
            status = "pending" if retryable and attempts < MAX_SPEECH_JOB_ATTEMPTS else "failed"
            await self.repo.finish_job(job_id, status=status, error_code=exc.kind.value)
            await self.repo.set_recording_status(
                job.recording_id,
                "queued" if status == "pending" else "failed",
                error_code=exc.kind.value,
            )
            await self.db.commit()
            raise
        except Exception as exc:
            await self.db.rollback()
            await self.repo.finish_job(job_id, status="failed", error_code="provider_failed")
            await self.repo.set_recording_status(
                job.recording_id, "failed", error_code="provider_failed"
            )
            await self.db.commit()
            logger.error("Speech transcription failed: %s", type(exc).__name__)
            raise SpeechError(
                502, "Speech transcription failed", kind=SpeechErrorKind.PROVIDER
            ) from exc
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        segments = await self.repo.list_segments(transcript.id)
        return self._transcript(transcript, segments)

    async def get_job_status(
        self, job_id: str, user_id: str, organization_id: str | None = None
    ) -> JobResponse:
        job = await self.repo.get_job_for_user(job_id, user_id)
        if job is not None and organization_id and job.organization_id != organization_id:
            job = None
        if job is None:
            raise SpeechError(404, "Speech job not found")
        return JobResponse.model_validate(job)

    async def _heartbeat_job(self, job_id: str) -> None:
        from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker session factory

        while True:
            await asyncio.sleep(max(5, JOB_LEASE_SECONDS / 2))
            try:
                async with SessionLocal() as heartbeat_db:
                    renewed = await SpeechRepository(heartbeat_db).renew_job_lease(job_id)
                    await heartbeat_db.commit()
                if not renewed:
                    return
            except Exception:
                logger.warning("Speech job heartbeat failed job=%s", job_id)

    def _validate_assets(self, assets: list[Any]) -> None:
        tracks = {asset.track_id for asset in assets}
        if tracks != {"track-0"}:
            raise SpeechError(422, "Only one audio track is supported")
        sequences = [asset.sequence for asset in assets]
        if sequences != list(range(len(assets))):
            raise SpeechError(422, "Audio segments are missing or out of order")

    @staticmethod
    def _validate_key(key: str) -> None:
        if not key or len(key) > _MAX_IDEMPOTENCY_KEY_LENGTH:
            raise SpeechError(422, "Invalid idempotency key")

    async def _run_transcription(
        self,
        recording: SpeechRecording,
        user_id: str,
        *,
        reprocess: bool,
        parent_transcript_id: str | None = None,
    ) -> SpeechTranscript:
        self._enforce_processing_mode(recording)
        audio, filename = await self._assemble_audio(recording)
        result = await self.engine.transcribe_bytes(
            audio,
            filename,
            "audio/wav",
            user_id=user_id,
            organization_id=recording.organization_id,
            mode=recording.mode,
        )
        response = result.response
        processing_ms = response.processing_ms or 0
        transcript = await self.repo.add_transcript(
            recording,
            text=response.text,
            kind="revised" if reprocess else "original",
            status=response.status,
            language=response.language,
            provider=response.provider,
            model=response.model,
            revision=response.revision or 1,
            processing_ms=processing_ms,
            created_by_user_id=None,
            parent_transcript_id=parent_transcript_id,
        )
        await self.repo.add_segments(
            transcript,
            [segment.model_dump(mode="json") for segment in response.segments],
        )
        recording.duration_ms = round(result.info.duration_seconds * 1000)
        return transcript

    async def _build_final_audio(self, recording: SpeechRecording, assets: list[Any]) -> Any:
        current = await self.repo.list_assets(recording.id)
        existing = next((asset for asset in current if not asset.is_original), None)
        if existing is not None:
            return existing
        if not assets:
            return None
        self._require_storage()
        first = assets[0]
        suffix = _suffix_for(first.content_type)
        if len(assets) == 1:
            final = await self.repo.add_asset(
                recording,
                track_id="final",
                sequence=0,
                object_key=first.object_key,
                content_type=first.content_type,
                size_bytes=first.size_bytes,
                sha256=first.sha256,
                duration_ms=first.duration_ms,
                codec=first.codec,
                channels=first.channels,
                sample_rate=first.sample_rate,
                is_original=False,
            )
            await self.db.commit()
            return final
        try:
            chunks = [await self.storage.download_bytes(asset.object_key) for asset in assets]
        except (ObjectStorageError, StorageNotConfiguredError) as exc:
            raise SpeechError(
                503, "Recording audio is unavailable", kind=SpeechErrorKind.UNAVAILABLE
            ) from exc
        body = b"".join(chunks)
        key = (
            f"speech/{_owner_scope(recording.organization_id, recording.user_id)}/"
            f"{recording.id}/final.{suffix}"
        )
        try:
            await self.storage.upload_bytes(
                object_key=key,
                body=body,
                content_type=first.content_type,
                cache_control=_PRIVATE_CACHE_CONTROL,
            )
        except (ObjectStorageError, StorageNotConfiguredError) as exc:
            raise SpeechError(
                503, "Final recording could not be saved", kind=SpeechErrorKind.UNAVAILABLE
            ) from exc
        final = await self.repo.add_asset(
            recording,
            track_id="final",
            sequence=0,
            object_key=key,
            content_type=first.content_type,
            size_bytes=len(body),
            sha256=hashlib.sha256(body).hexdigest(),
            duration_ms=recording.duration_ms,
            codec=first.codec,
            channels=first.channels,
            sample_rate=first.sample_rate,
            is_original=False,
        )
        await self.db.commit()
        return final

    async def _assemble_audio(self, recording: SpeechRecording) -> tuple[bytes, str]:
        assets = await self.repo.list_assets(recording.id, original_only=True)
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

    # ---- transcripts -------------------------------------------------
    async def get_transcript(
        self, transcript_id: str, user_id: str, organization_id: str | None = None
    ) -> TranscriptResponse:
        transcript = await self.repo.get_transcript_for_user(
            transcript_id, user_id, organization_id=organization_id
        )
        if transcript is None:
            raise SpeechError(404, "Transcript not found")
        segments = await self.repo.list_segments(transcript.id)
        return self._transcript(transcript, segments)

    async def update_transcript(
        self,
        transcript_id: str,
        user_id: str,
        *,
        text: str,
        language: str | None,
        organization_id: str | None = None,
    ) -> TranscriptResponse:
        current = await self.repo.get_transcript_for_user(
            transcript_id, user_id, organization_id=organization_id
        )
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
            parent_transcript_id=current.id,
        )
        await self.db.commit()
        return self._transcript(transcript, [])

    async def reprocess(
        self, transcript_id: str, user_id: str, organization_id: str | None = None
    ) -> TranscriptResponse:
        current = await self.repo.get_transcript_for_user(
            transcript_id, user_id, organization_id=organization_id
        )
        if current is None:
            raise SpeechError(404, "Transcript not found")
        return await self.transcribe(
            recording_id=current.recording_id,
            user_id=user_id,
            reprocess=True,
            organization_id=organization_id,
        )

    async def audio_url(
        self, recording_id: str, user_id: str, organization_id: str | None = None
    ) -> tuple[str, int]:
        recording = await self._owned(recording_id, user_id, organization_id)
        assets = await self.repo.list_assets(recording.id)
        if not assets:
            raise SpeechError(404, "Recording audio not found")
        original = [asset for asset in assets if asset.is_original]
        final = next((asset for asset in assets if not asset.is_original), None)
        if final is None and len(original) > 1:
            final = await self._build_final_audio(recording, original)
        target = final or (original[0] if original else assets[0])
        self._require_storage()
        expires_in = settings.STORAGE_SIGNED_URL_TTL_SECONDS
        try:
            url = await self.storage.presigned_download_url(
                target.object_key, expires_in=expires_in
            )
        except (ObjectStorageError, StorageNotConfiguredError) as exc:
            raise SpeechError(
                503, "Recording audio is unavailable", kind=SpeechErrorKind.UNAVAILABLE
            ) from exc
        return url, expires_in

    async def delete_recording(
        self, recording_id: str, user_id: str, organization_id: str | None = None
    ) -> None:
        recording = await self.repo.get_recording_for_update(recording_id, user_id)
        if (
            recording is not None
            and organization_id
            and recording.organization_id != organization_id
        ):
            recording = None
        if recording is None:
            raise SpeechError(404, "Recording not found")
        if recording.status in {"queued", "transcribing"}:
            raise SpeechError(409, "Cancel processing before deleting the recording")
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
        user_id: str | None,
        organization_id: str | None,
        mode: str = "dictation",
        persist_audio: bool | None = None,
        persist_transcript: bool | None = None,
    ) -> Any:
        """Transient or persistent one-shot transcription through one pipeline."""
        normalized = normalize_mode(mode)
        result = await self.engine.transcribe_upload(
            file,
            user_id=user_id,
            organization_id=organization_id,
            mode=normalized,
        )
        persist = settings.STT_PERSIST_RECORDINGS if persist_audio is None else persist_audio
        if persist and user_id:
            return await self._persist_engine_result(
                result,
                user_id=user_id,
                organization_id=organization_id,
                mode=normalized,
                persist_audio=True,
                persist_transcript=True,
            )
        if persist_transcript and user_id:
            return await self._persist_engine_result(
                result,
                user_id=user_id,
                organization_id=organization_id,
                mode=normalized,
                persist_audio=False,
                persist_transcript=True,
            )
        return result.response

    async def _persist_engine_result(
        self,
        result: EngineResult,
        *,
        user_id: str,
        organization_id: str | None,
        mode: str,
        persist_audio: bool,
        persist_transcript: bool,
    ) -> Any:
        response = result.response
        transcript: SpeechTranscript | None = None
        recording = await self.repo.create_recording(
            user_id=user_id,
            organization_id=organization_id,
            project_id=None,
            conversation_id=None,
            mode=mode,
            source="upload",
            title=None,
            retention="temporary" if not persist_audio else "standard",
            metadata={"processing_mode": "standard"},
        )
        if persist_audio:
            self._require_storage()
            suffix = _suffix_for(result.content_type)
            key = (
                f"speech/{_owner_scope(organization_id, user_id)}/{recording.id}/original.{suffix}"
            )
            try:
                await self.storage.upload_bytes(
                    object_key=key,
                    body=result.audio,
                    content_type=result.content_type,
                    cache_control=_PRIVATE_CACHE_CONTROL,
                )
            except (ObjectStorageError, StorageNotConfiguredError) as exc:
                await self.db.rollback()
                raise SpeechError(
                    503, "Recording could not be saved", kind=SpeechErrorKind.UNAVAILABLE
                ) from exc
            await self.repo.add_asset(
                recording,
                track_id="track-0",
                sequence=0,
                object_key=key,
                content_type=result.content_type,
                size_bytes=len(result.audio),
                sha256=hashlib.sha256(result.audio).hexdigest(),
                duration_ms=round(result.info.duration_seconds * 1000),
                codec=result.info.codec,
                channels=result.info.channels,
                sample_rate=result.info.sample_rate,
            )
        if persist_transcript:
            transcript = await self.repo.add_transcript(
                recording,
                text=response.text,
                kind="original",
                status=response.status,
                language=response.language,
                provider=response.provider,
                model=response.model,
                revision=response.revision or 1,
                processing_ms=response.processing_ms,
                created_by_user_id=None,
            )
            await self.repo.add_segments(
                transcript,
                [segment.model_dump(mode="json") for segment in response.segments],
            )
        recording.status = "completed"
        recording.language = response.language
        recording.duration_ms = round(result.info.duration_seconds * 1000)
        await self.db.commit()
        if persist_transcript:
            if transcript is None:
                raise SpeechError(500, "Transcript persistence failed")
            response = response.model_copy(
                update={
                    "recording_id": recording.id,
                    "transcript_id": transcript.id,
                }
            )
        return response

    # ---- helpers -----------------------------------------------------
    async def _owned(
        self, recording_id: str, user_id: str, organization_id: str | None = None
    ) -> SpeechRecording:
        recording = await self.repo.get_recording(
            recording_id, user_id, organization_id=organization_id
        )
        if recording is None:
            raise SpeechError(404, "Recording not found")
        return recording

    async def _completed_job_result(
        self, result: dict[str, Any], recording: SpeechRecording, user_id: str
    ) -> TranscriptResponse | None:
        transcript_id = result.get("transcript_id") if result else None
        if not transcript_id:
            return None
        transcript = await self.repo.get_transcript_for_user(str(transcript_id), user_id)
        if transcript is None or transcript.recording_id != recording.id:
            logger.warning(
                "Rejected speech job transcript outside recording/user scope recording=%s",
                recording.id,
            )
            return None
        segments = await self.repo.list_segments(transcript.id)
        return self._transcript(transcript, segments)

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
