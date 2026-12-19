"""Persistent speech recording, transcript and job orchestration."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any, Literal, cast
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.observability import prometheus_metrics
from backend.core.processing_policy import (
    PolicyViolation,
    ProcessingPolicy,
    ensure_audio_allowed,
    parse_policy,
    recording_policy,
    resolve_policy,
    strictest,
    stt_engine_is_remote,
    use_policy,
)
from backend.core.storage import (
    ObjectStorage,
    ObjectStorageError,
    StorageNotConfiguredError,
    object_storage,
)
from backend.modules.ai.public import owns_conversation
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.identity.public import organization_role
from backend.modules.projects.public import has_project_membership
from backend.modules.rag.retrieval_cache import invalidate_retrieval_cache_for_document
from backend.modules.speech import admission
from backend.modules.speech.config import (
    RETENTION_POLICIES,
    SUPPORTED_SOURCES,
    mode_limits,
    normalize_mode,
)
from backend.modules.speech.deletion import purge_derived_content
from backend.modules.speech.diarization import assign_speakers, get_diarization_provider
from backend.modules.speech.engine import EngineResult, TranscriptionEngine
from backend.modules.speech.media import (
    inspect_audio,
    iter_pcm_windows,
    prepare_pcm_file,
    remux_to_file,
)
from backend.modules.speech.models import (
    SpeechJob,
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
    TranscriptionResponse,
    TranscriptionSegment,
    TranscriptResponse,
)

logger = logging.getLogger(__name__)
_PRIVATE_CACHE_CONTROL = "private, no-store"
_MAX_IDEMPOTENCY_KEY_LENGTH = 128


@dataclass(frozen=True, slots=True)
class FinalizationPreparation:
    recording_id: str
    mode: str
    job_id: str | None
    dispatch_due: bool
    newly_finalized: bool = False
    job_created: bool = False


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


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _asset_file_matches(path: str, size_bytes: int, sha256: str) -> bool:
    try:
        return os.path.getsize(path) == size_bytes and _sha256_file(path) == sha256
    except OSError:
        return False


def _append_and_remove(part: str, target: str) -> None:
    with open(part, "rb") as source, open(target, "ab") as destination:
        shutil.copyfileobj(source, destination, length=1024 * 1024)
    os.remove(part)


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
        if payload.project_id and not await has_project_membership(
            self.db, payload.project_id, user_id
        ):
            raise SpeechError(403, "Project access denied")
        if payload.conversation_id and not await owns_conversation(
            self.db, user_id, payload.conversation_id
        ):
            raise SpeechError(403, "Conversation access denied")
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
        self,
        recording_id: str,
        user_id: str,
        organization_id: str | None = None,
        *,
        transcript_limit: int | None = 20,
    ) -> RecordingDetail:
        recording = await self._owned(recording_id, user_id, organization_id)
        assets = await self.repo.list_assets(recording.id)
        transcripts = await self.repo.list_transcripts(recording.id, limit=transcript_limit)
        segment_map = await self.repo.segments_for_transcripts(
            [transcript.id for transcript in transcripts]
        )
        transcript_models = [
            self._transcript(transcript, segment_map.get(transcript.id, []))
            for transcript in transcripts
        ]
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
        try:
            normalized = normalize_mode(mode) if mode else None
        except ValueError as exc:
            raise SpeechError(422, str(exc), kind=SpeechErrorKind.INVALID_REQUEST) from exc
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

    async def segment_manifest(
        self,
        *,
        recording_id: str,
        user_id: str,
        organization_id: str | None = None,
    ) -> list[AudioAssetResponse]:
        recording = await self._owned(recording_id, user_id, organization_id)
        assets = await self.repo.list_assets(recording.id, original_only=True)
        return [AudioAssetResponse.model_validate(asset) for asset in assets]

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
        if track_id != "track-0":
            raise SpeechError(422, "Multitrack uploads are not enabled yet")
        if not data:
            raise SpeechError(422, "Audio segment is empty")
        if len(data) > settings.STT_MAX_SEGMENT_BYTES:
            raise SpeechError(413, "Audio segment is too large")
        suffix = _content_suffix(content_type)
        limits = mode_limits(recording.mode)
        digest = hashlib.sha256(data).hexdigest()
        owned_recording_id = recording.id
        existing = await self.repo.get_asset(recording.id, track_id, sequence)
        if existing is not None:
            if existing.sha256 == digest:
                await self._verify_audio_checksum(existing.object_key, digest)
                return AudioAssetResponse.model_validate(existing)
            raise SpeechError(409, "A different audio segment already uses this sequence")
        if recording.status not in {"initialized", "recording"}:
            raise SpeechError(409, "Recording is no longer accepting audio")
        self._require_storage()
        key = (
            f"speech/{_owner_scope(recording.organization_id, user_id)}/"
            f"{recording.id}/{track_id}/{sequence:06d}-{digest}.{suffix}"
        )
        cleanup_target_id = await self.repo.create_upload_cleanup_target(recording.id, key)
        await self.db.commit()
        try:
            await self.storage.upload_bytes(
                object_key=key,
                body=data,
                content_type=content_type,
                cache_control=_PRIVATE_CACHE_CONTROL,
            )
            await self._verify_audio_checksum(key, digest)
        except (ObjectStorageError, StorageNotConfiguredError) as exc:
            raise SpeechError(
                503, "Recording could not be saved", kind=SpeechErrorKind.UNAVAILABLE
            ) from exc
        try:
            reserved = await self.repo.reserve_audio_bytes(
                recording.id, len(data), limits.max_audio_bytes
            )
            if not reserved:
                await self.db.rollback()
                current = await self.repo.get_recording(
                    recording_id,
                    user_id,
                    include_deleted=True,
                    organization_id=organization_id,
                )
                if (
                    current is None
                    or current.deleted_at is not None
                    or current.status
                    not in {
                        "initialized",
                        "recording",
                    }
                ):
                    raise SpeechError(409, "Recording is no longer accepting audio")
                raise SpeechError(413, "Recording is too large")
            asset = await self.repo.add_asset(
                recording,
                track_id=track_id,
                sequence=sequence,
                object_key=key,
                content_type=content_type,
                size_bytes=len(data),
                sha256=digest,
            )
            await self.repo.cancel_upload_cleanup_target(cleanup_target_id)
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            existing = await self.repo.get_asset(owned_recording_id, track_id, sequence)
            if existing is not None and existing.sha256 == digest:
                await self._verify_audio_checksum(existing.object_key, digest)
                return AudioAssetResponse.model_validate(existing)
            raise SpeechError(409, "Concurrent segment upload conflicted") from exc
        return AudioAssetResponse.model_validate(asset)

    async def _verify_audio_checksum(self, object_key: str, digest: str) -> None:
        try:
            stored = await self.storage.download_bytes(object_key)
        except (ObjectStorageError, StorageNotConfiguredError) as exc:
            raise SpeechError(
                503, "Stored audio could not be verified", kind=SpeechErrorKind.UNAVAILABLE
            ) from exc
        if hashlib.sha256(stored).hexdigest() != digest:
            raise SpeechError(
                503, "Stored audio checksum mismatch", kind=SpeechErrorKind.UNAVAILABLE
            )

    async def finalize(
        self,
        *,
        recording_id: str,
        user_id: str,
        idempotency_key: str | None = None,
        transcribe: bool = True,
        organization_id: str | None = None,
    ) -> FinalizeResponse:
        del idempotency_key
        try:
            prepared = await self.prepare_finalization(
                recording_id=recording_id,
                user_id=user_id,
                transcribe=transcribe,
                organization_id=organization_id,
            )
        except Exception:
            await self.db.rollback()
            raise
        try:
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        await self.dispatch_finalization(prepared, user_id=user_id)
        refreshed = await self._owned(recording_id, user_id, organization_id)
        job = (
            await self.repo.get_job_for_user(
                prepared.job_id, user_id, organization_id=organization_id
            )
            if prepared.job_id is not None
            else None
        )
        transcript = None
        if job is not None and job.status == "completed" and job.job_type != "assemble":
            transcript = await self._completed_job_result(job.result_json, refreshed, user_id)
        if job is not None and job.job_type == "assemble" and job.status == "completed":
            refreshed = await self._owned(recording_id, user_id, organization_id)
        return FinalizeResponse(
            recording=RecordingResponse.model_validate(refreshed),
            transcript=transcript,
            job_id=job.id if job else None,
            job_status=job.status if job else None,
        )

    async def prepare_finalization(
        self,
        *,
        recording_id: str,
        user_id: str,
        transcribe: bool = True,
        organization_id: str | None = None,
    ) -> FinalizationPreparation:
        """Prepare durable recording/job changes without owning the transaction."""
        recording = await self.repo.get_recording_for_update(
            recording_id, user_id, organization_id=organization_id
        )
        if recording is None:
            raise SpeechError(404, "Recording not found")
        if recording.status == "deleted":
            raise SpeechError(409, "Recording was deleted")
        assets = await self.repo.list_assets(recording.id, original_only=True)
        if not assets:
            raise SpeechError(422, "Recording has no audio")
        self._validate_assets(assets)
        moved = await self.repo.transition_recording(
            recording.id,
            from_statuses=("initialized", "recording", "failed", "cancelled"),
            to_status="finalized",
        )
        if not moved and recording.status not in {
            "finalized",
            "queued",
            "transcribing",
            "completed",
        }:
            raise SpeechError(409, "Recording cannot be finalized in its current state")
        job = None
        dispatch_due = False
        job_created = False
        if transcribe:
            job, created = await self.repo.get_or_create_job(
                recording, idempotency_key=f"finalize:{recording.id}", job_type="transcribe"
            )
            if created:
                await self.repo.transition_recording(
                    recording.id, from_statuses=("finalized",), to_status="queued"
                )
            dispatch_due = self._dispatch_due(job, created=created)
            job_created = created
        # Finalization without transcription must never create a transcription job.
        elif len(assets) > 1:
            job, created = await self.repo.get_or_create_job(
                recording, idempotency_key=f"assemble:{recording.id}", job_type="assemble"
            )
            dispatch_due = self._dispatch_due(job, created=created)
            job_created = created
        await self.db.flush()
        return FinalizationPreparation(
            recording_id=recording.id,
            mode=recording.mode,
            job_id=job.id if job else None,
            dispatch_due=dispatch_due,
            newly_finalized=moved,
            job_created=job_created,
        )

    async def dispatch_finalization(
        self, prepared: FinalizationPreparation, *, user_id: str
    ) -> None:
        if prepared.newly_finalized:
            logger.info(
                "recording_finalized",
                extra={"event": "recording_finalized", "recording_id": prepared.recording_id},
            )
        if prepared.job_created:
            logger.info(
                "speech_job_created",
                extra={
                    "event": "speech_job_created",
                    "recording_id": prepared.recording_id,
                    "job_id": prepared.job_id,
                },
            )
        if not prepared.dispatch_due or prepared.job_id is None:
            return
        from backend.modules.speech.jobs import queue_recording_transcription  # noqa: PLC0415

        try:
            await queue_recording_transcription(
                recording_id=prepared.recording_id,
                user_id=user_id,
                job_id=prepared.job_id,
                queue=self._queue_for_mode(prepared.mode),
            )
        except Exception as exc:
            prometheus_metrics.speech_dispatch_failures_total.inc()
            logger.error(
                "speech_job_dispatch_failed",
                extra={
                    "event": "speech_job_dispatch_failed",
                    "job_id": prepared.job_id,
                    "recording_id": prepared.recording_id,
                    "error_type": type(exc).__name__,
                },
            )
            await self.repo.record_dispatch_outcome(prepared.job_id, failed=True)
        else:
            await self.repo.record_dispatch_outcome(prepared.job_id, failed=False)
        await self.db.commit()

    async def transcribe(
        self,
        *,
        recording_id: str,
        user_id: str,
        idempotency_key: str | None = None,
        reprocess: bool = False,
        organization_id: str | None = None,
        parent_transcript_id: str | None = None,
    ) -> TranscriptResponse:
        recording = await self._owned(recording_id, user_id, organization_id)
        if recording.status not in {"finalized", "completed", "failed"}:
            raise SpeechError(409, "Finalize the recording before transcription")
        key = idempotency_key or (
            f"reprocess:{recording.id}:{uuid4().hex}" if reprocess else f"transcribe:{recording.id}"
        )
        self._validate_key(key)
        job, created = await self.repo.get_or_create_job(
            recording,
            idempotency_key=key,
            job_type="reprocess" if reprocess else "transcribe",
            parent_transcript_id=parent_transcript_id,
        )
        if created:
            await self.repo.transition_recording(
                recording.id, from_statuses=("finalized",), to_status="queued"
            )
        await self.db.commit()
        result = await self.execute_job(job.id, user_id)
        if result is None:
            raise SpeechError(409, "Assembly job does not produce a transcript")
        return result

    async def execute_job(self, job_id: str, user_id: str) -> TranscriptResponse | None:
        job = await self.repo.get_job_by_id_unscoped(job_id)
        if job is None or job.user_id != user_id:
            raise SpeechError(404, "Speech job not found")
        if job.status == "completed":
            if job.job_type == "assemble":
                return None
            recording = await self._owned(job.recording_id, user_id, job.organization_id)
            existing = await self._completed_job_result(job.result_json, recording, user_id)
            if existing is not None:
                return existing
            raise SpeechError(409, "Completed job has no valid transcript")
        if job.status == "cancelled":
            raise SpeechError(409, "Speech job was cancelled")
        recording_id = job.recording_id
        claim_token = await self.repo.claim_job(job_id)
        if claim_token is None:
            await self.db.rollback()
            job = await self.repo.get_job_by_id_unscoped(job_id)
            if job is not None and job.status == "completed":
                if job.job_type == "assemble":
                    return None
                recording = await self._owned(job.recording_id, user_id, job.organization_id)
                existing = await self._completed_job_result(job.result_json, recording, user_id)
                if existing is not None:
                    return existing
            if job is not None and job.attempts >= MAX_SPEECH_JOB_ATTEMPTS:
                await self.repo.fail_exhausted_job(job_id)
                await self.db.commit()
            raise SpeechError(409, "Transcription job is already running or exhausted")
        if job.job_type != "assemble":
            await self.repo.set_recording_status(job.recording_id, "transcribing")
        await self.db.commit()
        logger.info(
            "speech_job_started",
            extra={
                "event": "speech_job_started",
                "job_id": job_id,
                "recording_id": recording_id,
                "attempt": claim_token,
                "stage": job.job_type,
            },
        )

        heartbeat = asyncio.create_task(self._heartbeat_job(job_id, claim_token))
        transcript_version: int | None = None
        try:
            recording = await self.repo.get_recording_unscoped(job.recording_id)
            if recording is None or recording.user_id != user_id:
                raise SpeechError(404, "Recording not found")
            transcript_version = recording.transcript_version
            if recording.deleted_at is not None or recording.status == "deleted":
                await self.repo.finish_job(job_id, claim_token=claim_token, status="cancelled")
                await self.db.commit()
                raise SpeechError(409, "Recording was deleted")
            assets = await self.repo.list_assets(recording.id, original_only=True)
            if job.job_type == "assemble":
                await self._build_final_audio(recording, assets, commit=False)
                completed = await self.repo.finish_job(
                    job_id, claim_token=claim_token, status="completed", result={}
                )
                if not completed:
                    await self.db.rollback()
                    raise SpeechError(409, "Speech job lease was lost")
                await self.db.commit()
                logger.info(
                    "audio_assembly_completed",
                    extra={
                        "event": "audio_assembly_completed",
                        "job_id": job_id,
                        "recording_id": recording_id,
                        "attempt": claim_token,
                    },
                )
                prometheus_metrics.speech_job_outcomes_total.labels(outcome="completed").inc()
                return None

            response, duration_ms = await self._transcribe_recording(recording, user_id)
            processing_ms = response.processing_ms or 0
            logger.info(
                "speech_inference_completed",
                extra={
                    "event": "speech_inference_completed",
                    "job_id": job_id,
                    "recording_id": recording_id,
                    "attempt": claim_token,
                    "duration_ms": processing_ms,
                    "audio_duration_ms": duration_ms,
                },
            )
            if duration_ms > 0:
                prometheus_metrics.speech_realtime_factor.observe(processing_ms / duration_ms)
            if not await self.repo.owns_claim(job_id, claim_token):
                await self.db.rollback()
                raise SpeechError(409, "Speech job lease was lost")
            if recording.deleted_at is not None or recording.status == "deleted":
                await self.repo.finish_job(job_id, claim_token=claim_token, status="cancelled")
                await self.db.commit()
                raise SpeechError(409, "Recording was deleted")
            transcript = await self.repo.add_transcript(
                recording,
                text=response.text,
                kind="revised" if job.job_type == "reprocess" else "original",
                status=response.status,
                language=response.language,
                provider=response.provider,
                model=response.model,
                revision=response.revision or 1,
                processing_ms=response.processing_ms or 0,
                created_by_user_id=None,
                parent_transcript_id=job.parent_transcript_id,
                expected_version=transcript_version,
            )
            await self.repo.add_segments(
                transcript,
                [segment.model_dump(mode="json") for segment in response.segments],
            )
            recording.status = "completed"
            recording.language = response.language
            recording.duration_ms = duration_ms
            recording.error_code = None
            completed = await self.repo.finish_job(
                job_id,
                claim_token=claim_token,
                status="completed",
                result={"transcript_id": transcript.id, "recording_id": recording.id},
            )
            if not completed:
                await self.db.rollback()
                raise SpeechError(409, "Speech job lease was lost")
            await self._enqueue_transcript_finalized(recording, transcript, user_id)
            await self.db.commit()
            logger.info(
                "transcript_saved",
                extra={
                    "event": "transcript_saved",
                    "job_id": job_id,
                    "recording_id": recording_id,
                    "attempt": claim_token,
                    "transcript_version": recording.transcript_version,
                },
            )
            prometheus_metrics.speech_job_outcomes_total.labels(outcome="completed").inc()
        except SpeechError as exc:
            await self.db.rollback()
            retryable = exc.kind in {
                SpeechErrorKind.TIMEOUT,
                SpeechErrorKind.UNAVAILABLE,
                SpeechErrorKind.RATE_LIMIT,
            }
            deferred = False
            if retryable:
                deferred = await self.repo.defer_job(
                    job_id, claim_token=claim_token, error_code=exc.kind.value
                )
            changed = deferred
            if not changed:
                changed = await self.repo.finish_job(
                    job_id,
                    claim_token=claim_token,
                    status="failed",
                    error_code=exc.kind.value,
                )
            if changed:
                await self.repo.set_recording_status(
                    recording_id,
                    "queued" if deferred else "failed",
                    error_code=exc.kind.value,
                    expected_transcript_version=transcript_version,
                )
            await self.db.commit()
            if changed:
                outcome = (
                    "no_speech"
                    if exc.kind == SpeechErrorKind.NO_SPEECH
                    else "retry"
                    if deferred
                    else "failed"
                )
                prometheus_metrics.speech_job_outcomes_total.labels(outcome=outcome).inc()
                logger.warning(
                    "speech_job_failed",
                    extra={
                        "event": "speech_job_failed",
                        "job_id": job_id,
                        "recording_id": recording_id,
                        "attempt": claim_token,
                        "error_category": exc.kind.value,
                        "outcome": outcome,
                    },
                )
            raise
        except Exception as exc:
            await self.db.rollback()
            changed = await self.repo.finish_job(
                job_id,
                claim_token=claim_token,
                status="failed",
                error_code="provider_failed",
            )
            if changed:
                await self.repo.set_recording_status(
                    recording_id,
                    "failed",
                    error_code="provider_failed",
                    expected_transcript_version=transcript_version,
                )
            await self.db.commit()
            if changed:
                prometheus_metrics.speech_job_outcomes_total.labels(outcome="failed").inc()
                logger.error(
                    "speech_job_failed",
                    extra={
                        "event": "speech_job_failed",
                        "job_id": job_id,
                        "recording_id": recording_id,
                        "attempt": claim_token,
                        "error_category": "provider_failed",
                        "error_type": type(exc).__name__,
                        "outcome": "failed",
                    },
                )
            raise SpeechError(
                502, "Speech transcription failed", kind=SpeechErrorKind.PROVIDER
            ) from exc
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        segments = await self.repo.list_segments(transcript.id)
        return self._transcript(transcript, segments)

    async def _enqueue_transcript_finalized(self, recording, transcript, user_id: str) -> None:
        """Persist the meeting-analysis outbox event in the transcript transaction."""

        if recording.mode != "meeting":
            return
        from backend.modules.events.domain import DomainEvent  # noqa: PLC0415
        from backend.modules.events.public import record_event  # noqa: PLC0415

        await record_event(
            self.db,
            DomainEvent(
                event_type="speech.transcript.finalized.v1",
                aggregate_type="speech_recording",
                aggregate_id=recording.id,
                producer="speech",
                dedupe_key=f"speech-transcript-finalized:{transcript.id}",
                payload={
                    "recording_id": recording.id,
                    "user_id": user_id,
                    "organization_id": recording.organization_id,
                    "transcript_id": transcript.id,
                    "transcript_version": transcript.version,
                },
            ),
        )

    async def organization_membership_valid(self, organization_id: str, user_id: str) -> bool:
        return await organization_role(self.db, organization_id, user_id) is not None

    async def get_job_status(
        self, job_id: str, user_id: str, organization_id: str | None = None
    ) -> JobResponse:
        job = await self.repo.get_job_for_user(job_id, user_id, organization_id=organization_id)
        if job is None:
            raise SpeechError(404, "Speech job not found")
        return JobResponse.model_validate(job)

    async def _heartbeat_job(self, job_id: str, claim_token: int) -> None:
        from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker session factory

        while True:
            await asyncio.sleep(max(5, JOB_LEASE_SECONDS / 2))
            try:
                async with SessionLocal() as heartbeat_db:
                    renewed = await SpeechRepository(heartbeat_db).renew_job_lease(
                        job_id, claim_token
                    )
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
    def _dispatch_due(job: SpeechJob, *, created: bool) -> bool:
        if created:
            return True
        now = datetime.now(UTC)
        return (
            job.status == "pending"
            and (job.next_attempt_at is None or job.next_attempt_at <= now)
            and job.updated_at
            <= now - timedelta(seconds=settings.CELERY_SPEECH_RECOVERY_INTERVAL_SECONDS)
        )

    @staticmethod
    def _queue_for_mode(mode: str) -> str:
        if mode == "meeting":
            return settings.CELERY_SPEECH_MEETINGS_QUEUE
        return settings.CELERY_SPEECH_TRANSCRIBE_QUEUE

    @staticmethod
    def _validate_key(key: str) -> None:
        if not key or len(key) > _MAX_IDEMPOTENCY_KEY_LENGTH:
            raise SpeechError(422, "Invalid idempotency key")

    async def _transcribe_recording(
        self,
        recording: SpeechRecording,
        user_id: str,
        *,
        quota_operation_id: str | None = None,
    ) -> tuple[Any, int]:
        policy = strictest(
            recording_policy(recording),
            await resolve_for_organization(self.db, recording.organization_id),
        )
        with use_policy(policy):
            self._enforce_processing_mode(recording)
        assets = await self.repo.list_assets(recording.id, original_only=True)
        if not assets:
            raise SpeechError(422, "Recording has no audio")
        self._validate_assets(assets)
        if sum(asset.size_bytes for asset in assets) != recording.total_audio_bytes:
            raise SpeechError(
                422, "Recording audio manifest is incomplete", kind=SpeechErrorKind.INVALID_REQUEST
            )
        self._require_storage()
        limits = mode_limits(recording.mode)
        # No read transaction or connection is retained during decoding/inference.
        await self.db.commit()
        recording_id, organization_id = recording.id, recording.organization_id

        async def refresh_policy() -> ProcessingPolicy:
            from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker boundary

            async with SessionLocal() as context_db:
                service = SpeechService(context_db)
                current = await service._owned(recording_id, user_id, organization_id)
                if organization_id and not await service.organization_membership_valid(
                    organization_id, user_id
                ):
                    raise SpeechError(403, "Organization access denied")
                return strictest(
                    policy,
                    recording_policy(current),
                    await resolve_for_organization(context_db, organization_id),
                )

        suffix = _suffix_for(assets[0].content_type)
        filename = f"recording.{suffix}"
        with tempfile.TemporaryDirectory(prefix="speech-window-") as directory:
            media_path = f"{directory}/media.{suffix}"
            pcm_path = f"{directory}/audio.pcm"
            assembly_started = perf_counter()
            await self._download_assets_to_file(assets, media_path)
            logger.info(
                "audio_assembly_completed",
                extra={
                    "event": "audio_assembly_completed",
                    "recording_id": recording.id,
                    "segment_count": len(assets),
                    "duration_ms": round((perf_counter() - assembly_started) * 1000, 2),
                },
            )
            decode_started = perf_counter()
            async with admission.media_slot():
                duration = await prepare_pcm_file(
                    media_path,
                    filename,
                    pcm_path,
                    max_duration_seconds=limits.max_duration_seconds,
                    max_pcm_bytes=int(limits.max_duration_seconds * 16_000 * 2) + 64 * 1024,
                )
            logger.info(
                "audio_decode_completed",
                extra={
                    "event": "audio_decode_completed",
                    "recording_id": recording.id,
                    "duration_ms": round((perf_counter() - decode_started) * 1000, 2),
                    "audio_duration_ms": round(duration * 1000),
                },
            )
            windows = iter_pcm_windows(
                pcm_path,
                window_seconds=settings.STT_WINDOW_SECONDS,
                overlap_seconds=settings.STT_WINDOW_OVERLAP_SECONDS,
            )
            with use_policy(policy):
                result = await self.engine.transcribe_pcm_windows(
                    windows,
                    total_duration_seconds=duration,
                    user_id=user_id,
                    organization_id=recording.organization_id,
                    mode=recording.mode,
                    quota_operation_id=quota_operation_id,
                    refresh_policy=refresh_policy,
                )
            response = result.response
            if recording.mode == "meeting" and settings.MEETINGS_DIARIZATION_PROVIDER != "none":
                try:
                    turns = await get_diarization_provider().diarize(
                        audio_path=media_path, language=response.language
                    )
                    if turns:
                        segment_dicts = assign_speakers(
                            [segment.model_dump(mode="json") for segment in response.segments],
                            turns,
                        )
                        response = response.model_copy(
                            update={
                                "segments": [
                                    type(segment)(**item)
                                    for segment, item in zip(
                                        response.segments, segment_dicts, strict=False
                                    )
                                ]
                            }
                        )
                except Exception:
                    logger.warning(
                        "Diarization failed; preserving transcript recording=%s", recording.id
                    )
        return response, round(duration * 1000)

    async def _download_assets_to_file(self, assets: list[Any], path: str) -> None:
        for asset in assets:
            part = f"{path}.{asset.sequence}.part"
            try:
                await self.storage.download_to_file(asset.object_key, part)
            except (ObjectStorageError, StorageNotConfiguredError) as exc:
                raise SpeechError(
                    503, "Recording audio is unavailable", kind=SpeechErrorKind.UNAVAILABLE
                ) from exc
            if not await asyncio.to_thread(
                _asset_file_matches, part, asset.size_bytes, asset.sha256
            ):
                raise SpeechError(
                    503, "Stored audio checksum mismatch", kind=SpeechErrorKind.UNAVAILABLE
                )
            await asyncio.to_thread(_append_and_remove, part, path)

    async def _build_final_audio(
        self, recording: SpeechRecording, assets: list[Any], *, commit: bool = True
    ) -> Any:
        current = await self.repo.list_assets(recording.id)
        existing = next((asset for asset in current if not asset.is_original), None)
        if existing is not None:
            return existing
        if not assets:
            return None
        self._validate_assets(assets)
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
            if commit:
                await self.db.commit()
            return final
        with tempfile.TemporaryDirectory(prefix="speech-final-") as directory:
            media_path = f"{directory}/media.{suffix}"
            final_path = f"{directory}/final.{suffix}"
            await self._download_assets_to_file(assets, media_path)
            remuxed = await remux_to_file(media_path, f"recording.{suffix}", final_path)
            upload_path = final_path if remuxed else media_path
            key = (
                f"speech/{_owner_scope(recording.organization_id, recording.user_id)}/"
                f"{recording.id}/final-{uuid4().hex}.{suffix}"
            )
            try:
                await self.storage.upload_from_file(
                    object_key=key,
                    path=upload_path,
                    content_type=first.content_type,
                    cache_control=_PRIVATE_CACHE_CONTROL,
                )
            except (ObjectStorageError, StorageNotConfiguredError) as exc:
                raise SpeechError(
                    503,
                    "Final recording could not be saved",
                    kind=SpeechErrorKind.UNAVAILABLE,
                ) from exc
            body_size = await asyncio.to_thread(os.path.getsize, upload_path)
            body_sha = await asyncio.to_thread(_sha256_file, upload_path)
        final = await self.repo.add_asset(
            recording,
            track_id="final",
            sequence=0,
            object_key=key,
            content_type=first.content_type,
            size_bytes=body_size,
            sha256=body_sha,
            duration_ms=recording.duration_ms,
            codec=first.codec,
            channels=first.channels,
            sample_rate=first.sample_rate,
            is_original=False,
        )
        if commit:
            await self.db.commit()
        return final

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
        text: str | None,
        language: str | None,
        segments: list[dict[str, Any]] | None = None,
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
        canonical = current
        if current.kind == "user_edit" and current.parent_transcript_id:
            parent = await self.repo.get_transcript(current.parent_transcript_id)
            if parent is not None:
                canonical = parent
        if segments:
            original = await self.repo.list_segments(canonical.id)
            by_id = {segment.id: segment for segment in original}
            provided_ids = [str(segment.get("id") or "") for segment in segments]
            if (
                not all(provided_ids)
                or len(provided_ids) != len(set(provided_ids))
                or set(provided_ids) != set(by_id)
            ):
                raise SpeechError(422, "Transcript segments must match the current revision")
            previous_start = -1
            speakers = {segment.speaker_id for segment in original}
            for item in segments:
                source = by_id[str(item["id"])]
                start = int(item.get("start_ms") or 0)
                end = int(item.get("end_ms") or 0)
                if (
                    start < source.start_ms
                    or end > source.end_ms
                    or start < previous_start
                    or end <= start
                    or item.get("speaker_id") not in speakers | {None}
                ):
                    raise SpeechError(422, "Transcript segment correction is invalid")
                previous_start = start
            text = "\n".join(str(segment.get("text") or "") for segment in segments)
        resolved_text = (
            text
            if text is not None
            else " ".join(str(segment.get("text") or "") for segment in segments or []).strip()
        )
        if len(resolved_text) > settings.STT_MAX_NORMALIZED_BYTES * 16:
            raise SpeechError(413, "Transcript is too large")
        transcript = await self.repo.add_transcript(
            recording,
            text=resolved_text,
            kind="revised" if segments else "user_edit",
            status="final",
            language=language or current.language,
            provider=current.provider,
            model=current.model,
            revision=current.revision + 1,
            processing_ms=None,
            created_by_user_id=user_id,
            parent_transcript_id=canonical.id,
        )
        if segments:
            await self.repo.add_segments(transcript, segments)
        await self.db.commit()
        saved_segments = await self.repo.list_segments(transcript.id) if segments else []
        return self._transcript(transcript, saved_segments)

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
        recording = await self.repo.get_recording_for_update(
            recording_id, user_id, organization_id=organization_id
        )
        if recording is None:
            existing = await self.repo.get_recording(
                recording_id,
                user_id,
                include_deleted=True,
                organization_id=organization_id,
            )
            if existing is not None and existing.status == "deleted":
                invalidations = await purge_derived_content(self.db, existing, retain_saved=False)
                await self.db.commit()
                await self._invalidate_derived_caches(invalidations)
                await self.process_deletion_targets()
                return
            raise SpeechError(404, "Recording not found")
        if recording.status == "deleted":
            await self.process_deletion_targets()
            return
        assets = await self.repo.list_assets(recording.id)
        keys = [asset.object_key for asset in assets]
        await self.repo.add_deletion_targets(recording_id=recording.id, object_keys=keys)
        await self.repo.cancel_jobs_for_recording(recording.id)
        await self.repo.delete_recording_assets(recording.id)
        invalidations = await purge_derived_content(self.db, recording, retain_saved=False)
        await self.repo.delete_transcripts(recording.id)
        recording.status = "deleted"
        recording.deleted_at = datetime.now(UTC)
        await self.db.commit()
        await self._invalidate_derived_caches(invalidations)
        await self.process_deletion_targets()

    async def expire_audio(
        self, recording_id: str, user_id: str, organization_id: str | None = None
    ) -> None:
        recording = await self.repo.get_recording_for_update(
            recording_id, user_id, organization_id=organization_id
        )
        if recording is None:
            raise SpeechError(404, "Recording not found")
        if recording.status in {"initialized", "recording", "queued", "transcribing"}:
            raise SpeechError(409, "Active recording cannot have its audio expired")
        assets = await self.repo.list_assets(recording.id)
        if not assets:
            await self.db.commit()
            return
        await self.repo.add_deletion_targets(
            recording_id=recording.id, object_keys=[asset.object_key for asset in assets]
        )
        await self.repo.cancel_jobs_for_recording(recording.id)
        await self.repo.delete_recording_assets(recording.id)
        recording.total_audio_bytes = 0
        await self.db.commit()
        await self.process_deletion_targets()

    async def expire_transcripts(
        self, recording_id: str, user_id: str, organization_id: str | None = None
    ) -> None:
        recording = await self.repo.get_recording_for_update(
            recording_id, user_id, organization_id=organization_id
        )
        if recording is None:
            raise SpeechError(404, "Recording not found")
        await self.repo.cancel_jobs_for_recording(recording.id)
        invalidations = await purge_derived_content(self.db, recording, retain_saved=True)
        await self.repo.delete_transcripts(recording.id)
        await self.db.commit()
        await self._invalidate_derived_caches(invalidations)

    @staticmethod
    async def _invalidate_derived_caches(
        scopes: set[tuple[str, str | None]],
    ) -> None:
        for user_id, project_id in scopes:
            try:
                await invalidate_retrieval_cache_for_document(
                    user_id=user_id, project_id=project_id
                )
            except Exception:
                logger.warning("RAG cache invalidation failed during speech deletion")

    async def process_deletion_targets(self, *, limit: int = 100) -> int:
        from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker session factory

        async with SessionLocal() as target_db:
            repo = SpeechRepository(target_db)
            targets = await repo.list_due_deletion_targets(limit=limit)
            completed = 0
            for target in targets:
                if not await repo.claim_deletion_target(target.id):
                    await target_db.rollback()
                    continue
                await target_db.commit()
                try:
                    if not await repo.asset_key_is_referenced(target.object_key):
                        await self.storage.delete_object_or_raise(target.object_key)
                except Exception as exc:
                    await repo.mark_deletion_target(target.id, ok=False, error=type(exc).__name__)
                else:
                    await repo.mark_deletion_target(target.id, ok=True)
                    completed += 1
                await target_db.commit()
            return completed

    async def transcribe_upload(
        self,
        file: UploadFile,
        *,
        user_id: str | None,
        organization_id: str | None,
        mode: str = "dictation",
        persist_audio: bool | None = None,
        persist_transcript: bool | None = None,
        processing_policy: str | None = None,
        idempotency_key: str | None = None,
    ) -> Any:
        """Transient or persistent one-shot transcription through one pipeline."""
        normalized = normalize_mode(mode)
        had_transaction = self.db.in_transaction()
        keep_audio = (
            settings.STT_PERSIST_RECORDINGS or normalized in {"note", "meeting"}
            if persist_audio is None
            else persist_audio
        )
        keep_transcript = True if persist_transcript is None else persist_transcript
        if keep_audio and not keep_transcript:
            raise SpeechError(422, "Saving audio requires saving its transcript")
        recording_id = None
        if idempotency_key:
            self._validate_key(idempotency_key)
            if user_id and keep_transcript:
                recording_id = str(
                    uuid5(NAMESPACE_URL, f"speech:oneshot:{user_id}:{idempotency_key}")
                )
                existing = await self._existing_one_shot_result(
                    recording_id, user_id, organization_id, normalized, keep_audio
                )
                if existing is not None:
                    return existing
        requested = parse_policy(processing_policy)
        policy = strictest(
            resolve_policy(requested=requested),
            await resolve_for_organization(self.db, organization_id),
        )
        if not had_transaction and self.db.in_transaction():
            await self.db.rollback()
        try:
            ensure_audio_allowed(policy, remote=stt_engine_is_remote())
        except PolicyViolation as exc:
            raise SpeechError(409, str(exc), kind=SpeechErrorKind.CONFIGURATION) from exc
        with use_policy(policy):
            result = await self.engine.transcribe_upload(
                file,
                user_id=user_id,
                organization_id=organization_id,
                mode=normalized,
                quota_operation_id=(
                    f"oneshot:{user_id}:{idempotency_key}" if idempotency_key else None
                ),
            )
        if keep_transcript and user_id:
            try:
                return await self._persist_engine_result(
                    result,
                    user_id=user_id,
                    organization_id=organization_id,
                    mode=normalized,
                    persist_audio=keep_audio,
                    persist_transcript=True,
                    processing_policy=policy,
                    recording_id=recording_id,
                )
            except IntegrityError:
                await self.db.rollback()
                if recording_id is not None:
                    existing = await self._existing_one_shot_result(
                        recording_id, user_id, organization_id, normalized, keep_audio
                    )
                    if existing is not None:
                        return existing
                raise
        return result.response

    async def _existing_one_shot_result(
        self,
        recording_id: str,
        user_id: str,
        organization_id: str | None,
        mode: str,
        persist_audio: bool,
    ) -> TranscriptionResponse | None:
        recording = await self.repo.get_recording_unscoped(recording_id)
        if recording is None:
            return None
        if (
            recording.user_id != user_id
            or recording.organization_id != organization_id
            or recording.deleted_at is not None
            or recording.mode != mode
            or (recording.metadata_json or {}).get("one_shot_persist_audio") != persist_audio
        ):
            raise SpeechError(409, "Idempotency key belongs to a different recording")
        transcripts = await self.repo.list_transcripts(recording.id, limit=1)
        if recording.status != "completed" or not transcripts:
            raise SpeechError(409, "Recording persistence is incomplete")
        transcript = transcripts[0]
        segments = await self.repo.list_segments(transcript.id)
        return TranscriptionResponse(
            text=transcript.text,
            provider=transcript.provider or "unknown",
            model=transcript.model or "unknown",
            language=transcript.language,
            duration_ms=recording.duration_ms,
            processing_ms=transcript.processing_ms,
            recording_id=recording.id,
            transcript_id=transcript.id,
            status=cast(Literal["partial", "final"], transcript.status),
            revision=transcript.revision,
            segments=[
                TranscriptionSegment(
                    id=segment.id,
                    text=segment.text,
                    start_ms=segment.start_ms,
                    end_ms=segment.end_ms,
                    speaker_id=segment.speaker_id,
                    language=segment.language,
                    words=segment.words_json,
                )
                for segment in segments
            ],
        )

    async def _persist_engine_result(
        self,
        result: EngineResult,
        *,
        user_id: str,
        organization_id: str | None,
        mode: str,
        persist_audio: bool,
        persist_transcript: bool,
        processing_policy: ProcessingPolicy | None = None,
        recording_id: str | None = None,
    ) -> Any:
        response = result.response
        transcript: SpeechTranscript | None = None
        if persist_audio:
            self._require_storage()
        recording = await self.repo.create_recording(
            user_id=user_id,
            organization_id=organization_id,
            project_id=None,
            conversation_id=None,
            mode=mode,
            source="upload",
            title=None,
            retention="standard",
            metadata={
                "processing_mode": (processing_policy.value if processing_policy else "standard"),
                "one_shot_persist_audio": persist_audio,
            },
            recording_id=recording_id,
        )
        if persist_audio:
            from backend.core.db.session import SessionLocal  # noqa: PLC0415

            suffix = _suffix_for(result.content_type)
            key = (
                f"speech/{_owner_scope(organization_id, user_id)}/{recording.id}/original.{suffix}"
            )
            async with SessionLocal() as cleanup_db:
                target_id = await SpeechRepository(cleanup_db).create_upload_cleanup_target(
                    recording.id, key
                )
                await cleanup_db.commit()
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
            await self.repo.cancel_upload_cleanup_target(target_id)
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
        transcript = await self.repo.get_transcript_for_user(
            str(transcript_id), user_id, organization_id=recording.organization_id
        )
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
        policy = recording_policy(recording)
        try:
            ensure_audio_allowed(policy, remote=stt_engine_is_remote())
        except PolicyViolation as exc:
            raise SpeechError(409, str(exc), kind=SpeechErrorKind.CONFIGURATION) from exc

    def _require_storage(self) -> None:
        if not self.storage.is_configured or settings.STORAGE_PUBLIC_READ:
            raise SpeechError(
                503, "Private speech storage is unavailable", kind=SpeechErrorKind.UNAVAILABLE
            )

    async def ensure_recording_storage(self) -> None:
        self._require_storage()
        status = await self.storage.check_connection_status()
        if status != "ready":
            message = {
                "forbidden": "Recording storage credentials cannot access the private bucket",
                "authentication-failed": "Recording storage credentials were rejected",
                "bucket-missing": "Recording storage bucket does not exist",
            }.get(status, "Recording storage is temporarily unavailable")
            kind = (
                SpeechErrorKind.CONFIGURATION
                if status in {"forbidden", "authentication-failed", "bucket-missing"}
                else SpeechErrorKind.UNAVAILABLE
            )
            raise SpeechError(
                503,
                message,
                kind=kind,
            )

    @staticmethod
    def _transcript(
        transcript: SpeechTranscript, segments: list[SpeechSegment]
    ) -> TranscriptResponse:
        return TranscriptResponse.model_validate(transcript).model_copy(
            update={"segments": [SegmentResponse.model_validate(segment) for segment in segments]}
        )
