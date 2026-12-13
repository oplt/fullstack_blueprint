from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import uuid4

from pydantic import BaseModel
from sqlalchemy import func, select, update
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
from backend.modules.identity.public import Principal
from backend.modules.speech.public import SpeechAccess

AI_STREAM_PROTOCOL_VERSION = "1"
MAX_AI_STREAM_EVENT_BYTES = 64 * 1024
logger = logging.getLogger(__name__)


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
        commit: bool = True,
    ) -> tuple[AiTurnRequest | None, bool, bool]:
        """Claim a turn once per actor/scope/request id.

        Returns (row, created, hash_mismatch). The caller can keep the claim in
        its own transaction so admission, run, message and conversation commit
        atomically, or roll back a turn that never started.
        """
        if not client_request_id:
            return None, False, False
        now = datetime.now(UTC)
        lease_expires_at = now + timedelta(seconds=settings.AI_TURN_LEASE_SECONDS)
        inserted = await self.db.execute(
            insert(AiTurnRequest)
            .values(
                id=str(uuid4()),
                actor_id=user_id,
                scope_key=scope_key,
                client_request_id=client_request_id,
                request_hash=request_hash,
                status="admitted",
                created_at=now,
                updated_at=now,
                lease_expires_at=lease_expires_at,
            )
            .on_conflict_do_nothing(index_elements=["actor_id", "scope_key", "client_request_id"])
            .returning(AiTurnRequest.id)
        )
        created = inserted.scalar_one_or_none() is not None
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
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

    async def commit(self) -> None:
        await self.db.commit()

    async def rollback(self) -> None:
        await self.db.rollback()

    async def get_run(self, run_id: str) -> AiRun | None:
        return await self.db.get(AiRun, run_id)

    async def replay_sources(self, run_id: str) -> list[dict]:
        sources: list[dict] = []
        for message in await self.repo.list_messages_for_run(run_id):
            if message.role != "assistant" or not isinstance(message.content_json, list):
                continue
            sources.extend(
                {key: value for key, value in part.items() if key != "type"}
                for part in message.content_json
                if isinstance(part, dict) and part.get("type") == "citation"
            )
        return sources

    async def pending_approval(self, run_id: str):
        from backend.modules.agents.workflow import _state_from_json  # noqa: PLC0415
        from backend.modules.ai.run_checkpoints import assistant_workflow_key  # noqa: PLC0415

        workflow = await self.repo.get_workflow_by_idempotency_key(assistant_workflow_key(run_id))
        if workflow is None:
            return None, {}
        state = _state_from_json(dict(workflow.state_json))
        return state.approval, dict((state.pending_tool_call or {}).get("arguments") or {})

    async def pending_approval_for_conversation(
        self,
        *,
        user_id: str,
        conversation_id: str,
        scope_metadata: dict[str, Any] | None = None,
    ) -> dict[str, str] | None:
        conversation = await self.repo.get_conversation_for_user(user_id, conversation_id)
        if conversation is None:
            raise AiProviderError(
                "Conversation not found",
                kind=AiErrorKind.INVALID_REQUEST,
                provider_key="conversation",
            )
        self._validate_conversation_scope(conversation, scope_metadata)
        run_id = await self.db.scalar(
            select(AiConversationMessage.run_id)
            .where(
                AiConversationMessage.conversation_id == conversation_id,
                AiConversationMessage.run_id.is_not(None),
            )
            .order_by(AiConversationMessage.sequence.desc())
            .limit(1)
        )
        if not run_id:
            return None
        run = await self.db.get(AiRun, run_id)
        if run is None or run.status != "awaiting_approval":
            return None
        approval, _parameters = await self.pending_approval(run.id)
        if approval is None or not approval.approval_id:
            return None
        return {"run_id": run.id, "approval_id": approval.approval_id}

    async def get_turn(
        self, *, user_id: str, scope_key: str, client_request_id: str
    ) -> AiTurnRequest | None:
        return await self.db.scalar(
            select(AiTurnRequest).where(
                AiTurnRequest.actor_id == user_id,
                AiTurnRequest.scope_key == scope_key,
                AiTurnRequest.client_request_id == client_request_id,
            )
        )

    async def fail_turn(self, turn_id: str, *, error_code: str, status: str = "failed") -> None:
        now = datetime.now(UTC)
        await self.db.execute(
            update(AiTurnRequest)
            .where(AiTurnRequest.id == turn_id)
            .values(
                status=status,
                error_code=error_code,
                updated_at=now,
                lease_expires_at=None,
            )
        )
        await self.db.commit()

    async def expire_stale_turn(self, turn: AiTurnRequest) -> bool:
        """Fail a turn whose owner stopped updating its lease.

        Only an expired lease is recovered; an active in-flight turn is never
        replayed or marked terminally failed by a concurrent duplicate.
        """

        if turn.status in {"completed", "awaiting_approval", "failed", "cancelled"}:
            return False
        now = datetime.now(UTC)
        if turn.lease_expires_at is not None and turn.lease_expires_at > now:
            return False
        if turn.lease_expires_at is None:
            updated = turn.updated_at or turn.created_at
            if (now - updated).total_seconds() < settings.AI_TURN_LEASE_SECONDS:
                return False
        await self.fail_turn(turn.id, error_code="turn_expired")
        if turn.run_id:
            await self.db.execute(
                update(AiRun)
                .where(AiRun.id == turn.run_id, AiRun.status == "running")
                .values(
                    status="failed",
                    error_message="Assistant turn expired before completion",
                    completed_at=now,
                )
            )
            await self.db.commit()
        await self.db.refresh(turn)
        return True

    async def attach_turn_run(
        self,
        turn_id: str,
        *,
        run_id: str,
        conversation_id: str,
        commit: bool = True,
    ) -> None:
        turn = await self.db.get(AiTurnRequest, turn_id)
        if turn is not None:
            now = datetime.now(UTC)
            turn.run_id = run_id
            turn.conversation_id = conversation_id
            turn.status = "streaming"
            turn.updated_at = now
            turn.lease_expires_at = now + timedelta(seconds=settings.AI_TURN_LEASE_SECONDS)
            if commit:
                await self.db.commit()
            else:
                await self.db.flush()

    async def ensure_conversation(
        self,
        user: Principal,
        conversation_id: str | None,
        *,
        title: str | None = None,
        scope_metadata: dict[str, Any] | None = None,
        commit: bool = True,
    ) -> AiConversation:
        if conversation_id:
            conversation = await self.repo.get_conversation_for_user(user.id, conversation_id)
            if conversation is None:
                raise AiProviderError(
                    "Conversation not found",
                    kind=AiErrorKind.INVALID_REQUEST,
                    provider_key="conversation",
                )
            self._validate_conversation_scope(conversation, scope_metadata)
            return conversation
        conversation = await self.repo.create_conversation(
            user_id=user.id,
            tenant_id=user.id,
            title=(title or "AI chat")[:255],
            metadata_json={"workspace_scope": scope_metadata} if scope_metadata else {},
        )
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        return conversation

    @staticmethod
    def _validate_conversation_scope(
        conversation: AiConversation, current: dict[str, Any] | None
    ) -> None:
        """Bind a conversation to the workspace it was created in.

        Legacy rows without stored scope are usable only in the personal
        workspace. A workspace switch can never append or replay unrelated
        conversation content.
        """

        stored = (conversation.metadata_json or {}).get("workspace_scope")
        if not isinstance(stored, dict):
            if current and (
                current.get("organization_id") is not None
                or current.get("project_id") is not None
                or current.get("document_ids") is not None
            ):
                raise AiProviderError(
                    "Conversation does not belong to this workspace",
                    kind=AiErrorKind.INVALID_REQUEST,
                    provider_key="conversation",
                )
            return
        current = current or {}
        if stored.get("organization_id") != current.get("organization_id"):
            raise AiProviderError(
                "Conversation does not belong to this workspace",
                kind=AiErrorKind.INVALID_REQUEST,
                provider_key="conversation",
            )
        if current.get("partial"):
            return
        stored_documents = stored.get("document_ids")
        current_documents = current.get("document_ids")
        if (
            stored.get("project_id") != current.get("project_id")
            or (
                stored_documents is not None
                and current_documents is not None
                and set(stored_documents) != set(current_documents)
            )
            or (stored_documents is not None and current_documents is None)
        ):
            raise AiProviderError(
                "Conversation does not belong to this workspace",
                kind=AiErrorKind.INVALID_REQUEST,
                provider_key="conversation",
            )

    async def validate_voice_sources(
        self, user_id: str, history: list, *, organization_id: str | None = None
    ) -> None:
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
                await self.validate_voice_source(user_id, *key, organization_id=organization_id)
                seen.add(key)

    async def validate_voice_source(
        self,
        user_id: str,
        recording_id: str,
        transcript_id: str,
        *,
        organization_id: str | None = None,
    ) -> None:
        transcript = await SpeechAccess(self.db).get_transcript_for_user(
            transcript_id, user_id, organization_id=organization_id
        )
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
        commit: bool = True,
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
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        return message

    async def list_messages(
        self,
        *,
        user_id: str,
        conversation_id: str,
        limit: int = 100,
        scope_metadata: dict[str, Any] | None = None,
    ) -> list[AiConversationMessage]:
        conversation = await self.repo.get_conversation_for_user(user_id, conversation_id)
        if conversation is None:
            raise AiProviderError(
                "Conversation not found",
                kind=AiErrorKind.INVALID_REQUEST,
                provider_key="conversation",
            )
        self._validate_conversation_scope(conversation, scope_metadata)
        result = await self.db.execute(
            select(AiConversationMessage)
            .where(AiConversationMessage.conversation_id == conversation_id)
            .order_by(AiConversationMessage.sequence.desc())
            .limit(limit)
        )
        return list(reversed(result.scalars().all()))

    async def create_run(
        self,
        user: Principal,
        *,
        provider_key: str,
        model_name: str,
        response_format: str,
        system_prompt: str,
        user_prompt: str,
        input_source: str = "text",
        agent_id: str = "assistant",
        project_id: str | None = None,
        commit: bool = True,
    ) -> AiRun:
        run = await self.repo.create_run(
            user_id=user.id,
            tenant_id=user.id,
            provider_key=provider_key,
            model_name=model_name,
            status="running",
            response_format=response_format,
            variables_json={"project_id": project_id} if project_id else {},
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
            agent_id=agent_id,
        )
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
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
        source_message_id: str | None = None
        source_content = ""
        source_user_id = run.user_id
        source_agent_id = run.agent_id or "assistant"
        source_project_id = (run.variables_json or {}).get("project_id")
        async with SessionLocal() as db:
            persisted = await db.scalar(select(AiRun).where(AiRun.id == run_id).with_for_update())
            if persisted is None or persisted.status != "running":
                return
            run = persisted
            source_user_id = run.user_id
            source_agent_id = run.agent_id or "assistant"
            source_project_id = (run.variables_json or {}).get("project_id")
            if status == "completed" and conversation_id:
                source_message = await db.scalar(
                    select(AiConversationMessage)
                    .where(
                        AiConversationMessage.run_id == run.id,
                        AiConversationMessage.role == "user",
                        AiConversationMessage.redacted.is_(False),
                    )
                    .order_by(AiConversationMessage.sequence.desc())
                    .limit(1)
                )
                if source_message is not None:
                    content = source_message.content_json
                    if isinstance(content, list):
                        content = "\n".join(
                            part.get("text", "")
                            for part in content
                            if isinstance(part, dict) and isinstance(part.get("text"), str)
                        )
                    if isinstance(content, str):
                        source_message_id = source_message.id
                        source_content = content
            repo = AiRepository(db)
            run.status = status
            run.output_text = output_text
            run.input_tokens = input_tokens
            run.output_tokens = output_tokens
            run.total_tokens = input_tokens + output_tokens
            run.provider_request_id = provider_request_id
            run.error_message = error_message
            run.completed_at = datetime.now(UTC)
            await db.execute(
                update(AiTurnRequest)
                .where(AiTurnRequest.run_id == run.id)
                .values(
                    status=status,
                    error_code="provider_failed" if status == "failed" else None,
                    updated_at=datetime.now(UTC),
                )
            )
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
        if (
            status == "completed"
            and output_text.strip()
            and source_message_id is not None
            and source_content
            and getattr(run, "origin", "application") != "messaging"
        ):
            await self._queue_assistant_memory_extraction(
                user_id=source_user_id,
                agent_id=source_agent_id,
                run_id=run_id,
                project_id=source_project_id,
                source_message_id=source_message_id,
                source_content=source_content,
            )

    async def _queue_assistant_memory_extraction(
        self,
        *,
        user_id: str,
        agent_id: str,
        run_id: str,
        project_id: str | None,
        source_message_id: str,
        source_content: str,
    ) -> None:
        try:
            from backend.modules.memory.config import MemoryConfig  # noqa: PLC0415
            from backend.modules.memory.jobs import queue_turn_memory_extraction  # noqa: PLC0415
            from backend.modules.memory.sources import content_revision  # noqa: PLC0415

            config = MemoryConfig.from_settings()
            if config.enabled and config.write_enabled and config.mem0_configured:
                await queue_turn_memory_extraction(
                    user_id=user_id,
                    agent_id=agent_id,
                    run_id=run_id,
                    project_id=project_id,
                    source_message_id=source_message_id,
                    source_kind="chat",
                    source_revision=content_revision(source_content),
                )
        except Exception as exc:
            # Memory enqueue is a degraded side effect, never a generation failure.
            from backend.modules.ai import metrics  # noqa: PLC0415

            metrics.agent_context_degraded_total.labels(source="memory").inc()
            reason = type(exc).__name__.lower().replace("error", "")[:40] or "unexpected"
            metrics.memory_enqueue_degraded_total.labels(reason=reason).inc()
            logger.warning(
                "Assistant memory extraction queue degraded run=%s reason=%s error_type=%s",
                run_id,
                reason,
                type(exc).__name__,
            )
