from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import uuid4

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.ai.contracts import (
    AiHeartbeatEvent,
    AiProviderRequest,
    AiRunCompletedEvent,
    AiStreamEvent,
    AiTextDeltaEvent,
)
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.ai.models import AiConversation, AiConversationMessage, AiRun, AiTurnRequest
from backend.modules.ai.providers import BaseAiProvider
from backend.modules.ai.repository import AiRepository
from backend.modules.ai.routing import ModelRegistry, estimate_cost_micros
from backend.modules.identity.models import User
from backend.modules.speech.repository import SpeechRepository

AI_STREAM_PROTOCOL_VERSION = "1"
MAX_AI_STREAM_EVENT_BYTES = 64 * 1024


def sse_encode(event: BaseModel) -> str:
    payload = event.model_dump(mode="json")
    data = json.dumps(payload, separators=(",", ":"))
    return f"event: {payload['type']}\nid: {payload['sequence']}\ndata: {data}\n\n"


class AiStreamingService:
    def __init__(self, *, heartbeat_seconds: float | None = None) -> None:
        self.heartbeat_seconds = heartbeat_seconds or settings.AI_STREAM_HEARTBEAT_SECONDS

    async def stream(
        self,
        provider: BaseAiProvider,
        request: AiProviderRequest,
    ) -> AsyncIterator[AiStreamEvent]:
        completed = False
        async with aclosing(self._provider_events(provider, request)) as upstream:  # pyright: ignore[reportArgumentType]
            async for event in upstream:
                if completed:
                    raise AiProviderError(
                        "Provider sent events after terminal event",
                        kind=AiErrorKind.PROVIDER,
                        provider_key=provider.key,
                    )
                if event.type == "run.failed":
                    raise AiProviderError(
                        "Provider stream failed",
                        kind=AiErrorKind.PROVIDER,
                        provider_key=provider.key,
                    )
                if isinstance(event, AiRunCompletedEvent):
                    completed = True
                yield event
        if not completed:
            raise AiProviderError(
                "Provider stream ended without a successful terminal event",
                kind=AiErrorKind.PROVIDER,
                provider_key=provider.key,
            )

    async def _provider_events(
        self,
        provider: BaseAiProvider,
        request: AiProviderRequest,
    ) -> AsyncIterator[AiStreamEvent]:
        stream = provider.stream_contract(request).__aiter__()
        next_event = asyncio.ensure_future(stream.__anext__())
        heartbeat = asyncio.ensure_future(asyncio.sleep(self.heartbeat_seconds))
        output_characters = 0
        output_limit = (request.max_output_tokens or settings.AI_MAX_OUTPUT_TOKENS) * 8
        sequence = 0
        try:
            async with asyncio.timeout(
                request.timeout_seconds or settings.AI_REQUEST_TIMEOUT_SECONDS
            ):
                while True:
                    done, _ = await asyncio.wait(
                        {next_event, heartbeat},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if heartbeat in done:
                        sequence += 1
                        yield AiHeartbeatEvent(
                            run_id=request.metadata.get("run_id", request.provider_request_id),
                            sequence=sequence,
                        )
                        heartbeat = asyncio.ensure_future(asyncio.sleep(self.heartbeat_seconds))
                    if next_event in done:
                        try:
                            event = next_event.result()
                        except StopAsyncIteration:
                            break
                        sequence = max(sequence + 1, event.sequence)
                        normalized = event.model_copy(update={"sequence": sequence})
                        output_characters = self._check_event(
                            normalized,
                            provider=provider,
                            output_characters=output_characters,
                            output_limit=output_limit,
                        )
                        yield normalized
                        next_event = asyncio.ensure_future(stream.__anext__())
        except TimeoutError as exc:
            raise AiProviderError(
                "Provider stream timed out",
                kind=AiErrorKind.TIMEOUT,
                provider_key=provider.key,
                retryable=True,
            ) from exc
        finally:
            for task in (next_event, heartbeat):
                if not task.done():
                    task.cancel()
            await asyncio.gather(next_event, heartbeat, return_exceptions=True)
            close_stream = getattr(stream, "aclose", None)
            if close_stream is not None:
                await close_stream()

    @staticmethod
    def _check_event(
        event: AiStreamEvent,
        *,
        provider: BaseAiProvider,
        output_characters: int,
        output_limit: int,
    ) -> int:
        if len(sse_encode(event).encode("utf-8")) > MAX_AI_STREAM_EVENT_BYTES:
            raise AiProviderError(
                "Provider stream event exceeded the configured limit",
                kind=AiErrorKind.BUDGET_EXCEEDED,
                provider_key=provider.key,
            )
        if isinstance(event, AiTextDeltaEvent):
            output_characters += len(event.delta)
        elif isinstance(event, AiRunCompletedEvent):
            output_characters = max(output_characters, len(event.response.output_text))
        if output_characters > output_limit:
            raise AiProviderError(
                "Provider output exceeded the configured limit",
                kind=AiErrorKind.BUDGET_EXCEEDED,
                provider_key=provider.key,
            )
        return output_characters


def stream_event_payload(event: AiStreamEvent) -> dict[str, Any]:
    return event.model_dump(mode="json")


class AiStreamService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = AiRepository(db)

    async def admit_turn(
        self,
        *,
        user_id: str,
        scope_key: str,
        client_request_id: str | None,
        request_hash: str,
    ) -> tuple[AiTurnRequest | None, bool, bool]:
        """Claim a turn once per actor/scope/request id.

        Returns (row, created, hash_mismatch).
        """
        if not client_request_id:
            return None, False, False
        inserted = await self.db.execute(
            insert(AiTurnRequest)
            .values(
                id=str(uuid4()),
                actor_id=user_id,
                scope_key=scope_key,
                client_request_id=client_request_id,
                request_hash=request_hash,
                status="running",
                created_at=datetime.now(UTC),
            )
            .on_conflict_do_nothing(index_elements=["actor_id", "scope_key", "client_request_id"])
            .returning(AiTurnRequest.id)
        )
        created = inserted.scalar_one_or_none() is not None
        await self.db.commit()
        row = await self.db.scalar(
            select(AiTurnRequest).where(
                AiTurnRequest.actor_id == user_id,
                AiTurnRequest.scope_key == scope_key,
                AiTurnRequest.client_request_id == client_request_id,
            )
        )
        if row is not None and row.request_hash != request_hash:
            return row, created, True
        return row, created, False

    async def attach_turn_run(self, turn_id: str, *, run_id: str, conversation_id: str) -> None:
        turn = await self.db.get(AiTurnRequest, turn_id)
        if turn is not None:
            turn.run_id = run_id
            turn.conversation_id = conversation_id
            turn.status = "streaming"
            await self.db.commit()

    async def ensure_conversation(
        self, user: User, conversation_id: str | None, *, title: str | None = None
    ) -> AiConversation:
        if conversation_id:
            conversation = await self.repo.get_conversation_for_user(user.id, conversation_id)
            if conversation is None:
                raise AiProviderError(
                    "Conversation not found",
                    kind=AiErrorKind.INVALID_REQUEST,
                    provider_key="conversation",
                )
            return conversation
        conversation = await self.repo.create_conversation(
            user_id=user.id,
            tenant_id=user.id,
            title=(title or "AI chat")[:255],
            metadata_json={},
        )
        await self.db.commit()
        return conversation

    async def validate_voice_sources(self, user_id: str, history: list) -> None:
        seen: set[tuple[str, str]] = set()
        for message in history:
            sources = list(getattr(message, "voice_sources", []) or [])
            singular = getattr(message, "voice_source", None)
            if singular is not None:
                sources.append(singular)
            for source in sources:
                key = (source.recording_id, source.transcript_id)
                if key in seen:
                    continue
                await self.validate_voice_source(user_id, *key)
                seen.add(key)

    async def validate_voice_source(
        self, user_id: str, recording_id: str, transcript_id: str
    ) -> None:
        transcript = await SpeechRepository(self.db).get_transcript_for_user(transcript_id, user_id)
        if transcript is None or transcript.recording_id != recording_id:
            raise AiProviderError(
                "Voice source does not belong to the conversation owner",
                kind=AiErrorKind.INVALID_REQUEST,
                provider_key="conversation",
            )

    async def persist_message(
        self,
        *,
        conversation_id: str,
        user_id: str,
        role: str,
        content: str,
        run_id: str | None = None,
        voice_source: dict | None = None,
        voice_sources: list[dict] | None = None,
        sources: list[dict] | None = None,
    ) -> AiConversationMessage:
        # Serialize sequence allocation per conversation.
        await self.db.execute(
            select(AiConversation).where(AiConversation.id == conversation_id).with_for_update()
        )
        sequence = int(
            await self.db.scalar(
                select(func.coalesce(func.max(AiConversationMessage.sequence), -1) + 1).where(
                    AiConversationMessage.conversation_id == conversation_id
                )
            )
            or 0
        )
        parts = [{"type": "text", "text": content}]
        voice_parts = voice_sources or ([voice_source] if voice_source else [])
        parts.extend([{"type": "voice_source", **source} for source in voice_parts])
        if sources:
            parts.extend([{"type": "citation", **source} for source in sources])
        message = await self.repo.create_message(
            conversation_id=conversation_id,
            run_id=run_id,
            user_id=user_id,
            role=role,
            sequence=sequence,
            content_json=parts,
            redacted=False,
        )
        for index, part in enumerate(parts):
            await self.repo.create_message_part(
                message_id=message.id,
                part_type=str(part["type"]),
                content_json=part,
                sequence=index,
            )
        await self.db.commit()
        return message

    async def list_messages(
        self, *, user_id: str, conversation_id: str, limit: int = 100
    ) -> list[AiConversationMessage]:
        conversation = await self.repo.get_conversation_for_user(user_id, conversation_id)
        if conversation is None:
            raise AiProviderError(
                "Conversation not found",
                kind=AiErrorKind.INVALID_REQUEST,
                provider_key="conversation",
            )
        result = await self.db.execute(
            select(AiConversationMessage)
            .where(AiConversationMessage.conversation_id == conversation_id)
            .order_by(AiConversationMessage.sequence.desc())
            .limit(limit)
        )
        return list(reversed(result.scalars().all()))

    async def create_run(
        self,
        user: User,
        *,
        provider_key: str,
        model_name: str,
        response_format: str,
        system_prompt: str,
        user_prompt: str,
        input_source: str = "text",
    ) -> AiRun:
        run = await self.repo.create_run(
            user_id=user.id,
            tenant_id=user.id,
            provider_key=provider_key,
            model_name=model_name,
            status="running",
            response_format=response_format,
            variables_json={},
            retrieved_chunk_ids_json=[],
            input_messages_json=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            input_hash=sha256(user_prompt.encode()).hexdigest(),
            routing_policy_json={
                "source": "stream",
                "deterministic": True,
                "input_source": input_source,
            },
            review_status="not_requested",
        )
        await self.db.commit()
        return run

    async def _persist_assistant_in_session(
        self,
        db: AsyncSession,
        *,
        conversation_id: str,
        user_id: str,
        run_id: str,
        output_text: str,
        sources: list[dict] | None,
    ) -> None:
        await db.execute(
            select(AiConversation).where(AiConversation.id == conversation_id).with_for_update()
        )
        sequence = int(
            await db.scalar(
                select(func.coalesce(func.max(AiConversationMessage.sequence), -1) + 1).where(
                    AiConversationMessage.conversation_id == conversation_id
                )
            )
            or 0
        )
        parts = [{"type": "text", "text": output_text}]
        if sources:
            parts.extend([{"type": "citation", **source} for source in sources])
        repo = AiRepository(db)
        message = await repo.create_message(
            conversation_id=conversation_id,
            run_id=run_id,
            user_id=user_id,
            role="assistant",
            sequence=sequence,
            content_json=parts,
            redacted=False,
        )
        for index, part in enumerate(parts):
            await repo.create_message_part(
                message_id=message.id,
                part_type=str(part["type"]),
                content_json=part,
                sequence=index,
            )

    async def complete_run(
        self,
        run: AiRun,
        *,
        output_text: str,
        input_tokens: int,
        output_tokens: int,
        provider_request_id: str | None,
        status: str = "completed",
        error_message: str | None = None,
        conversation_id: str | None = None,
        sources: list[dict] | None = None,
        persist_assistant: bool = True,
    ) -> None:
        from sqlalchemy import select  # noqa: PLC0415

        from backend.core.db.session import SessionLocal  # noqa: PLC0415 - independent finalization

        run_id = run.id
        async with SessionLocal() as db:
            persisted = await db.scalar(select(AiRun).where(AiRun.id == run_id).with_for_update())
            if persisted is None or persisted.status != "running":
                return
            run = persisted
            repo = AiRepository(db)
            run.status = status
            run.output_text = output_text
            run.input_tokens = input_tokens
            run.output_tokens = output_tokens
            run.total_tokens = input_tokens + output_tokens
            run.provider_request_id = provider_request_id
            run.error_message = error_message
            run.completed_at = datetime.now(UTC)
            if (
                persist_assistant
                and status == "completed"
                and conversation_id
                and output_text.strip()
            ):
                await self._persist_assistant_in_session(
                    db,
                    conversation_id=conversation_id,
                    user_id=run.user_id,
                    run_id=run.id,
                    output_text=output_text,
                    sources=sources,
                )
            try:
                spec = ModelRegistry().get(run.provider_key, run.model_name)
                run.estimated_cost_micros = estimate_cost_micros(
                    spec, input_tokens=input_tokens, output_tokens=output_tokens
                )
            except Exception:
                run.estimated_cost_micros = 0
            await repo.create_usage_record(
                run_id=run.id,
                user_id=run.user_id,
                tenant_id=run.tenant_id,
                provider_key=run.provider_key,
                model_name=run.model_name,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_micros=run.estimated_cost_micros,
            )
            await db.commit()
