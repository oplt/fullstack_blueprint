"""Persistent speech API.

The legacy ``/ai/audio/transcriptions`` endpoint remains available; this module
adds recording lifecycle, transcript versioning and job-backed transcription.
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import suppress
from typing import Annotated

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
from backend.modules.identity.dependencies import (
    get_authorized_organization_id,
    get_current_user,
    get_websocket_user,
)
from backend.modules.identity.models import User
from backend.modules.speech.admission import enforce_speech_rate_limit
from backend.modules.speech.config import normalize_mode
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.schemas import (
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
)

router = APIRouter()
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]


def _service(db: AsyncSession) -> SpeechService:
    return SpeechService(db)


@router.post("/recordings", response_model=RecordingResponse, status_code=201)
async def create_recording(
    payload: RecordingCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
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
    current_user: User = Depends(get_current_user),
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
    current_user: User = Depends(get_current_user),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> RecordingDetail:
    try:
        return await _service(db).get_recording(recording_id, current_user.id, organization_id)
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
    current_user: User = Depends(get_current_user),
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
    "/recordings/{recording_id}/finalize",
    response_model=FinalizeResponse,
    status_code=202,
)
async def finalize_recording(
    recording_id: str,
    idempotency_key: IdempotencyKey = None,
    transcribe: bool = Query(default=True),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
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
    current_user: User = Depends(get_current_user),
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
    current_user: User = Depends(get_current_user),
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
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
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
    current_user: User = Depends(get_current_user),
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
    current_user: User = Depends(get_current_user),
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
    current_user: User = Depends(get_current_user),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> TranscriptResponse:
    try:
        return await _service(db).update_transcript(
            transcript_id,
            current_user.id,
            text=payload.text,
            language=payload.language,
            organization_id=organization_id,
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/transcripts/{transcript_id}/reprocess", response_model=TranscriptResponse)
async def reprocess_transcript(
    transcript_id: str,
    idempotency_key: IdempotencyKey = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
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
    current_user: User = Depends(get_current_user),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> LiveSessionResponse:
    if not settings.STT_LIVE_ENABLED:
        raise HTTPException(status_code=404, detail="Live transcription is disabled")
    mode = normalize_mode(payload.mode)
    if payload.recording_id:
        try:
            await _service(db).get_recording(payload.recording_id, current_user.id)
        except SpeechError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    try:
        session = await create_live_session(
            user_id=current_user.id,
            mode=mode,
            recording_id=payload.recording_id,
            organization_id=organization_id,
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
    current_user: User = Depends(get_websocket_user),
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
    if recording_id:
        try:
            await SpeechService(db).get_recording(str(recording_id), current_user.id)
        except SpeechError:
            await websocket.close(code=4403)
            return
    await websocket.accept()
    session = LiveSession(
        session_id=session_id,
        user_id=current_user.id,
        mode=str(payload.get("mode") or "dictation"),
        recording_id=str(recording_id) if recording_id else None,
        organization_id=payload.get("organization_id"),
    )
    deadline = time.monotonic() + settings.STT_LIVE_MAX_SESSION_SECONDS
    try:
        while True:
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
                if len(chunk) > settings.STT_LIVE_MAX_FRAME_BYTES:
                    await websocket.close(code=4409)
                    break
                if session.buffer_bytes + len(chunk) > settings.STT_LIVE_MAX_BUFFER_BYTES:
                    await websocket.close(code=4413)
                    break
                session.append(chunk)
                if session.should_flush():
                    await _send_live_result(websocket, session, final=False)
                continue
            control = _control_message(message.get("text"))
            if control is None:
                continue
            action = control.get("type")
            if action == "finalize":
                await _send_live_result(websocket, session, final=True)
                session.reset()
            elif action == "reset":
                session.reset()
                await websocket.send_text(event("session.reset", {"session_id": session_id}))
            elif action == "ping":
                await websocket.send_text(event("pong", {"session_id": session_id}))
    except WebSocketDisconnect:
        pass
    finally:
        await release_live_session(session_id, current_user.id)
        with suppress(RuntimeError):
            await websocket.close()


def _control_message(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


async def _send_live_result(websocket: WebSocket, session: LiveSession, *, final: bool) -> None:
    try:
        result = await transcribe_live(session, final=final)
    except SpeechError as exc:
        await websocket.send_text(event("error", {"status": exc.status_code, "message": str(exc)}))
        return
    payload = result.model_dump(mode="json")
    await websocket.send_text(event("transcript.final" if final else "transcript.partial", payload))
