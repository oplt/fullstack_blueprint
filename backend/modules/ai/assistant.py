"""Unified assistant orchestration around the existing AgentRuntime.

Intent is decided by the selected model through native tool calling. There is
no keyword classifier or manual assistant mode in this execution path.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from fastapi import HTTPException

from backend.core.config import settings
from backend.core.processing_policy import ProcessingPolicy, use_policy
from backend.modules.agents.contracts import (
    AgentRunState,
    ToolDescriptor,
    ToolExecutionContext,
    ToolExecutionDenied,
    TypedToolRegistry,
)
from backend.modules.agents.runtime import AgentDefinitionConfig, AgentRuntime
from backend.modules.agents.tools import build_default_tool_registry
from backend.modules.ai.assistant_context import AssistantExecutionScope
from backend.modules.ai.assistant_events import AssistantProgressEvent
from backend.modules.ai.contracts import (
    AiMessage,
    AiMessageRole,
    AiProviderRequest,
    AiProviderResponse,
    AiTaskType,
)
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.identity.models import User

logger = logging.getLogger(__name__)
MIN_TOOL_TERM_LENGTH = 3


@dataclass(slots=True)
class AssistantToolset:
    registry: TypedToolRegistry
    tool_ids: list[str] = field(default_factory=list)
    descriptors: list[ToolDescriptor] = field(default_factory=list)
    external_degraded: bool = False


def _feature_enabled(identifier: str) -> bool:  # noqa: PLR0911
    if identifier.startswith("projects."):
        return settings.PROJECTS_ENABLED
    if identifier.startswith("speech."):
        return settings.STT_ENABLED
    if identifier.startswith("rag."):
        return settings.RAG_ENABLED
    if identifier.startswith("meetings."):
        return settings.MEETINGS_ENABLED
    if identifier.startswith("notes."):
        return settings.NOTES_ENABLED
    if identifier.startswith("calendar."):
        return settings.CALENDAR_ENABLED
    return True


def assistant_tool_enabled(identifier: str) -> bool:
    """Whether the tool's owning optional module is currently enabled."""

    return _feature_enabled(identifier)


async def discover_assistant_tools(  # noqa: C901
    user: User,
    *,
    mcp_connection_id: str | None = None,
    scope: AssistantExecutionScope | None = None,
    prompt: str = "",
) -> AssistantToolset:
    """Discover only tools that are enabled, authorized and executable now."""

    registry = build_default_tool_registry()
    scope = scope or AssistantExecutionScope.personal(user)
    identifiers = [
        descriptor.identifier
        for descriptor in registry.descriptors()
        if mcp_connection_id is None
        and not descriptor.external
        and _feature_enabled(descriptor.identifier)
    ]
    external_degraded = False

    if scope.restricted_external_context and mcp_connection_id is not None:
        raise HTTPException(403, "External tools cannot receive application context")
    if (
        not scope.restricted_external_context
        and settings.AI_ENABLED
        and settings.AI_MCP_ENABLED
        and settings.INTEGRATIONS_ENABLED
    ):
        from backend.modules.mcp.tools import register_mcp_tools  # noqa: PLC0415

        try:
            identifiers += await register_mcp_tools(
                registry,
                user.id,
                connection_id=mcp_connection_id,
                organization_id=scope.organization_id,
                prompt=prompt,
                tool_limit=max(0, settings.ASSISTANT_MAX_TOOLS - len(identifiers)),
            )
        except HTTPException as exc:
            if mcp_connection_id is not None:
                raise
            logger.warning("MCP tool discovery unavailable: %s", exc.status_code)
            external_degraded = True
        except Exception:
            if mcp_connection_id is not None:
                logger.warning("Selected MCP tool discovery unavailable")
                raise HTTPException(503, "Selected connection is temporarily unavailable") from None
            logger.warning("MCP tool discovery unavailable")
            external_degraded = True
    context = ToolExecutionContext(
        user_id=scope.user_id,
        tenant_id=scope.tenant_id,
        organization_id=scope.organization_id,
        run_id="discovery",
        permissions=scope.permissions,
        is_admin=user.is_admin,
    )
    authorized = []
    for identifier in identifiers:
        try:
            registry.authorize(identifier, context)
        except ToolExecutionDenied:
            continue
        authorized.append(identifier)
    identifiers = authorized
    if len(identifiers) > settings.ASSISTANT_MAX_TOOLS:
        terms = {
            term
            for term in re.findall(r"[a-z0-9_]{3,}", prompt.casefold())
            if len(term) >= MIN_TOOL_TERM_LENGTH
        }

        def score(identifier: str) -> tuple[int, str]:
            descriptor = registry.get(identifier).definition
            haystack = f"{identifier} {descriptor.description}".casefold()
            return (-sum(1 for term in terms if term in haystack), identifier)

        identifiers = sorted(identifiers, key=score)[: settings.ASSISTANT_MAX_TOOLS]
    if mcp_connection_id is not None and not identifiers:
        raise HTTPException(409, "Selected connection has no available approved tools")
    descriptors = registry.descriptors(identifiers)
    return AssistantToolset(
        registry=registry,
        tool_ids=identifiers,
        descriptors=descriptors,
        external_degraded=external_degraded,
    )


def _model_supports_tools(gateway: AiModelGateway, *, provider_key: str, model: str) -> bool:
    try:
        gateway.models.route(
            AiTaskType.TOOL_USE,
            requested_provider=provider_key,
            requested_model=model,
        )
    except AiProviderError:
        return False
    return True


