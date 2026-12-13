"""Voice Inbox and note transformation API."""

from __future__ import annotations

from backend.core.db.dependencies import get_db
from backend.modules.identity.dependencies import (
    get_authorized_organization_id,
    get_current_principal,
)
from backend.modules.identity.public import Principal
from backend.modules.notes.schemas import (
    NoteActionsResponse,
    NoteClassifyResponse,
    NoteCreate,
    NoteDetail,
    NoteEnrichmentResponse,
    NoteListResponse,
    NoteResponse,
    NoteTransformRequest,
    NoteTransformResponse,
    NoteUpdate,
    RelatedNoteResponse,
)
from backend.modules.notes.service import NotesService
from backend.modules.speech.provider import SpeechError
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


def _service(db: AsyncSession) -> NotesService:
    return NotesService(db)


@router.get("", response_model=NoteListResponse)
async def list_notes(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
    category: str | None = Query(default=None, max_length=32),
    status: str | None = Query(default=None, max_length=16),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> NoteListResponse:
    items, total = await _service(db).list(
        current_user.id,
        limit=limit,
        offset=offset,
        category=category,
        status=status,
        organization_id=organization_id,
    )
    return NoteListResponse(items=items, total=total)


@router.get("/search", response_model=NoteListResponse)
async def search_notes(
    q: str = Query(min_length=1, max_length=200),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> NoteListResponse:
    items, total = await _service(db).list(
        current_user.id,
        limit=limit,
        offset=offset,
        query=q,
        organization_id=organization_id,
    )
    return NoteListResponse(items=items, total=total)


@router.post("", response_model=NoteResponse, status_code=201)
async def create_note(
    payload: NoteCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> NoteResponse:
    return await _service(db).create(
        user_id=current_user.id,
        organization_id=organization_id,
        payload=payload,
    )


@router.post("/from-transcript/{transcript_id}", response_model=NoteResponse, status_code=201)
async def create_note_from_transcript(
    transcript_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> NoteResponse:
    try:
        return await _service(db).create_from_transcript(
            transcript_id,
            user_id=current_user.id,
            organization_id=organization_id,
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{note_id}/enrich", response_model=NoteEnrichmentResponse)
async def enrich_note(
    note_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> NoteEnrichmentResponse:
    try:
        return await _service(db).enrich(note_id, current_user.id, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/{note_id}", response_model=NoteDetail)
async def get_note(
    note_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> NoteDetail:
    try:
        return await _service(db).get(note_id, current_user.id, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.patch("/{note_id}", response_model=NoteResponse)
async def update_note(
    note_id: str,
    payload: NoteUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> NoteResponse:
    try:
        return await _service(db).update(note_id, current_user.id, payload, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.delete("/{note_id}", status_code=204)
async def delete_note(
    note_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> None:
    try:
        await _service(db).delete(note_id, current_user.id, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{note_id}/transform", response_model=NoteTransformResponse)
async def transform_note(
    note_id: str,
    payload: NoteTransformRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> NoteTransformResponse:
    try:
        return await _service(db).transform(note_id, current_user.id, payload, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{note_id}/classify", response_model=NoteClassifyResponse)
async def classify_note(
    note_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> NoteClassifyResponse:
    try:
        return await _service(db).classify(note_id, current_user.id, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/{note_id}/related", response_model=list[RelatedNoteResponse])
async def related_notes(
    note_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
    limit: int = Query(default=5, ge=1, le=20),
) -> list[RelatedNoteResponse]:
    try:
        return await _service(db).related(
            note_id, current_user.id, limit=limit, organization_id=organization_id
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{note_id}/propose-actions", response_model=NoteActionsResponse)
async def propose_note_actions(
    note_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> NoteActionsResponse:
    try:
        actions = await _service(db).propose_actions(note_id, current_user.id, organization_id)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return NoteActionsResponse(note_id=note_id, actions=actions)
