"""Persistence for voice notes and their version history."""

from __future__ import annotations

from typing import Any

from backend.modules.notes.models import VoiceNote, VoiceNoteVersion
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession


class NotesRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, *, user_id: str, **values: Any) -> VoiceNote:
        note = VoiceNote(user_id=user_id, **values)
        self.db.add(note)
        await self.db.flush()
        return note

    async def get(
        self, note_id: str, user_id: str, *, organization_id: str | None = None
    ) -> VoiceNote | None:
        conditions = [
            VoiceNote.id == note_id,
            VoiceNote.user_id == user_id,
            VoiceNote.deleted_at.is_(None),
        ]
        conditions.append(
            VoiceNote.organization_id.is_(None)
            if organization_id is None
            else VoiceNote.organization_id == organization_id
        )
        result = await self.db.execute(select(VoiceNote).where(*conditions))
        return result.scalar_one_or_none()

    async def list(
        self,
        user_id: str,
        *,
        limit: int,
        offset: int,
        category: str | None = None,
        status: str | None = None,
        organization_id: str | None = None,
    ) -> tuple[list[VoiceNote], int]:
        conditions = [VoiceNote.user_id == user_id, VoiceNote.deleted_at.is_(None)]
        conditions.append(
            VoiceNote.organization_id.is_(None)
            if organization_id is None
            else VoiceNote.organization_id == organization_id
        )
        if category:
            conditions.append(VoiceNote.category == category)
        if status:
            conditions.append(VoiceNote.status == status)
        total = await self.db.scalar(select(func.count()).select_from(VoiceNote).where(*conditions))
        result = await self.db.execute(
            select(VoiceNote)
            .where(*conditions)
            .order_by(VoiceNote.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all()), int(total or 0)

    async def search(
        self,
        user_id: str,
        query: str,
        *,
        limit: int,
        offset: int,
        organization_id: str | None = None,
    ) -> tuple[list[VoiceNote], int]:
        pattern = f"%{query.strip()}%"
        conditions = [
            VoiceNote.user_id == user_id,
            VoiceNote.deleted_at.is_(None),
            or_(VoiceNote.title.ilike(pattern), VoiceNote.body.ilike(pattern)),
        ]
        conditions.append(
            VoiceNote.organization_id.is_(None)
            if organization_id is None
            else VoiceNote.organization_id == organization_id
        )
        total = await self.db.scalar(select(func.count()).select_from(VoiceNote).where(*conditions))
        result = await self.db.execute(
            select(VoiceNote)
            .where(*conditions)
            .order_by(VoiceNote.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all()), int(total or 0)

    async def next_version(self, note_id: str) -> int:
        value = await self.db.scalar(
            select(func.max(VoiceNoteVersion.version)).where(VoiceNoteVersion.note_id == note_id)
        )
        return int(value or 0) + 1

    async def add_version(
        self,
        note: VoiceNote,
        *,
        kind: str,
        content: str,
        created_by_user_id: str | None,
    ) -> VoiceNoteVersion:
        version = VoiceNoteVersion(
            note_id=note.id,
            version=await self.next_version(note.id),
            kind=kind,
            content=content,
            created_by_user_id=created_by_user_id,
        )
        self.db.add(version)
        await self.db.flush()
        return version

    async def list_versions(self, note_id: str) -> list[VoiceNoteVersion]:
        result = await self.db.execute(
            select(VoiceNoteVersion)
            .where(VoiceNoteVersion.note_id == note_id)
            .order_by(VoiceNoteVersion.version)
        )
        return list(result.scalars().all())