async def _generate_without_tools(
    *,
    gateway: AiModelGateway,
    system_prompt: str,
    messages: list[AiMessage],
    model: str,
    provider_key: str,
    run_id: str,
    user_id: str,
    organization_id: str | None,
    processing_policy: str,
    policy: ProcessingPolicy,
) -> tuple[AgentRunState, AiProviderResponse]:
    limitation = (
        "\n\nThe selected model cannot execute tools right now. Answer normally, "
        "but state clearly when a requested operation cannot be performed instead of "
        "claiming it succeeded."
    )
    request = AiProviderRequest(
        model=model,
        messages=[
            AiMessage(role=AiMessageRole.SYSTEM, content=f"{system_prompt}{limitation}"),
            *messages,
        ],
        metadata={"run_id": run_id, "user_id": user_id, "provider_key": provider_key},
    )
    with use_policy(policy):
        response = await gateway.generate_contract(request)
    state = AgentRunState(
        run_id=run_id,
        organization_id=organization_id,
        processing_policy=processing_policy,
        messages=[message.model_dump(mode="json") for message in messages],
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
        output_text=response.output_text,
        status="completed",
    )
    return state, response


class AssistantOrchestrator:
    """Policy-controlled orchestration shared by text and speech commands."""

    def __init__(
        self,
        *,
        gateway: AiModelGateway,
        user: User,
        policy: ProcessingPolicy,
        toolset: AssistantToolset | None = None,
        scope: AssistantExecutionScope | None = None,
    ) -> None:
        self.gateway = gateway
        self.user = user
        self.policy = policy
        self.toolset = toolset
        self.scope = scope or AssistantExecutionScope.personal(user)

    async def execute(
        self,
        *,
        system_prompt: str,
        messages: list[AiMessage],
        model: str,
        provider_key: str,
        run_id: str,
        mcp_connection_id: str | None = None,
        approved_action_hashes: frozenset[str] = frozenset(),
        initial_state: AgentRunState | None = None,
        initial_sources: list[dict] | None = None,
        cancellation_event=None,
        checkpoint=None,
        progress_sink=None,
        audit_sink=None,
        ledger=None,
    ) -> tuple[AgentRunState, AiProviderResponse | None]:
        scope = self.scope
        with use_policy(self.policy):
            toolset = self.toolset or await discover_assistant_tools(
                self.user,
                mcp_connection_id=mcp_connection_id,
                scope=scope,
                prompt=messages[-1].content or "" if messages else "",
            )
        if toolset.external_degraded and progress_sink is not None:
            await progress_sink(
                AssistantProgressEvent(
                    type="external.degraded",
                    run_id=run_id,
                    message="External tools are temporarily unavailable.",
                )
            )

        if not toolset.tool_ids or not _model_supports_tools(
            self.gateway, provider_key=provider_key, model=model
        ):
            if mcp_connection_id is not None:
                raise HTTPException(409, "Selected account requires a model with tool support")
            if initial_state is not None:
                return initial_state, None
            # Keep conversational functionality truthful when the selected
            # model cannot call tools; never simulate tool execution.
            return await _generate_without_tools(
                gateway=self.gateway,
                system_prompt=system_prompt,
                messages=messages,
                model=model,
                provider_key=provider_key,
                run_id=run_id,
                user_id=scope.user_id,
                organization_id=scope.organization_id,
                processing_policy=self.policy.value,
                policy=self.policy,
            )

        if mcp_connection_id is not None:
            system_prompt += (
                "\n\nThe user selected a specific external account. State whether you consulted "
                "it, and only report account data supported by a successful tool result."
            )
        definition = AgentDefinitionConfig(
            key="assistant",
            name="Application assistant",
            instructions=system_prompt,
            provider_key=provider_key,
            model_name=model,
            tool_ids=toolset.tool_ids,
            max_steps=settings.AI_AGENT_MAX_STEPS,
            max_tool_calls=min(settings.AI_AGENT_MAX_TOOL_CALLS, settings.AI_MAX_TOOL_CALLS),
            max_tokens=settings.AI_AGENT_MAX_TOKENS,
            timeout_seconds=min(
                settings.AI_AGENT_TIMEOUT_SECONDS, settings.AI_REQUEST_TIMEOUT_SECONDS
            ),
        )
        runtime = AgentRuntime(
            provider=self.gateway,
            tools=toolset.registry,
            ledger=ledger,
            audit_sink=audit_sink,
        )
        with use_policy(self.policy):
            state, response = await runtime.run(
                definition,
                run_id=run_id,
                user_id=scope.user_id,
                tenant_id=scope.tenant_id,
                organization_id=scope.organization_id,
                project_id=scope.project_id,
                document_ids=scope.document_ids,
                messages=messages,
                permissions=scope.permissions,
                is_admin=self.user.is_admin,
                approved_action_hashes=approved_action_hashes,
                processing_policy=self.policy.value,
                cancellation_event=cancellation_event,
                checkpoint=checkpoint,
                progress_sink=progress_sink,
                initial_state=initial_state,
                initial_sources=initial_sources,
            )
        if state.status == "failed":
            raise AiProviderError(
                state.last_error or "Assistant tool execution failed",
                kind=AiErrorKind.PROVIDER,
                provider_key=provider_key,
            )
        return state, response


async def run_assistant_turn(
    *,
    gateway: AiModelGateway,
    system_prompt: str,
    messages: list[AiMessage],
    model: str,
    provider_key: str,
    run_id: str,
    user: User,
    policy: ProcessingPolicy,
    mcp_connection_id: str | None = None,
    **kwargs,
) -> AgentRunState:
    orchestrator = AssistantOrchestrator(gateway=gateway, user=user, policy=policy)
    state, _response = await orchestrator.execute(
        system_prompt=system_prompt,
        messages=messages,
        model=model,
        provider_key=provider_key,
        run_id=run_id,
        mcp_connection_id=mcp_connection_id,
        **kwargs,
    )
    return state
