"""Persistent speech API.

The legacy ``/ai/audio/transcriptions`` endpoint remains available; this module
adds recording lifecycle, transcript versioning and job-backed transcription.
"""

from __future__ import annotations

import json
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
from backend.modules.ai.dependencies import enforce_speech_rate_limit
from backend.modules.ai.speech.provider import SpeechError
from backend.modules.ai.speech.schemas import TranscriptionResponse
from backend.modules.identity.dependencies import (
    get_authorized_organization_id,
    get_current_user,
    get_websocket_user,
)
from backend.modules.identity.models import User
from backend.modules.speech.config import mode_limits, normalize_mode
from backend.modules.speech.schemas import (
    FinalizeResponse,
    RecordingAudioResponse,
    RecordingCreate,
    RecordingDetail,
    RecordingListResponse,
    RecordingResponse,
    SegmentUploadResponse,
    TranscriptPatch,
    TranscriptResponse,
)
from backend.modules.speech.service import SpeechService
from backend.modules.speech.streaming import (
    LiveSession,
    event,
    should_flush,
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
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return RecordingListResponse(items=items, total=total)


@router.get("/recordings/{recording_id}", response_model=RecordingDetail)
async def get_recording(
    recording_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RecordingDetail:
    try:
        return await _service(db).get_recording(recording_id, current_user.id)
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
) -> SegmentUploadResponse:
    limit = max(
        mode_limits("dictation").max_audio_bytes,
        mode_limits("meeting").max_audio_bytes,
    )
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


@router.post("/recordings/{recording_id}/finalize", response_model=FinalizeResponse)
async def finalize_recording(
    recording_id: str,
    idempotency_key: IdempotencyKey = None,
    transcribe: bool = Query(default=True),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FinalizeResponse:
    try:
        return await _service(db).finalize(
            recording_id=recording_id,
            user_id=current_user.id,
            idempotency_key=idempotency_key,
            transcribe=transcribe,
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/recordings/{recording_id}/audio", response_model=RecordingAudioResponse)
async def get_recording_audio(
    recording_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RecordingAudioResponse:
    try:
        url, expires_in = await _service(db).audio_url(recording_id, current_user.id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return RecordingAudioResponse(recording_id=recording_id, url=url, expires_in=expires_in)


@router.delete("/recordings/{recording_id}", status_code=204)
async def delete_recording(
    recording_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    try:
        await _service(db).delete_recording(recording_id, current_user.id)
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
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        await file.close()
    return result


@router.get("/transcripts/{transcript_id}", response_model=TranscriptResponse)
async def get_transcript(
    transcript_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TranscriptResponse:
    try:
        return await _service(db).get_transcript(transcript_id, current_user.id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.patch("/transcripts/{transcript_id}", response_model=TranscriptResponse)
async def update_transcript(
    transcript_id: str,
    payload: TranscriptPatch,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TranscriptResponse:
    try:
        return await _service(db).update_transcript(
            transcript_id,
            current_user.id,
            text=payload.text,
            language=payload.language,
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/transcripts/{transcript_id}/reprocess", response_model=TranscriptResponse)
async def reprocess_transcript(
    transcript_id: str,
    idempotency_key: IdempotencyKey = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TranscriptResponse:
    del idempotency_key  # reprocess intentionally creates a new transcript version
    try:
        return await _service(db).reprocess(transcript_id, current_user.id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.websocket("/live/{session_id}")
async def live_transcription(
    websocket: WebSocket,
    session_id: str,
    current_user: User = Depends(get_websocket_user),
) -> None:
    await websocket.accept()
    session = LiveSession(session_id=session_id, user_id=current_user.id)
    last_flush = 0
    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            chunk = message.get("bytes")
            if chunk:
                session.append(chunk)
                if should_flush(len(session.audio) - last_flush):
                    last_flush = len(session.audio)
                    await _send_live_result(websocket, session, final=False)
                continue
            control = _control_message(message.get("text"))
            if control is None:
                continue
            action = control.get("type")
            if action == "finalize":
                await _send_live_result(websocket, session, final=True)
                session.reset()
                last_flush = 0
            elif action == "reset":
                session.reset()
                last_flush = 0
                await websocket.send_text(event("session.reset", {"session_id": session_id}))
            elif action == "ping":
                await websocket.send_text(event("pong", {"session_id": session_id}))
    except WebSocketDisconnect:
        pass
    finally:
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
