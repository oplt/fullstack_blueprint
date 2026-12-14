"""Persistent speech API.

The legacy ``/ai/audio/transcriptions`` endpoint remains available; this module
adds recording lifecycle, transcript versioning and job-backed transcription.
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import suppress
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.core.processing_policy import recording_policy, resolve_policy, strictest
from backend.modules.identity.dependencies import (
    get_authorized_organization_id,
    get_current_principal,
    get_websocket_principal,
)
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.identity.public import Principal
from backend.modules.speech.admission import enforce_speech_rate_limit
from backend.modules.speech.config import normalize_mode
from backend.modules.speech.context import refresh_live_policy
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.schemas import (
    AudioAssetResponse,
    FinalizeResponse,
    JobResponse,
    LiveSessionCreate,
    LiveSessionResponse,
    RecordingAudioResponse,
    RecordingCreate,
    RecordingDetail,
    RecordingListResponse,
    RecordingResponse,
    SegmentUploadResponse,
    TranscriptionResponse,
    TranscriptPatch,
    TranscriptResponse,
)
from backend.modules.speech.service import SpeechService
from backend.modules.speech.streaming import (
    LiveSession,
    create_live_session,
    event,
    get_live_session,
    origin_is_allowed,
    release_live_session,
    transcribe_live,
    update_live_session_state,
)

router = APIRouter()
_refresh_live_policy = refresh_live_policy
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]
_MAX_BATCH_FILES = 5


def _service(db: AsyncSession) -> SpeechService:
    return SpeechService(db)


@router.post("/recordings", response_model=RecordingResponse, status_code=201)
async def create_recording(
    payload: RecordingCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> RecordingResponse:
    try:
        return await _service(db).create_recording(
            user_id=current_user.id,
            organization_id=organization_id,
            payload=payload,
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/recordings", response_model=RecordingListResponse)
async def list_recordings(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
    mode: str | None = Query(default=None),
    conversation_id: str | None = Query(default=None),
    project_id: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> RecordingListResponse:
    try:
        items, total = await _service(db).list_recordings(
            current_user.id,
            limit=limit,
            offset=offset,
            mode=mode,
            conversation_id=conversation_id,
            project_id=project_id,
            organization_id=organization_id,
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return RecordingListResponse(items=items, total=total)


@router.get("/recordings/{recording_id}", response_model=RecordingDetail)
async def get_recording(
    recording_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> RecordingDetail:
    try:
        return await _service(db).get_recording(recording_id, current_user.id, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get(
    "/recordings/{recording_id}/segments",
    response_model=list[AudioAssetResponse],
)
async def list_segments(
    recording_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> list[AudioAssetResponse]:
    try:
        return await _service(db).segment_manifest(
            recording_id=recording_id,
            user_id=current_user.id,
            organization_id=organization_id,
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post(
    "/recordings/{recording_id}/segments",
    response_model=SegmentUploadResponse,
    status_code=201,
)
async def upload_segment(
    recording_id: str,
    file: Annotated[UploadFile, File()],
    sequence: Annotated[int, Form(ge=0)] = 0,
    track_id: Annotated[str, Form(max_length=64)] = "track-0",
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> SegmentUploadResponse:
    limit = settings.STT_MAX_SEGMENT_BYTES
    data = await file.read(limit + 1)
    await file.close()
    try:
        asset = await _service(db).upload_segment(
            recording_id=recording_id,
            user_id=current_user.id,
            data=data,
            content_type=file.content_type or "application/octet-stream",
            sequence=sequence,
            track_id=track_id,
            organization_id=organization_id,
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return SegmentUploadResponse(
        recording_id=recording_id,
        asset_id=asset.id,
        sequence=asset.sequence,
        track_id=asset.track_id,
        size_bytes=asset.size_bytes,
    )


@router.post(
    "/recordings/{recording_id}/segments/batch",
    response_model=list[SegmentUploadResponse],
    status_code=201,
)
async def upload_segment_batch(
    recording_id: str,
    files: Annotated[list[UploadFile], File()],
    start_sequence: Annotated[int, Form(ge=0)],
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> list[SegmentUploadResponse]:
    if not 1 <= len(files) <= _MAX_BATCH_FILES:
        raise HTTPException(status_code=422, detail="Batch must contain 1 to 5 audio segments")
    service = _service(db)
    total_bytes = 0
    parts: list[tuple[bytes, str]] = []
    for file in files:
        remaining = settings.STT_MAX_SEGMENT_BYTES - total_bytes
        data = await file.read(remaining + 1)
        await file.close()
        total_bytes += len(data)
        if total_bytes > settings.STT_MAX_SEGMENT_BYTES:
            raise HTTPException(status_code=413, detail="Audio batch is too large")
        parts.append((data, file.content_type or "application/octet-stream"))
    result: list[SegmentUploadResponse] = []
    for offset, (data, content_type) in enumerate(parts):
        sequence = start_sequence + offset
        try:
            asset = await service.upload_segment(
                recording_id=recording_id,
                user_id=current_user.id,
                data=data,
                content_type=content_type,
                sequence=sequence,
                organization_id=organization_id,
            )
        except SpeechError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        result.append(
            SegmentUploadResponse(
                recording_id=recording_id,
                asset_id=asset.id,
                sequence=asset.sequence,
                track_id=asset.track_id,
                size_bytes=asset.size_bytes,
            )
        )
    return result


@router.post(
    "/recordings/{recording_id}/finalize",
    response_model=FinalizeResponse,
    status_code=202,
)
async def finalize_recording(
    recording_id: str,
    idempotency_key: IdempotencyKey = None,
    transcribe: bool = Query(default=True),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> FinalizeResponse:
    try:
        return await _service(db).finalize(
            recording_id=recording_id,
            user_id=current_user.id,
            idempotency_key=idempotency_key,
            transcribe=transcribe,
            organization_id=organization_id,
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/recordings/{recording_id}/audio", response_model=RecordingAudioResponse)
async def get_recording_audio(
    recording_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> RecordingAudioResponse:
    try:
        url, expires_in = await _service(db).audio_url(
            recording_id, current_user.id, organization_id
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return RecordingAudioResponse(recording_id=recording_id, url=url, expires_in=expires_in)


@router.delete("/recordings/{recording_id}", status_code=204)
async def delete_recording(
    recording_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> None:
    try:
        await _service(db).delete_recording(recording_id, current_user.id, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post(
    "/transcriptions",
    response_model=TranscriptionResponse,
    dependencies=[Depends(enforce_speech_rate_limit)],
)
async def transcribe_upload(
    file: Annotated[UploadFile, File()],
    mode: str = Form(default="dictation"),
    persist_audio: Annotated[bool | None, Form()] = None,
    persist_transcript: Annotated[bool | None, Form()] = None,
    processing_policy: Annotated[
        Literal["local_only", "hybrid", "cloud_allowed"] | None, Form()
    ] = None,
    idempotency_key: IdempotencyKey = None,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> TranscriptionResponse:
    if file.size is not None and file.size > settings.STT_MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="Recording is too large")
    try:
        result = await _service(db).transcribe_upload(
            file,
            user_id=current_user.id,
            organization_id=organization_id,
            mode=normalize_mode(mode),
            persist_audio=persist_audio,
            persist_transcript=persist_transcript,
            processing_policy=processing_policy,
            idempotency_key=idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        await file.close()
    return result


@router.get("/jobs/{job_id}", response_model=JobResponse)
async def get_speech_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> JobResponse:
    try:
        return await _service(db).get_job_status(job_id, current_user.id, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/transcripts/{transcript_id}", response_model=TranscriptResponse)
async def get_transcript(
    transcript_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> TranscriptResponse:
    try:
        return await _service(db).get_transcript(transcript_id, current_user.id, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.patch("/transcripts/{transcript_id}", response_model=TranscriptResponse)
async def update_transcript(
    transcript_id: str,
    payload: TranscriptPatch,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> TranscriptResponse:
    try:
        return await _service(db).update_transcript(
            transcript_id,
            current_user.id,
            text=payload.text,
            language=payload.language,
            segments=[item.model_dump(mode="json") for item in payload.segments]
            if payload.segments is not None
            else None,
            organization_id=organization_id,
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/transcripts/{transcript_id}/reprocess", response_model=TranscriptResponse)
async def reprocess_transcript(
    transcript_id: str,
    idempotency_key: IdempotencyKey = None,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> TranscriptResponse:
    del idempotency_key  # reprocess intentionally creates a new transcript version
    try:
        return await _service(db).reprocess(transcript_id, current_user.id, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/live/sessions", response_model=LiveSessionResponse, status_code=201)
async def create_live_transcription_session(
    payload: LiveSessionCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> LiveSessionResponse:
    if not settings.STT_LIVE_ENABLED:
        raise HTTPException(status_code=404, detail="Live transcription is disabled")
    mode = normalize_mode(payload.mode)
    policy = resolve_policy(requested=payload.processing_policy)
    if payload.recording_id:
        recording = await _service(db).repo.get_recording(
            payload.recording_id, current_user.id, organization_id=organization_id
        )
        if recording is None:
            raise HTTPException(status_code=404, detail="Recording not found")
        policy = strictest(policy, recording_policy(recording))
    try:
        session = await create_live_session(
            user_id=current_user.id,
            mode=mode,
            recording_id=payload.recording_id,
            organization_id=organization_id,
            processing_policy=policy.value,
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return LiveSessionResponse(
        session_id=str(session["session_id"]),
        websocket_path=f"/api/v1/speech/live/{session['session_id']}",
        expires_in=settings.STT_LIVE_SESSION_TTL_SECONDS,
    )


@router.websocket("/live/{session_id}")
async def live_transcription(
    websocket: WebSocket,
    session_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_websocket_principal),
) -> None:
    if not settings.STT_LIVE_ENABLED:
        await websocket.close(code=4404)
        return
    if not origin_is_allowed(websocket.headers.get("origin"), websocket.headers.get("host")):
        await websocket.close(code=4403)
        return
    payload = await get_live_session(session_id, current_user.id)
    if payload is None:
        await websocket.close(code=4404)
        return
    recording_id = payload.get("recording_id")
    organization_id = payload.get("organization_id")
    if organization_id and not await _membership_valid(db, str(organization_id), current_user.id):
        await websocket.close(code=4403)
        return
    organization_policy = await resolve_for_organization(db, organization_id)
    if recording_id:
        recording = await SpeechService(db).repo.get_recording(
            str(recording_id), current_user.id, organization_id=organization_id
        )
        if recording is None:
            await websocket.close(code=4403)
            return
        policy = strictest(
            resolve_policy(requested=str(payload.get("processing_policy") or "cloud_allowed")),
            recording_policy(recording),
            organization_policy,
        )
    else:
        policy = strictest(
            resolve_policy(requested=str(payload.get("processing_policy") or "cloud_allowed")),
            organization_policy,
        )
    session = LiveSession(
        session_id=session_id,
        user_id=current_user.id,
        mode=str(payload.get("mode") or "dictation"),
        recording_id=str(recording_id) if recording_id else None,
        organization_id=organization_id,
        processing_policy=policy.value,
    )
    session.restore(payload.get("state") or {})
    if session.finalized:
        await websocket.close(code=4409)
        return
    await websocket.accept()
    send_lock = asyncio.Lock()
    audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=4)

    async def consumer() -> None:
        while True:
            chunk = await audio_queue.get()
            try:
                if chunk is None:
                    return
                session.append(chunk)
                if session.should_flush():
                    await _send_live_result(websocket, session, final=False, lock=send_lock)
                    await update_live_session_state(session_id, session)
            finally:
                audio_queue.task_done()

    deadline = time.monotonic() + settings.STT_LIVE_MAX_SESSION_SECONDS
    next_membership_check = time.monotonic() + 60
    finished = False
    try:
        async with asyncio.TaskGroup() as task_group:
            task_group.create_task(consumer())

            async def finish(final: bool) -> None:
                await audio_queue.put(None)
                await audio_queue.join()
                if final and not session.finalized:
                    ok = await _send_live_result(websocket, session, final=True, lock=send_lock)
                    if ok:
                        await update_live_session_state(session_id, session)

            while True:
                if organization_id and time.monotonic() >= next_membership_check:
                    if not await _membership_valid(db, str(organization_id), current_user.id):
                        await websocket.close(code=4403)
                        break
                    next_membership_check = time.monotonic() + 60
                idle_remaining = min(
                    settings.STT_LIVE_IDLE_TIMEOUT_SECONDS, deadline - time.monotonic()
                )
                if idle_remaining <= 0:
                    await websocket.close(code=4408)
                    break
                try:
                    message = await asyncio.wait_for(websocket.receive(), timeout=idle_remaining)
                except TimeoutError:
                    await websocket.close(code=4408)
                    break
                if message.get("type") == "websocket.disconnect":
                    break
                chunk = message.get("bytes")
                if chunk:
                    if len(chunk) > settings.STT_LIVE_MAX_FRAME_BYTES or len(chunk) % 2:
                        await websocket.close(code=4409)
                        break
                    if session.buffer_bytes + len(chunk) > settings.STT_LIVE_MAX_BUFFER_BYTES:
                        await websocket.close(code=4413)
                        break
                    sequence = (
                        session.pending_sequence
                        if session.pending_sequence is not None
                        else session.last_sequence + 1
                    )
                    if not session.accept_sequence(sequence):
                        async with send_lock:
                            await websocket.send_text(
                                event(
                                    "audio.ack",
                                    {"sequence": sequence, "duplicate": True},
                                )
                            )
                        continue
                    await audio_queue.put(chunk)
                    async with send_lock:
                        await websocket.send_text(
                            event(
                                "audio.ack",
                                {
                                    "sequence": sequence,
                                    "buffered_bytes": session.buffer_bytes,
                                },
                            )
                        )
                    continue
                control = _control_message(message.get("text"))
                if control is None:
                    continue
                action = control.get("type")
                if action == "audio.begin":
                    sequence = control.get("sequence")
                    if isinstance(sequence, int) and sequence >= 0:
                        session.pending_sequence = sequence
                elif action == "resume":
                    sequence = control.get("sequence")
                    if isinstance(sequence, int):
                        session.last_sequence = max(session.last_sequence, sequence)
                    async with send_lock:
                        await websocket.send_text(
                            event(
                                "session.resumed",
                                {
                                    "session_id": session_id,
                                    "last_sequence": session.last_sequence,
                                    "offset_samples": session.offset_samples,
                                },
                            )
                        )
                elif action == "finalize":
                    await finish(final=True)
                    finished = True
                    break
                elif action == "reset":
                    session.reset()
                    await update_live_session_state(session_id, session)
                    async with send_lock:
                        await websocket.send_text(
                            event("session.reset", {"session_id": session_id})
                        )
                elif action == "ping":
                    async with send_lock:
                        await websocket.send_text(event("pong", {"session_id": session_id}))
            if not finished:
                await audio_queue.put(None)
                await audio_queue.join()
    except WebSocketDisconnect:
        pass
    finally:
        await release_live_session(session_id, current_user.id)
        with suppress(RuntimeError):
            await websocket.close()


async def _membership_valid(db: AsyncSession, organization_id: str, user_id: str) -> bool:
    return await SpeechService(db).organization_membership_valid(organization_id, user_id)


def _control_message(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


async def _send_live_result(
    websocket: WebSocket,
    session: LiveSession,
    *,
    final: bool,
    lock: asyncio.Lock,
) -> bool:
    try:
        await _refresh_live_policy(session)
        result = await transcribe_live(session, final=final)
    except SpeechError as exc:
        async with lock:
            await websocket.send_text(
                event("error", {"status": exc.status_code, "message": str(exc)})
            )
        return False
    payload = result.model_dump(mode="json")
    async with lock:
        await websocket.send_text(
            event("transcript.final" if final else "transcript.partial", payload)
        )
    return True
