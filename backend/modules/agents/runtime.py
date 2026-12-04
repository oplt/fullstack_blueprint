"""Bounded, resumable agent runtime independent of any model framework."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from pydantic import BaseModel, Field

from backend.core.processing_policy import (
    current_policy,
    ensure_external_tool_allowed,
)
from backend.modules.agents.contracts import (
    AgentRunState,
    ReplayPolicy,
    ToolApprovalRequired,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolExecutionResult,
    ToolSideEffect,
    TypedToolRegistry,
)
from backend.modules.agents.execution_ledger import (
    InMemoryToolExecutionLedger,
    ToolExecutionLedger,
)
from backend.modules.ai.assistant_events import (
    AssistantProgressEvent,
    sanitize_sources,
)
from backend.modules.ai.contracts import (
    AiMessage,
    AiMessageRole,
    AiProviderRequest,
    AiProviderResponse,
    AiToolDefinition,
)
from backend.modules.ai.errors import AiErrorKind, AiProviderError

MAX_AGENT_TOOL_IDS = 64
MAX_TOOL_RESULT_CHARS = 16_000
logger = logging.getLogger(__name__)


class AgentDefinitionConfig(BaseModel):
    key: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=255)
    instructions: str = Field(default="", max_length=32_000)
    provider_key: str = "local"
    model_name: str
    tool_ids: list[str] = Field(default_factory=list, max_length=MAX_AGENT_TOOL_IDS)
    max_steps: int = Field(default=8, ge=1, le=64)
    max_tool_calls: int = Field(default=8, ge=0, le=64)
    max_tokens: int = Field(default=16_000, ge=1)
    max_cost_micros: int | None = Field(default=None, ge=0)
    timeout_seconds: float = Field(default=60.0, gt=0, le=3600)


class ToolAuditSink(Protocol):
    async def record(self, result: ToolExecutionResult, context: ToolExecutionContext) -> None: ...


class AgentModelPort(Protocol):
    async def generate_contract(self, request: AiProviderRequest) -> AiProviderResponse: ...


CheckpointCallback = Callable[[AgentRunState], Awaitable[None]]
ProgressSink = Callable[[AssistantProgressEvent], Awaitable[None]]


class AgentRuntime:
    def __init__(
        self,
        *,
        provider: AgentModelPort,
        tools: TypedToolRegistry,
        ledger: ToolExecutionLedger | None = None,
        audit_sink: ToolAuditSink | None = None,
    ) -> None:
        self.provider = provider
        self.tools = tools
        self.ledger = ledger or InMemoryToolExecutionLedger()
        self.audit_sink = audit_sink

    async def run(
        self,
        definition: AgentDefinitionConfig,
        *,
        run_id: str,
        user_id: str,
        tenant_id: str,
        organization_id: str | None = None,
        project_id: str | None = None,
        document_ids: tuple[str, ...] | None = None,
        messages: list[AiMessage],
        initial_sources: list[dict] | None = None,
        permissions: frozenset[str] = frozenset(),
        is_admin: bool = False,
        approved_action_hashes: frozenset[str] = frozenset(),
        processing_policy: str | None = None,
        cancellation_event: asyncio.Event | None = None,
        checkpoint: CheckpointCallback | None = None,
        progress_sink: ProgressSink | None = None,
        initial_state: AgentRunState | None = None,
    ) -> tuple[AgentRunState, AiProviderResponse | None]:
        state = initial_state or AgentRunState(
            run_id=run_id,
            messages=[message.model_dump(mode="json") for message in messages],
            sources=sanitize_sources(initial_sources),
        )
        state.internal_data_seen = state.internal_data_seen or bool(
            state.sources
            or project_id
            or document_ids
            or organization_id
            or (len(state.messages) > 1 and state.external_destination_id is None)
            or (
                state.external_destination_id is None
                and any(
                    message.get("role") == AiMessageRole.TOOL.value for message in state.messages
                )
            )
        )
        if organization_id is not None:
            state.organization_id = organization_id
        if processing_policy is not None:
            state.processing_policy = processing_policy
        if not state.pending_tool_calls and state.pending_tool_call is not None:
            state.pending_tool_calls = [state.pending_tool_call]
        state.status = "running"
        context = ToolExecutionContext(
            user_id=user_id,
            tenant_id=tenant_id,
            organization_id=organization_id,
            project_id=project_id,
            document_ids=document_ids,
            run_id=run_id,
            workflow_id=run_id,
            provider_key=definition.provider_key,
            permissions=permissions,
            is_admin=is_admin,
            approved_action_hashes=approved_action_hashes,
        )

        try:
            async with asyncio.timeout(definition.timeout_seconds):
                while state.pending_tool_calls or state.step < definition.max_steps:
                    if cancellation_event and cancellation_event.is_set():
                        state.status = "cancelled"
                        await self._checkpoint(state, checkpoint)
                        return state, None
                    if state.pending_tool_calls:
                        pending_tool_call = state.pending_tool_calls[0]
                        state.pending_tool_call = pending_tool_call
                        registered = self.tools.authorize(pending_tool_call["name"], context)
                        if registered.definition.external:
                            destination = registered.definition.destination_id
                            if (
                                destination is None
                                or state.internal_data_seen
                                or (
                                    state.external_destination_id is not None
                                    and state.external_destination_id != destination
                                )
                            ):
                                raise AiProviderError(
                                    "External disclosure is unavailable in this run",
                                    kind=AiErrorKind.INVALID_REQUEST,
                                    provider_key=definition.provider_key,
                                )
                        try:
                            result = await self._execute_tool(
                                pending_tool_call,
                                definition=definition,
                                context=context,
                                progress_sink=progress_sink,
                            )
                        except ToolApprovalRequired as exc:
                            state.status = "awaiting_approval"
                            state.approval = exc.request
                            await self._checkpoint(state, checkpoint)
                            return state, None
                        if registered.definition.external:
                            state.external_destination_id = registered.definition.destination_id
                        else:
                            state.internal_data_seen = True
                        serialized = json.dumps(result.output, sort_keys=True)
                        state.messages.append(
                            {
                                "role": AiMessageRole.TOOL.value,
                                "tool_call_id": pending_tool_call["id"],
                                "content": serialized[:MAX_TOOL_RESULT_CHARS],
                            }
                        )
                        if isinstance(result.output, dict):
                            state.sources = sanitize_sources(
                                [*state.sources, *sanitize_sources(result.output.get("sources"))],
                                limit=100,
                            )
                        state.completed_tool_call_ids.append(pending_tool_call["id"])
                        state.pending_tool_calls.pop(0)
                        state.pending_tool_call = (
                            state.pending_tool_calls[0] if state.pending_tool_calls else None
                        )
                        state.approval = None
                        await self._checkpoint(state, checkpoint)
                        continue

                    state.step += 1
                    request = AiProviderRequest(
                        model=definition.model_name,
                        messages=[
                            AiMessage(
                                role=AiMessageRole.SYSTEM,
                                content=definition.instructions,
                            )
                        ]
                        + [AiMessage.model_validate(message) for message in state.messages],
                        tools=[
                            AiToolDefinition(
                                name=tool["name"],
                                description=tool["description"],
                                parameters=tool["parameters"],
                            )
                            for tool in self.tools.schemas(definition.tool_ids)
                        ],
                        metadata={
                            "run_id": run_id,
                            "user_id": user_id,
                            "tenant_id": tenant_id,
                            "provider_key": definition.provider_key,
                        },
                        cancellation_event=cancellation_event,
                    )
                    response = await self.provider.generate_contract(request)
                    state.input_tokens += response.usage.input_tokens
                    state.output_tokens += response.usage.output_tokens
                    state.estimated_cost_micros += int(response.raw_metadata.get("cost_micros", 0))
                    if (
                        definition.max_cost_micros is not None
                        and state.estimated_cost_micros > definition.max_cost_micros
                    ):
                        raise AiProviderError(
                            "Agent cost budget exceeded",
                            kind=AiErrorKind.BUDGET_EXCEEDED,
                            provider_key=definition.provider_key,
                        )
                    if state.total_tokens > definition.max_tokens:
                        raise AiProviderError(
                            "Agent token budget exceeded",
                            kind=AiErrorKind.BUDGET_EXCEEDED,
                            provider_key=definition.provider_key,
                        )
                    state.messages.append(
                        {
                            "role": AiMessageRole.ASSISTANT.value,
                            "content": response.output_text,
                            "tool_calls": [
                                call.model_dump(mode="json") for call in response.tool_calls
                            ],
                        }
                    )
                    state.output_text = response.output_text
                    state.output_json = response.output_json
                    if not response.tool_calls:
                        state.status = "completed"
                        await self._checkpoint(state, checkpoint)
                        return state, response
                    state.tool_calls += len(response.tool_calls)
                    if state.tool_calls > definition.max_tool_calls:
                        raise AiProviderError(
                            "Agent tool-call budget exceeded",
                            kind=AiErrorKind.BUDGET_EXCEEDED,
                            provider_key=definition.provider_key,
                        )
                    state.pending_tool_calls = [
                        call.model_dump(mode="json") for call in response.tool_calls
                    ]
                    state.pending_tool_call = state.pending_tool_calls[0]
                    await self._checkpoint(state, checkpoint)
                state.status = "failed"
                state.last_error = "Agent maximum step limit reached"
                await self._checkpoint(state, checkpoint)
                return state, None
        except TimeoutError:
            state.status = "failed"
            state.last_error = "Agent execution timed out"
            await self._checkpoint(state, checkpoint)
            return state, None
        except asyncio.CancelledError:
            state.status = "cancelled"
            await self._checkpoint(state, checkpoint)
            raise
        except AiProviderError as exc:
            state.status = "failed"
            state.last_error = str(exc)
            await self._checkpoint(state, checkpoint)
            return state, None
        except Exception:
            # Tool validation/denial and unexpected domain errors must still
            # persist a terminal checkpoint instead of leaving stale workflow
            # state for a later retry. The sanitized failure is logged, not
            # returned to the model or persisted as raw exception text.
            logger.exception("Agent turn failed safely")
            state.status = "failed"
            state.last_error = "Agent execution failed safely"
            await self._checkpoint(state, checkpoint)
            raise

    async def _execute_tool(
        self,
        tool_call: dict[str, Any],
        *,
        definition: AgentDefinitionConfig,
        context: ToolExecutionContext,
        progress_sink: ProgressSink | None = None,
    ) -> ToolExecutionResult:
        tool_identifier = tool_call["name"]
        tool_call_id = str(tool_call.get("id") or "")
        if tool_identifier not in definition.tool_ids:
            raise ToolExecutionDenied("Tool is not allowed for this agent")
        parameters = tool_call.get("arguments", {})
        registered = self.tools.authorize(tool_identifier, context)
        await self._emit(
            progress_sink,
            AssistantProgressEvent(
                type="tool.started",
                run_id=context.run_id,
                tool_identifier=tool_identifier,
                tool_call_id=tool_call_id or None,
                message="Running an authorized application tool.",
            ),
        )
        try:
            return await self._execute_authorized_tool(
                tool_identifier,
                parameters,
                registered=registered,
                definition=definition,
                context=context,
                progress_sink=progress_sink,
                tool_call_id=tool_call_id,
            )
        except ToolApprovalRequired:
            await self._emit(
                progress_sink,
                AssistantProgressEvent(
                    type="tool.pending_approval",
                    run_id=context.run_id,
                    tool_identifier=tool_identifier,
                    tool_call_id=tool_call_id or None,
                    message="Waiting for explicit approval.",
                ),
            )
            raise
        except Exception:
            await self._emit(
                progress_sink,
                AssistantProgressEvent(
                    type="tool.failed",
                    run_id=context.run_id,
                    tool_identifier=tool_identifier,
                    tool_call_id=tool_call_id or None,
                    message="The requested operation could not be completed.",
                ),
            )
            raise

    async def _execute_authorized_tool(
        self,
        tool_identifier: str,
        parameters: dict[str, Any],
        *,
        registered,
        definition: AgentDefinitionConfig,
        context: ToolExecutionContext,
        progress_sink: ProgressSink | None,
        tool_call_id: str = "",
    ) -> ToolExecutionResult:
        # Validate and canonicalize once. Execution identity must match the
        # approval digest rather than the model's raw default/omitted JSON.
        _, idempotency_key = registered.validate_action(parameters, context)
        # Read handlers recheck current resource access and connection consent.
        # Replay semantics come from metadata rather than an identifier prefix.
        if registered.definition.external:
            ensure_external_tool_allowed(
                current_policy(),
                tool_identifier,
                read_only=registered.definition.side_effect == ToolSideEffect.READ_ONLY,
            )
        cached = (
            await self.ledger.get(idempotency_key)
            if registered.definition.replay_policy == ReplayPolicy.RETURN_COMPLETED
            else None
        )
        if cached is not None:
            await self._emit_tool_result(
                cached, context.run_id, progress_sink, tool_call_id=tool_call_id
            )
            return cached
        max_attempts = registered.definition.retry_policy.max_attempts
        result: ToolExecutionResult | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                result = await asyncio.wait_for(
                    self.ledger.execute(
                        idempotency_key=idempotency_key,
                        definition=registered.definition,
                        context=context,
                        attempt=attempt,
                        allow_replay=(
                            registered.definition.replay_policy == ReplayPolicy.RETURN_COMPLETED
                        ),
                        call=lambda bound: self.tools.execute(
                            tool_identifier,
                            parameters,
                            bound,
                            idempotency_key=idempotency_key,
                        ),
                    ),
                    timeout=min(
                        definition.timeout_seconds,
                        registered.definition.timeout_seconds,
                    ),
                )
                result.attempts = attempt
                break
            except Exception as exc:
                if (
                    registered.definition.side_effect != ToolSideEffect.READ_ONLY
                    or attempt >= max_attempts
                    or not self._is_retryable_tool_error(exc, registered.definition.retry_policy)
                ):
                    raise
        if result is None:
            raise RuntimeError("Tool execution completed without a result")
        if self.audit_sink is not None:
            await self.audit_sink.record(result, context)
        await self._emit_tool_result(
            result, context.run_id, progress_sink, tool_call_id=tool_call_id
        )
        return result

    @staticmethod
    async def _emit(progress_sink: ProgressSink | None, event: AssistantProgressEvent) -> None:
        if progress_sink is not None:
            await progress_sink(event)

    @classmethod
    async def _emit_tool_result(
        cls,
        result: ToolExecutionResult,
        run_id: str,
        progress_sink: ProgressSink | None,
        *,
        tool_call_id: str = "",
    ) -> None:
        await cls._emit(
            progress_sink,
            AssistantProgressEvent(
                type="tool.completed",
                run_id=run_id,
                tool_identifier=result.tool_identifier,
                tool_call_id=tool_call_id or None,
                message="Tool completed.",
            ),
        )
        sources = (
            sanitize_sources(result.output.get("sources"))
            if isinstance(result.output, dict)
            else []
        )
        if isinstance(result.output, dict) and (
            sources or "degraded" in result.output or "no_matches" in result.output
        ):
            await cls._emit(
                progress_sink,
                AssistantProgressEvent(
                    type="sources.updated",
                    run_id=run_id,
                    tool_identifier=result.tool_identifier,
                    sources=sources,
                    retrieval_degraded=bool(result.output.get("degraded")),
                    no_matches=bool(result.output.get("no_matches")),
                ),
            )

    @staticmethod
    def _is_retryable_tool_error(exc: Exception, policy: Any) -> bool:
        if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
            kind = "timeout"
        elif isinstance(exc, AiProviderError):
            kind = exc.kind.value
        else:
            kind = type(exc).__name__
        return kind in policy.retryable_errors

    @staticmethod
    async def _checkpoint(state: AgentRunState, callback: CheckpointCallback | None) -> None:
        state.checkpoint_sequence += 1
        if callback is not None:
            await callback(state)
