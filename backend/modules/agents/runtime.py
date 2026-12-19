"""Bounded, resumable agent runtime independent of any model framework."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from pydantic import BaseModel, Field

from backend.core.config import settings
from backend.core.processing_policy import (
    current_policy,
    ensure_external_tool_allowed,
)
from backend.core.vectors import estimate_tokens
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
MAX_TOOL_RESULT_BYTES = 32_000
_PRESERVED_TOOL_KEYS = frozenset(
    {
        "truncated",
        "total",
        "returned",
        "has_more",
        "offset",
        "degraded",
        "no_matches",
        "reason",
        "receipt",
        "idempotency_key",
        "meeting_id",
        "source",
    }
)
logger = logging.getLogger(__name__)


def _estimated_request_tokens(
    definition: AgentDefinitionConfig,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> int:
    """Conservative pre-call input estimate from the exact serialized request."""

    payload = json.dumps(
        {"instructions": definition.instructions, "messages": messages, "tools": tools},
        ensure_ascii=False,
        sort_keys=True,
    )
    return estimate_tokens(payload)


def _serialize_tool_output(output: Any) -> str:
    """Bound tool output without producing invalid JSON.

    Pagination/count/receipt keys survive truncation so the model can request a
    smaller page instead of seeing a cut-off document.
    """

    serialized = json.dumps(output, ensure_ascii=False, sort_keys=True)
    if len(serialized.encode("utf-8")) <= MAX_TOOL_RESULT_BYTES:
        return serialized
    if isinstance(output, dict):
        compact = {key: value for key, value in output.items() if key in _PRESERVED_TOOL_KEYS}
        compact["truncated"] = True
        compact["message"] = "Tool result was truncated; request a smaller page."
        serialized = json.dumps(compact, ensure_ascii=False, sort_keys=True)
        if len(serialized.encode("utf-8")) <= MAX_TOOL_RESULT_BYTES:
            return serialized
    return json.dumps(
        {"truncated": True, "message": "Tool result was truncated; request a smaller page."},
        ensure_ascii=False,
    )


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
    context_window: int | None = Field(default=None, ge=1)
    max_output_tokens: int | None = Field(default=None, ge=1)
    input_cost_per_million: int = Field(default=0, ge=0)
    output_cost_per_million: int = Field(default=0, ge=0)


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
        if not state.selected_tools:
            state.selected_tools = [
                {
                    "identifier": identifier,
                    "version": self.tools.get(identifier).definition.version,
                }
                for identifier in definition.tool_ids
            ]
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
        last_mark = time.monotonic()

        async def checkpoint_state(target: AgentRunState) -> None:
            nonlocal last_mark
            now = time.monotonic()
            target.elapsed_ms += int((now - last_mark) * 1000)
            last_mark = now
            await self._checkpoint(target, checkpoint)

        if state.elapsed_ms >= definition.timeout_seconds * 1000:
            state.status = "failed"
            state.last_error = "Agent execution deadline exceeded"
            await checkpoint_state(state)
            return state, None
        remaining_timeout = max(0.1, definition.timeout_seconds - state.elapsed_ms / 1000)
        try:
            async with asyncio.timeout(remaining_timeout):
                while state.pending_tool_calls or state.step < definition.max_steps:
                    if cancellation_event and cancellation_event.is_set():
                        state.status = "cancelled"
                        await checkpoint_state(state)
                        return state, None
                    if state.pending_tool_calls:
                        pending_tool_call = state.pending_tool_calls[0]
                        state.pending_tool_call = pending_tool_call
                        registered = self.tools.authorize(pending_tool_call["name"], context)
                        destination = registered.definition.destination_id
                        if registered.definition.external and (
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
                            await checkpoint_state(state)
                            return state, None
                        if registered.definition.external:
                            state.external_destination_id = registered.definition.destination_id
                            state.provenance_labels = list(
                                dict.fromkeys([*state.provenance_labels, f"mcp:{destination}"])
                            )
                        else:
                            state.internal_data_seen = True
                            state.provenance_labels = list(
                                dict.fromkeys([*state.provenance_labels, "native"])
                            )
                        state.messages.append(
                            {
                                "role": AiMessageRole.TOOL.value,
                                "tool_call_id": pending_tool_call["id"],
                                "content": _serialize_tool_output(result.output),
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
                        await checkpoint_state(state)
                        continue

                    state.step += 1
                    tool_schemas = self.tools.schemas(definition.tool_ids)
                    estimated_input = _estimated_request_tokens(
                        definition, state.messages, tool_schemas
                    )
                    remaining_tokens = definition.max_tokens - state.total_tokens
                    output_cap = min(
                        definition.max_output_tokens or settings.AI_MAX_OUTPUT_TOKENS,
                        remaining_tokens - estimated_input,
                    )
                    if definition.context_window is not None:
                        output_cap = min(
                            output_cap,
                            definition.context_window - estimated_input,
                        )
                    if output_cap <= 0 or (
                        definition.context_window is not None
                        and estimated_input + output_cap > definition.context_window
                    ):
                        raise AiProviderError(
                            "Estimated request exceeds the model context or token budget",
                            kind=AiErrorKind.BUDGET_EXCEEDED,
                            provider_key=definition.provider_key,
                        )
                    if definition.max_cost_micros is not None:
                        estimated_cost = state.estimated_cost_micros + round(
                            (
                                estimated_input * definition.input_cost_per_million
                                + output_cap * definition.output_cost_per_million
                            )
                            / 1_000_000
                        )
                        if estimated_cost > definition.max_cost_micros:
                            raise AiProviderError(
                                "Estimated request exceeds the agent cost budget",
                                kind=AiErrorKind.BUDGET_EXCEEDED,
                                provider_key=definition.provider_key,
                            )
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
                            for tool in tool_schemas
                        ],
                        max_output_tokens=output_cap,
                        metadata={
                            "run_id": run_id,
                            "user_id": user_id,
                            "tenant_id": tenant_id,
                            "provider_key": definition.provider_key,
                            "stage": (
                                "synthesis" if state.completed_tool_call_ids else "tool_selection"
                            ),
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
                        await checkpoint_state(state)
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
                    await checkpoint_state(state)
                state.status = "failed"
                state.last_error = "Agent maximum step limit reached"
                await checkpoint_state(state)
                return state, None
        except TimeoutError:
            state.status = "failed"
            state.last_error = "Agent execution timed out"
            await checkpoint_state(state)
            return state, None
        except asyncio.CancelledError:
            state.status = "cancelled"
            await checkpoint_state(state)
            raise
        except AiProviderError as exc:
            state.status = "failed"
            state.last_error = str(exc)
            state.last_error_kind = exc.kind.value
            state.last_error_reason = exc.reason
            state.last_error_retryable = exc.retryable
            await checkpoint_state(state)
            return state, None
        except Exception:
            # Tool validation/denial and unexpected domain errors must still
            # persist a terminal checkpoint instead of leaving stale workflow
            # state for a later retry. The sanitized failure is logged, not
            # returned to the model or persisted as raw exception text.
            logger.exception("Agent turn failed safely")
            state.status = "failed"
            state.last_error = "Agent execution failed safely"
            await checkpoint_state(state)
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
        context.idempotency_key = idempotency_key
        # Read handlers recheck current resource access and connection consent.
        # Replay semantics come from metadata rather than an identifier prefix.
        if registered.definition.external:
            ensure_external_tool_allowed(
                current_policy(),
                tool_identifier,
                read_only=registered.definition.side_effect == ToolSideEffect.READ_ONLY,
            )
        read_only = registered.definition.side_effect == ToolSideEffect.READ_ONLY
        if not read_only and registered.definition.replay_policy != ReplayPolicy.REVALIDATE_READ:
            cached = await self.ledger.get(idempotency_key)
            if cached is not None:
                await self._emit_tool_result(
                    cached, context.run_id, progress_sink, tool_call_id=tool_call_id
                )
                return cached
        max_attempts = registered.definition.retry_policy.max_attempts
        result: ToolExecutionResult | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                if read_only:
                    # Fresh ACL on every read; no durable cache and no
                    # transaction held across the handler's own storage work.
                    result = await asyncio.wait_for(
                        self.tools.execute(
                            tool_identifier,
                            parameters,
                            context,
                            idempotency_key=idempotency_key,
                        ),
                        timeout=min(
                            definition.timeout_seconds,
                            registered.definition.timeout_seconds,
                        ),
                    )
                else:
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
            except (ToolApprovalRequired, ToolExecutionDenied):
                raise
            except Exception as exc:
                retryable = self._is_retryable_tool_error(exc, registered.definition.retry_policy)
                if attempt >= max_attempts or not retryable:
                    if read_only and retryable:
                        # A transient read outage is recoverable evidence
                        # degradation; let the model choose another authorized
                        # read or explain the limitation. Writes stay closed.
                        result = ToolExecutionResult(
                            tool_identifier=tool_identifier,
                            tool_version=registered.definition.version,
                            output={
                                "degraded": True,
                                "reason": "read_unavailable",
                                "message": (
                                    "This read is temporarily unavailable; try another "
                                    "authorized read or state the limitation."
                                ),
                            },
                            idempotency_key=idempotency_key,
                            attempts=attempt,
                        )
                        break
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
