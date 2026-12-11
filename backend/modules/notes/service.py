"""Voice note capture, classification and transformation.

The first implementation uses deterministic heuristics so capture never fails
because an LLM is unavailable. Transformations remain versioned and never
overwrite the original transcript.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Literal

from backend.core.config import settings
from backend.core.processing_policy import (
    allows_cloud_text,
    recording_policy,
    strictest,
    use_policy,
)
from backend.modules.ai.contracts import AiMessage, AiMessageRole, AiProviderRequest, AiTaskType
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.repository import AiRepository
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.notes.models import VoiceNote
from backend.modules.notes.repository import NotesRepository
from backend.modules.notes.schemas import (
    NoteClassifyResponse,
    NoteCreate,
    NoteDetail,
    NoteEnrichmentResponse,
    NoteResponse,
    NoteTransformRequest,
    NoteTransformResponse,
    NoteUpdate,
    NoteVersionResponse,
    ProposedAction,
    RelatedNoteResponse,
)
from backend.modules.projects.errors import ProjectError
from backend.modules.projects.service import ProjectsService
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.repository import SpeechRepository
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)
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
        for token in re.findall(r"[^\W_]+", text.lower(), re.UNICODE)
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


class _NoteEnrichment(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    summary: str = Field(min_length=1, max_length=2000)
    category: str = Field(min_length=1, max_length=32)
    tags: list[str] = Field(default_factory=list, max_length=16)
    key_points: list[str] = Field(default_factory=list, max_length=12)
    improved_text: str = Field(min_length=1, max_length=200_000)
    suggested_actions: list[str] = Field(default_factory=list, max_length=12)


class NotesService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repo = NotesRepository(db)
        self.speech = SpeechRepository(db)
        self.projects = ProjectsService(db)
        self.ai = AiRepository(db)

    async def create(
        self,
        *,
        user_id: str,
        organization_id: str | None,
        payload: NoteCreate,
        commit: bool = True,
    ) -> NoteResponse:
        body = payload.body.strip()
        recording_id = await self._validate_links(
            user_id=user_id,
            organization_id=organization_id,
            recording_id=payload.recording_id,
            transcript_id=payload.transcript_id,
            conversation_id=payload.conversation_id,
            project_id=payload.project_id,
        )
        category = payload.category or classify_text(body)[0]
        title = payload.title or (body[:80].strip() or "Untitled note")
        note = await self.repo.create(
            user_id=user_id,
            organization_id=organization_id,
            project_id=payload.project_id,
            conversation_id=payload.conversation_id,
            recording_id=recording_id,
            transcript_id=payload.transcript_id,
            title=title,
            body=body,
            category=category,
            tags_json=payload.tags,
            summary=transform_text(body, "summary") if body else None,
        )
        await self.repo.add_version(note, kind="original", content=body, created_by_user_id=user_id)
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        return NoteResponse.model_validate(note)

    async def get(
        self, note_id: str, user_id: str, organization_id: str | None = None
    ) -> NoteDetail:
        note = await self._owned(note_id, user_id, organization_id)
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
        organization_id: str | None = None,
    ) -> tuple[list[NoteResponse], int]:
        if query:
            notes, total = await self.repo.search(
                user_id,
                query,
                limit=limit,
                offset=offset,
                organization_id=organization_id,
            )
        else:
            notes, total = await self.repo.list(
                user_id,
                limit=limit,
                offset=offset,
                category=category,
                status=status,
                organization_id=organization_id,
            )
        return [NoteResponse.model_validate(note) for note in notes], total

    async def update(
        self,
        note_id: str,
        user_id: str,
        payload: NoteUpdate,
        organization_id: str | None = None,
        *,
        commit: bool = True,
    ) -> NoteResponse:
        note = await self._owned(note_id, user_id, organization_id)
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
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        return NoteResponse.model_validate(note)

    async def delete(self, note_id: str, user_id: str, organization_id: str | None = None) -> None:
        note = await self._owned(note_id, user_id, organization_id)
        note.deleted_at = datetime.now(UTC)
        await self.db.commit()

    async def classify(
        self, note_id: str, user_id: str, organization_id: str | None = None
    ) -> NoteClassifyResponse:
        note = await self._owned(note_id, user_id, organization_id)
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
        self,
        note_id: str,
        user_id: str,
        request: NoteTransformRequest,
        organization_id: str | None = None,
    ) -> NoteTransformResponse:
        note = await self._owned(note_id, user_id, organization_id)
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

    async def propose_actions(
        self, note_id: str, user_id: str, organization_id: str | None = None
    ) -> list[ProposedAction]:
        note = await self._owned(note_id, user_id, organization_id)
        return self._actions_for(note)

    async def related(
        self,
        note_id: str,
        user_id: str,
        *,
        limit: int = 5,
        organization_id: str | None = None,
    ) -> list[RelatedNoteResponse]:
        note = await self._owned(note_id, user_id, organization_id)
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

    async def create_from_transcript(
        self,
        transcript_id: str,
        *,
        user_id: str,
        organization_id: str | None = None,
        title: str | None = None,
    ) -> NoteResponse:
        transcript = await self.speech.get_transcript_for_user(
            transcript_id, user_id, organization_id=organization_id
        )
        if transcript is None:
            raise SpeechError(404, "Transcript not found")
        recording = await self.speech.get_recording(
            transcript.recording_id, user_id, organization_id=organization_id
        )
        if recording is None:
            raise SpeechError(404, "Recording not found")
        payload = NoteCreate(
            title=title or transcript.text[:80].strip() or "Voice note",
            body=transcript.text,
            recording_id=recording.id,
            transcript_id=transcript.id,
            conversation_id=recording.conversation_id,
            project_id=recording.project_id,
        )
        return await self.create(user_id=user_id, organization_id=organization_id, payload=payload)

    async def enrich(
        self,
        note_id: str,
        user_id: str,
        organization_id: str | None = None,
    ) -> NoteEnrichmentResponse:
        note = await self._owned(note_id, user_id, organization_id)
        policy = await resolve_for_organization(self.db, note.organization_id)
        if note.recording_id:
            recording = await self.speech.get_recording(
                note.recording_id, user_id, organization_id=organization_id
            )
            if recording is not None:
                policy = strictest(policy, recording_policy(recording))
        enrichment, source = await self._llm_enrich(note, policy)
        note.title = enrichment.title
        note.summary = enrichment.summary
        note.category = enrichment.category if enrichment.category in _CATEGORY_KEYWORDS else "idea"
        note.tags_json = sorted(set(note.tags_json or []) | set(enrichment.tags))
        await self.repo.add_version(
            note,
            kind="ai_enriched",
            content=enrichment.improved_text,
            created_by_user_id=user_id,
        )
        await self.db.commit()
        return NoteEnrichmentResponse(
            note_id=note.id,
            source=source,
            **enrichment.model_dump(),
        )

    async def _llm_enrich(
        self, note: VoiceNote, policy
    ) -> tuple[_NoteEnrichment, Literal["llm", "fallback"]]:
        fallback = _NoteEnrichment(
            title=note.title or note.body[:80] or "Untitled note",
            summary=transform_text(note.body, "summary") or note.body[:500],
            category=note.category
            if note.category in _CATEGORY_KEYWORDS
            else classify_text(note.body)[0],
            tags=sorted(set(note.tags_json or []) | set(_tokens(note.body)))[:8],
            key_points=_sentences(note.body)[:6] or [note.body[:200]],
            improved_text=transform_text(note.body, "improved") or note.body,
            suggested_actions=[],
        )
        if not settings.AI_ENABLED or not allows_cloud_text(policy):
            return fallback, "fallback"
        try:
            gateway = AiModelGateway()
            provider, _spec, model = gateway.select(AiTaskType.STRUCTURED)
            with use_policy(policy):
                response = await gateway.generate(
                    AiProviderRequest(
                        model=model,
                        messages=[
                            AiMessage(
                                role=AiMessageRole.SYSTEM,
                                content=(
                                    "Enrich a voice note. Return JSON only. Never invent facts, "
                                    "people, dates or tasks that are not present in the note."
                                ),
                            ),
                            AiMessage(
                                role=AiMessageRole.USER,
                                content=note.body[:12000],
                            ),
                        ],
                        response_format="json",
                        structured_schema=_NoteEnrichment.model_json_schema(),
                        max_output_tokens=1200,
                        metadata={"provider_key": provider.key},
                    )
                )
            raw = response.output_json or json.loads(response.output_text)
            return _NoteEnrichment.model_validate(raw), "llm"
        except Exception:
            logger.warning("Note enrichment fell back to deterministic mode")
            return fallback, "fallback"

    async def _validate_links(
        self,
        *,
        user_id: str,
        organization_id: str | None,
        recording_id: str | None,
        transcript_id: str | None,
        conversation_id: str | None,
        project_id: str | None,
    ) -> str | None:
        if recording_id:
            recording = await self.speech.get_recording(
                recording_id, user_id, organization_id=organization_id
            )
            if recording is None:
                raise SpeechError(404, "Recording not found")
            if (
                organization_id
                and recording.organization_id
                and recording.organization_id != organization_id
            ):
                raise SpeechError(403, "Recording belongs to another organization")
        if transcript_id:
            transcript = await self.speech.get_transcript_for_user(
                transcript_id, user_id, organization_id=organization_id
            )
            if transcript is None:
                raise SpeechError(404, "Transcript not found")
            if recording_id and transcript.recording_id != recording_id:
                raise SpeechError(422, "Transcript does not belong to the recording")
            recording_id = recording_id or transcript.recording_id
            recording = await self.speech.get_recording(
                recording_id, user_id, organization_id=organization_id
            )
            if recording is None:
                raise SpeechError(404, "Recording not found")
            if (
                organization_id
                and recording.organization_id
                and recording.organization_id != organization_id
            ):
                raise SpeechError(403, "Recording belongs to another organization")
        if conversation_id and not await self.ai.get_conversation_for_user(
            user_id, conversation_id
        ):
            raise SpeechError(404, "Conversation not found")
        if project_id:
            try:
                await self.projects.get_project(user_id, project_id)
            except ProjectError as exc:
                raise SpeechError(404, "Project not found") from exc
        return recording_id

    async def _owned(
        self, note_id: str, user_id: str, organization_id: str | None = None
    ) -> VoiceNote:
        note = await self.repo.get(note_id, user_id, organization_id=organization_id)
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
