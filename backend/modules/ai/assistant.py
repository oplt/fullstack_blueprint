"""Unified assistant orchestration around the existing AgentRuntime.

Intent is decided by the selected model through native tool calling. There is
no keyword classifier or manual assistant mode in this execution path.
"""

from __future__ import annotations

import logging
import re
import unicodedata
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


def _personal_only_in_organization_scope(identifier: str) -> bool:
    return identifier.startswith(("projects.", "calendar."))


def _prompt_terms(prompt: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", prompt.casefold())
    return {
        term
        for term in re.findall(r"\w{2,}", normalized, flags=re.UNICODE)
        if len(term) >= MIN_TOOL_TERM_LENGTH
    }


async def discover_assistant_tools(  # noqa: C901, PLR0912, PLR0915
    user: User,
    *,
    mcp_connection_id: str | None = None,
    scope: AssistantExecutionScope | None = None,
    prompt: str = "",
    required_tools: list[dict] | None = None,
    enforce_required: bool = False,
) -> AssistantToolset:
    """Discover only enabled, authorized and executable tools.

    Authorization and personal-only scope filtering happen before any budget
    cap, so denied tools cannot starve an allowed one. Pending approval tools
    are reserved first and must keep their exact persisted version.
    """

    registry = build_default_tool_registry()
    scope = scope or AssistantExecutionScope.personal(user)
    identifiers = [
        descriptor.identifier
        for descriptor in registry.descriptors()
        if not descriptor.external and _feature_enabled(descriptor.identifier)
    ]
    if scope.organization_id is not None:
        identifiers = [
            identifier
            for identifier in identifiers
            if not _personal_only_in_organization_scope(identifier)
        ]
    context = ToolExecutionContext(
        user_id=scope.user_id,
        tenant_id=scope.tenant_id,
        organization_id=scope.organization_id,
        run_id="discovery",
        permissions=scope.permissions,
        is_admin=user.is_admin,
    )
    external_degraded = False
    external_ids: set[str] = set()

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
            external_ids = set(
                await register_mcp_tools(
                    registry,
                    user.id,
                    connection_id=mcp_connection_id,
                    organization_id=scope.organization_id,
                    prompt=prompt,
                    tool_limit=settings.ASSISTANT_MAX_TOOLS,
                    required_ids={
                        str(item["identifier"])
                        for item in (required_tools or [])
                        if str(item.get("identifier", "")).startswith("mcp_")
                    }
                    if enforce_required
                    else None,
                )
            )
            identifiers += sorted(external_ids)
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

    authorized: list[str] = []
    for identifier in identifiers:
        try:
            registry.authorize(identifier, context)
        except ToolExecutionDenied:
            continue
        authorized.append(identifier)

    required = [item for item in (required_tools or []) if item.get("identifier")]
    required_ids = list(dict.fromkeys(str(item["identifier"]) for item in required))
    if enforce_required:
        authorized_set = set(authorized)
        for item in required:
            identifier = str(item["identifier"])
            if identifier not in authorized_set:
                raise HTTPException(
                    status_code=409,
                    detail="Approved capability is unavailable; review again",
                )
            expected_version = item.get("version")
            if expected_version is not None and registry.get(identifier).definition.version != int(
                expected_version
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Approved capability changed; review again",
                )
    required_ids = [identifier for identifier in required_ids if identifier in set(authorized)]
    if len(required_ids) > settings.ASSISTANT_MAX_TOOLS:
        raise HTTPException(409, "Pending tool set exceeds execution budget")

    remaining = [identifier for identifier in authorized if identifier not in set(required_ids)]
    selected = list(required_ids)
    available_slots = max(0, settings.ASSISTANT_MAX_TOOLS - len(selected))
    if len(remaining) > available_slots:
        terms = _prompt_terms(prompt)

        def score(identifier: str) -> tuple[int, str]:
            descriptor = registry.get(identifier).definition
            haystack = f"{identifier} {descriptor.description}".casefold()
            return (-sum(1 for term in terms if term in haystack), identifier)

        external_reserve = 0
        if mcp_connection_id is None and external_ids and available_slots > 0:
            external_reserve = min(
                settings.ASSISTANT_MCP_TOOL_RESERVE,
                available_slots,
            )
        native_remaining = sorted(
            (identifier for identifier in remaining if identifier not in external_ids),
            key=score,
        )
        external_remaining = sorted(
            (identifier for identifier in remaining if identifier in external_ids),
            key=score,
        )
        if external_reserve:
            external_selected = external_remaining[:external_reserve]
            native_budget = available_slots - len(external_selected)
            native_selected = native_remaining[:native_budget]
            selected += native_selected + external_selected
            leftovers = sorted(
                (identifier for identifier in remaining if identifier not in set(selected)),
                key=score,
            )
            selected += leftovers[: available_slots - len(selected)]
        elif mcp_connection_id is not None:
            external_selected = external_remaining[:available_slots]
            native_budget = max(0, available_slots - len(external_selected))
            selected += external_selected + native_remaining[:native_budget]
        else:
            selected += sorted(remaining, key=score)[:available_slots]
    else:
        selected += remaining
    if mcp_connection_id is not None and not any(i in external_ids for i in selected):
        raise HTTPException(409, "Selected connection has no available approved tools")
    descriptors = registry.descriptors(selected)
    return AssistantToolset(
        registry=registry,
        tool_ids=selected,
        descriptors=descriptors,
        external_degraded=external_degraded,
    )


def _discovery_prompt(messages: list[AiMessage]) -> str:
    """Use the current objective plus a bounded trusted recent history."""

    parts: list[str] = []
    for message in messages[-6:]:
        raw = message.content
        if isinstance(raw, list):
            texts: list[str] = []
            for part in raw:
                text = getattr(part, "text", None)
                if getattr(part, "kind", None) == "text" and isinstance(text, str):
                    texts.append(text)
            raw = " ".join(texts)
        content = (raw or "").strip()
        if not content:
            continue
        if message.role in {AiMessageRole.USER, AiMessageRole.ASSISTANT}:
            parts.append(content[:2_000])
    return "\n".join(parts)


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
        max_output_tokens=settings.AI_MAX_OUTPUT_TOKENS,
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

    async def execute(  # noqa: C901, PLR0912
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
        pending_calls = list(initial_state.pending_tool_calls) if initial_state else []
        if initial_state is not None and initial_state.pending_tool_call is not None:
            pending_calls.append(initial_state.pending_tool_call)
        saved_versions = {
            str(item.get("identifier")): item.get("version")
            for item in (initial_state.selected_tools if initial_state else [])
            if item.get("identifier")
        }
        if initial_state is not None and initial_state.approval is not None:
            saved_versions[initial_state.approval.tool_identifier] = (
                initial_state.approval.tool_version
            )
        required_tools = [
            {
                "identifier": str(call.get("name")),
                "version": saved_versions.get(str(call.get("name"))),
            }
            for call in pending_calls
            if call.get("name")
        ]
        discovery_prompt = _discovery_prompt(messages)
        with use_policy(self.policy):
            toolset = self.toolset or await discover_assistant_tools(
                self.user,
                mcp_connection_id=mcp_connection_id,
                scope=scope,
                prompt=discovery_prompt,
                required_tools=required_tools,
                enforce_required=initial_state is not None,
            )
        required_ids = {item["identifier"] for item in required_tools}
        if required_ids - set(toolset.tool_ids):
            raise HTTPException(
                status_code=409,
                detail="Approved capability is unavailable; review again",
            )
        for identifier, version in saved_versions.items():
            if version is None or identifier not in toolset.tool_ids:
                continue
            try:
                live_version = toolset.registry.get(identifier).definition.version
            except KeyError:
                continue
            if live_version != int(version):
                raise HTTPException(
                    status_code=409,
                    detail="Approved capability changed; review again",
                )
        if initial_state is not None and not initial_state.selected_tools:
            initial_state.selected_tools = [
                {
                    "identifier": descriptor.identifier,
                    "version": descriptor.version,
                }
                for descriptor in toolset.descriptors
            ]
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
                raise AiProviderError(
                    "Approved capability is unavailable because the model or toolset "
                    "cannot execute tools",
                    kind=AiErrorKind.INVALID_REQUEST,
                    provider_key=provider_key,
                )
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
        try:
            model_spec = self.gateway.models.get(provider_key, model)
        except Exception:
            model_spec = None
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
            max_cost_micros=settings.AI_TENANT_MAX_COST_MICROS,
            timeout_seconds=min(
                settings.AI_AGENT_TIMEOUT_SECONDS, settings.AI_REQUEST_TIMEOUT_SECONDS
            ),
            context_window=model_spec.context_window if model_spec else None,
            max_output_tokens=model_spec.max_output_tokens if model_spec else None,
            input_cost_per_million=(model_spec.input_cost_per_million if model_spec else 0),
            output_cost_per_million=(model_spec.output_cost_per_million if model_spec else 0),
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
            if state.last_error_kind:
                error_kind = AiErrorKind(state.last_error_kind)
            else:
                error_kind = AiErrorKind.PROVIDER
            raise AiProviderError(
                state.last_error or "Assistant tool execution failed",
                kind=error_kind,
                provider_key=provider_key,
                status_code=None,
                retryable=bool(state.last_error_retryable),
                reason=state.last_error_reason,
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
