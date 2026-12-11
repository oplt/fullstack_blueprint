"""Notes tools: authorized search/read and approval-gated writes."""

from __future__ import annotations

from backend.core.config import settings
from backend.core.db.session import SessionLocal
from backend.modules.agents.contracts import (
    ApprovalRequirement,
    ToolAuditPolicy,
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolSideEffect,
    TypedToolRegistry,
)
from backend.modules.notes.schemas import NoteCategory, NoteCreate, NoteUpdate
from backend.modules.notes.service import NotesService
from pydantic import BaseModel, Field


class NotesSearchInput(BaseModel):
    query: str = Field(min_length=2, max_length=200)
    limit: int = Field(default=10, ge=1, le=20)


class NotesGetInput(BaseModel):
    note_id: str = Field(min_length=1, max_length=64)


class NotesCreateInput(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    body: str = Field(min_length=1, max_length=200_000)
    category: NoteCategory | None = None
    project_id: str | None = Field(default=None, max_length=128)
    tags: list[str] = Field(default_factory=list, max_length=32)


class NotesUpdateInput(BaseModel):
    note_id: str = Field(min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=255)
    body: str | None = Field(default=None, max_length=200_000)
    category: NoteCategory | None = None
    project_id: str | None = Field(default=None, max_length=128)
    tags: list[str] | None = Field(default=None, max_length=32)
    status: str | None = Field(default=None, pattern=r"^(active|archived)$")


class NotesListOutput(BaseModel):
    notes: list[dict] = Field(default_factory=list)
    total: int = 0


class NoteOutput(BaseModel):
    note: dict
    truncated: bool = False


_MAX_SEARCH_BODY_CHARS = 500
_MAX_NOTE_BODY_CHARS = 8_000


def _bounded_note(note, *, max_body: int = _MAX_SEARCH_BODY_CHARS) -> tuple[dict, bool]:
    payload = note.model_dump(mode="json")
    body = payload.get("body") or ""
    truncated = len(body) > max_body
    payload["body"] = body[:max_body]
    return payload, truncated


def _require_notes() -> None:
    if not settings.NOTES_ENABLED:
        raise ToolExecutionDenied("Notes are disabled")


async def search_notes(payload: NotesSearchInput, context: ToolExecutionContext):
    _require_notes()
    async with SessionLocal() as db:
        try:
            notes, total = await NotesService(db).list(
                context.user_id,
                limit=payload.limit,
                offset=0,
                query=payload.query,
                organization_id=context.organization_id,
            )
        except Exception as exc:
            raise ToolExecutionDenied("Notes are temporarily unavailable") from exc
    return NotesListOutput(notes=[_bounded_note(note)[0] for note in notes], total=total)


async def get_note(payload: NotesGetInput, context: ToolExecutionContext):
    _require_notes()
    async with SessionLocal() as db:
        try:
            note = await NotesService(db).get(
                payload.note_id, context.user_id, organization_id=context.organization_id
            )
        except Exception as exc:
            raise ToolExecutionDenied("Note not found or inaccessible") from exc
    note_payload, truncated = _bounded_note(note, max_body=_MAX_NOTE_BODY_CHARS)
    return NoteOutput(note=note_payload, truncated=truncated)


async def _write_service(context: ToolExecutionContext):
    if context.db is not None:
        return context.db, False
    return SessionLocal(), True


async def create_note(payload: NotesCreateInput, context: ToolExecutionContext):
    _require_notes()
    db, owns_session = await _write_service(context)
    try:
        note = await NotesService(db).create(
            user_id=context.user_id,
            organization_id=context.organization_id,
            payload=NoteCreate.model_validate(payload.model_dump()),
            commit=owns_session,
        )
        note_payload, truncated = _bounded_note(note, max_body=_MAX_NOTE_BODY_CHARS)
        return NoteOutput(note=note_payload, truncated=truncated)
    finally:
        if owns_session:
            await db.close()


async def update_note(payload: NotesUpdateInput, context: ToolExecutionContext):
    _require_notes()
    db, owns_session = await _write_service(context)
    try:
        changes = payload.model_dump(
            exclude_unset=True,
            exclude={"note_id"},
        )
        note = await NotesService(db).update(
            payload.note_id,
            context.user_id,
            NoteUpdate.model_validate(changes),
            organization_id=context.organization_id,
            commit=owns_session,
        )
        note_payload, truncated = _bounded_note(note, max_body=_MAX_NOTE_BODY_CHARS)
        return NoteOutput(note=note_payload, truncated=truncated)
    finally:
        if owns_session:
            await db.close()


def register_note_tools(registry: TypedToolRegistry) -> None:
    if not settings.NOTES_ENABLED:
        return
    read = frozenset({"ai.tool.read"})
    write = frozenset({"ai.tool.write"})
    registry.register(
        ToolDefinition(
            identifier="notes.search",
            description="Search the user's authorized notes by text.",
            required_permissions=read,
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=NotesSearchInput,
        output_model=NotesListOutput,
        handler=search_notes,
    )
    registry.register(
        ToolDefinition(
            identifier="notes.get",
            description="Read one authorized note and its current content.",
            required_permissions=read,
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=NotesGetInput,
        output_model=NoteOutput,
        handler=get_note,
    )
    registry.register(
        ToolDefinition(
            identifier="notes.create",
            description="Create a note. Requires approval before writing.",
            required_permissions=write,
            side_effect=ToolSideEffect.DATA_MODIFYING,
            approval_requirement=ApprovalRequirement.ALWAYS,
            audit_policy=ToolAuditPolicy.FULL,
            idempotent=False,
        ),
        input_model=NotesCreateInput,
        output_model=NoteOutput,
        handler=create_note,
    )
    registry.register(
        ToolDefinition(
            identifier="notes.update",
            description="Update a note. Requires approval before writing.",
            required_permissions=write,
            side_effect=ToolSideEffect.DATA_MODIFYING,
            approval_requirement=ApprovalRequirement.ALWAYS,
            audit_policy=ToolAuditPolicy.FULL,
            idempotent=False,
        ),
        input_model=NotesUpdateInput,
        output_model=NoteOutput,
        handler=update_note,
    )
