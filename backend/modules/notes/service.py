"""Voice note capture, classification and transformation.

The first implementation uses deterministic heuristics so capture never fails
because an LLM is unavailable. Transformations remain versioned and never
overwrite the original transcript.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from backend.modules.ai.speech.provider import SpeechError
from backend.modules.notes.models import VoiceNote
from backend.modules.notes.repository import NotesRepository
from backend.modules.notes.schemas import (
    NoteClassifyResponse,
    NoteCreate,
    NoteDetail,
    NoteResponse,
    NoteTransformRequest,
    NoteTransformResponse,
    NoteUpdate,
    NoteVersionResponse,
    ProposedAction,
    RelatedNoteResponse,
)
from sqlalchemy.ext.asyncio import AsyncSession

_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "bug": ("bug", "crash", "error", "broken", "fail", "regression"),
    "task": ("todo", "task", "must", "need to", "deadline", "priority"),
    "project": ("project", "milestone", "scope", "roadmap", "architecture"),
    "reminder": ("remind", "remember", "later", "tomorrow", "follow up"),
    "research": ("research", "investigate", "explore", "hypothesis", "study"),
    "journal": ("today", "yesterday", "felt", "diary", "journal"),
    "meeting": ("meeting", "attendees", "agenda", "decision", "minutes"),
    "content": ("article", "post", "email", "newsletter", "blog"),
    "prompt": ("prompt", "instruction", "system message"),
}
_MIN_TOKEN_CHARS = 2
_STOPWORDS = frozenset(
    {"the", "a", "an", "and", "or", "to", "of", "in", "for", "on", "is", "it", "we", "i"}
)


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.lower())
        if len(token) > _MIN_TOKEN_CHARS and token not in _STOPWORDS
    }


def classify_text(text: str) -> tuple[str, float, list[str]]:
    lowered = text.lower()
    scores = {
        category: sum(1 for keyword in keywords if keyword in lowered)
        for category, keywords in _CATEGORY_KEYWORDS.items()
    }
    category, score = max(scores.items(), key=lambda item: item[1])
    tags = sorted(_tokens(text))[:8]
    if score == 0:
        return "idea", 0.3, tags
    confidence = min(0.95, 0.5 + 0.1 * score)
    return category, confidence, tags


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part.strip()]


def _clean(text: str) -> str:
    fillers = r"\b(um|uh|like|you know|sort of|kind of)\b[ ,]*"
    return re.sub(r"\s{2,}", " ", re.sub(fillers, "", text, flags=re.IGNORECASE)).strip()


def transform_text(text: str, style: str) -> str:
    sentences = _sentences(text)
    if style == "summary":
        return " ".join(sentences[:3]).strip() or text.strip()
    if style == "outline":
        return "\n".join(f"- {sentence}" for sentence in sentences) or "- (empty)"
    if style == "improved":
        return _clean(text)
    points = "\n".join(f"- {sentence}" for sentence in sentences[:10]) or "- (empty)"
    return (
        "## Objective\n"
        f"{sentences[0] if sentences else text.strip()}\n\n"
        "## Key points\n"
        f"{points}\n\n"
        "## Next steps\n"
        "- Review and confirm the captured idea.\n"
    )


class NotesService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repo = NotesRepository(db)

    async def create(
        self, *, user_id: str, organization_id: str | None, payload: NoteCreate
    ) -> NoteResponse:
        body = payload.body.strip()
        category = payload.category or classify_text(body)[0]
        title = payload.title or (body[:80].strip() or "Untitled note")
        note = await self.repo.create(
            user_id=user_id,
            organization_id=organization_id,
            project_id=payload.project_id,
            conversation_id=payload.conversation_id,
            recording_id=payload.recording_id,
            transcript_id=payload.transcript_id,
            title=title,
            body=body,
            category=category,
            tags_json=payload.tags,
            summary=transform_text(body, "summary") if body else None,
        )
        await self.repo.add_version(note, kind="original", content=body, created_by_user_id=user_id)
        await self.db.commit()
        return NoteResponse.model_validate(note)

    async def get(self, note_id: str, user_id: str) -> NoteDetail:
        note = await self._owned(note_id, user_id)
        versions = await self.repo.list_versions(note.id)
        return NoteDetail(
            **NoteResponse.model_validate(note).model_dump(),
            versions=[NoteVersionResponse.model_validate(v) for v in versions],
        )

    async def list(
        self,
        user_id: str,
        *,
        limit: int,
        offset: int,
        category: str | None = None,
        status: str | None = None,
        query: str | None = None,
    ) -> tuple[list[NoteResponse], int]:
        if query:
            notes, total = await self.repo.search(user_id, query, limit=limit, offset=offset)
        else:
            notes, total = await self.repo.list(
                user_id,
                limit=limit,
                offset=offset,
                category=category,
                status=status,
            )
        return [NoteResponse.model_validate(note) for note in notes], total

    async def update(self, note_id: str, user_id: str, payload: NoteUpdate) -> NoteResponse:
        note = await self._owned(note_id, user_id)
        data = payload.model_dump(exclude_unset=True)
        tags = data.pop("tags", None)
        if tags is not None:
            note.tags_json = tags
        for field, value in data.items():
            if value is not None:
                setattr(note, field, value)
        if payload.body is not None:
            await self.repo.add_version(
                note, kind="user_edit", content=payload.body, created_by_user_id=user_id
            )
        await self.db.commit()
        return NoteResponse.model_validate(note)

    async def delete(self, note_id: str, user_id: str) -> None:
        note = await self._owned(note_id, user_id)
        note.deleted_at = datetime.now(UTC)
        await self.db.commit()

    async def classify(self, note_id: str, user_id: str) -> NoteClassifyResponse:
        note = await self._owned(note_id, user_id)
        category, confidence, tags = classify_text(f"{note.title} {note.body}")
        note.category = category
        note.tags_json = sorted(set(note.tags_json or []) | set(tags))
        await self.db.commit()
        return NoteClassifyResponse(
            note_id=note.id,
            category=category,
            confidence=confidence,
            tags=note.tags_json,
        )

    async def transform(
        self, note_id: str, user_id: str, request: NoteTransformRequest
    ) -> NoteTransformResponse:
        note = await self._owned(note_id, user_id)
        content = transform_text(note.body, request.style)
        version = None
        if request.persist:
            version = await self.repo.add_version(
                note, kind=request.style, content=content, created_by_user_id=user_id
            )
            note.summary = transform_text(note.body, "summary")
            await self.db.commit()
        return NoteTransformResponse(
            note_id=note.id,
            version=NoteVersionResponse.model_validate(version) if version else None,
            content=content,
        )

    async def propose_actions(self, note_id: str, user_id: str) -> list[ProposedAction]:
        note = await self._owned(note_id, user_id)
        return self._actions_for(note)

    async def related(
        self, note_id: str, user_id: str, *, limit: int = 5
    ) -> list[RelatedNoteResponse]:
        note = await self._owned(note_id, user_id)
        others, _ = await self.repo.list(user_id, limit=100, offset=0)
        note_tags = set(note.tags_json or []) or _tokens(note.body)
        scored: list[tuple[float, VoiceNote, list[str]]] = []
        for other in others:
            if other.id == note.id:
                continue
            other_tags = set(other.tags_json or []) or _tokens(other.body)
            shared = sorted(note_tags & other_tags)
            if not shared:
                continue
            score = len(shared) / max(1, len(note_tags | other_tags))
            scored.append((score, other, shared))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            RelatedNoteResponse(
                note_id=other.id,
                title=other.title,
                category=other.category,
                score=round(score, 3),
                shared_tags=shared[:5],
            )
            for score, other, shared in scored[:limit]
        ]

    async def _owned(self, note_id: str, user_id: str) -> VoiceNote:
        note = await self.repo.get(note_id, user_id)
        if note is None:
            raise SpeechError(404, "Note not found")
        return note

    @staticmethod
    def _actions_for(note: VoiceNote) -> list[ProposedAction]:
        if note.category == "project":
            return [
                ProposedAction(
                    type="project.create",
                    title=note.title,
                    description=note.body[:2000],
                ),
                ProposedAction(
                    type="task.create",
                    title=f"Plan next step for {note.title}",
                    priority="medium",
                ),
            ]
        if note.category == "bug":
            return [
                ProposedAction(
                    type="task.create",
                    title=f"Investigate: {note.title}",
                    description=note.body[:2000],
                    priority="high",
                )
            ]
        if note.category in {"task", "reminder", "meeting"}:
            return [
                ProposedAction(
                    type="task.create",
                    title=note.title,
                    description=note.body[:2000],
                )
            ]
        return [
            ProposedAction(
                type="note.link",
                title=f"Link note: {note.title}",
                description="Attach this note to a project or conversation.",
            )
        ]
