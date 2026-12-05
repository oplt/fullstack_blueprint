"""Application-owned contracts for safe agent and tool execution."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator


class ToolOrigin(StrEnum):
    NATIVE = "native"
    MCP = "mcp"
    INTEGRATION = "integration"


class ReplayPolicy(StrEnum):
    REVALIDATE_READ = "revalidate_read"
    RETURN_COMPLETED = "return_completed"
    NEVER_RETRY_UNKNOWN = "never_retry_unknown"


class ToolSideEffect(StrEnum):
    READ_ONLY = "read_only"
    DATA_MODIFYING = "data_modifying"
    EXTERNAL_COMMUNICATION = "external_communication"
    FINANCIAL = "financial"
    DESTRUCTIVE = "destructive"


class ApprovalRequirement(StrEnum):
    NEVER = "never"
    SENSITIVE = "sensitive"
    ALWAYS = "always"


class ToolAuditPolicy(StrEnum):
    NONE = "none"
    METADATA = "metadata"
    FULL = "full"


class ToolRetryPolicy(BaseModel):
    max_attempts: int = Field(default=1, ge=1, le=5)
    retryable_errors: frozenset[str] = frozenset({"timeout", "transient", "rate_limit"})


class ToolDefinition(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    identifier: str = Field(min_length=2, max_length=160, pattern=r"^[a-zA-Z0-9_.:-]+$")
    version: int = Field(default=1, ge=1)
    description: str = Field(default="", max_length=4000)
    required_permissions: frozenset[str] = frozenset()
    allowed_tenants: frozenset[str] = frozenset()
    side_effect: ToolSideEffect = ToolSideEffect.READ_ONLY
    external: bool = False
    destination_id: str | None = None
    origin: ToolOrigin = ToolOrigin.NATIVE
    replay_policy: ReplayPolicy = ReplayPolicy.RETURN_COMPLETED
    timeout_seconds: float = Field(default=10.0, gt=0, le=300)
    retry_policy: ToolRetryPolicy = Field(default_factory=ToolRetryPolicy)
    idempotent: bool = True
    approval_requirement: ApprovalRequirement = ApprovalRequirement.NEVER
    audit_policy: ToolAuditPolicy = ToolAuditPolicy.METADATA

    @model_validator(mode="after")
    def external_replay_policy(self):
        self.external = self.external or self.origin != ToolOrigin.NATIVE
        if self.external and self.origin == ToolOrigin.NATIVE:
            self.origin = ToolOrigin.INTEGRATION
        if self.side_effect == ToolSideEffect.READ_ONLY:
            # Read handlers own resource authorization, which may change on resume.
            self.replay_policy = ReplayPolicy.REVALIDATE_READ
        elif self.external:
            self.replay_policy = ReplayPolicy.NEVER_RETRY_UNKNOWN
        return self


class ToolExecutionContext(BaseModel):
    user_id: str
    tenant_id: str
    organization_id: str | None = None
    run_id: str
    provider_key: str | None = None
    workflow_id: str | None = None
    permissions: frozenset[str] = frozenset()
    is_admin: bool = False
    approved_action_hashes: frozenset[str] = frozenset()
    correlation_id: str | None = None
    project_id: str | None = None
    document_ids: tuple[str, ...] | None = None
    idempotency_key: str | None = None
    # Bound by a durable ledger so mutating handlers can join its transaction.
    db: Any | None = None


class ToolDescriptor(BaseModel):
    """Discoverable metadata for one registered tool revision.

    This is a read-only projection of ``RegisteredTool``; authorization and
    execution stay in the registry.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    identifier: str
    description: str
    version: int
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    required_permissions: frozenset[str]
    side_effect: ToolSideEffect
    approval_requirement: ApprovalRequirement
    external: bool
    origin: ToolOrigin
    timeout_seconds: float


class ToolApprovalRequest(BaseModel):
    approval_id: str | None = None
    tool_identifier: str
    tool_version: int
    parameters_hash: str
    tenant_id: str
    run_id: str
    expires_at: str


class ToolExecutionResult(BaseModel):
    tool_identifier: str
    tool_version: int
    output: Any
    idempotency_key: str
    attempts: int = 1
    audit_metadata: dict[str, Any] = Field(default_factory=dict)


class ToolApprovalRequired(Exception):
    def __init__(self, request: ToolApprovalRequest):
        super().__init__(f"Approval required for tool {request.tool_identifier}")
        self.request = request


class ToolExecutionDenied(Exception):
    pass


def require_supported_execution(definition: ToolDefinition) -> None:
    if definition.replay_policy == ReplayPolicy.NEVER_RETRY_UNKNOWN or (
        (definition.external or definition.origin != ToolOrigin.NATIVE)
        and definition.side_effect != ToolSideEffect.READ_ONLY
    ):
        raise ToolExecutionDenied(
            "External writes require durable dispatch reconciliation and are disabled"
        )


ToolHandler = Callable[[Any, ToolExecutionContext], Awaitable[Any]]


@dataclass(slots=True)
class RegisteredTool:
    definition: ToolDefinition
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    handler: ToolHandler
    input_schema_override: dict[str, Any] | None = None

    def validate_action(
        self, parameters: dict[str, Any], context: ToolExecutionContext
    ) -> tuple[BaseModel, str]:
        data = TypeAdapter(self.input_model).validate_python(parameters)
        digest = immutable_action_hash(
            tool_identifier=self.definition.identifier,
            tool_version=self.definition.version,
            parameters=data.model_dump(mode="json"),
            tenant_id=context.tenant_id,
            organization_id=context.organization_id,
            run_id=context.run_id,
        )
        return data, digest

    @property
    def input_schema(self) -> dict[str, Any]:
        return (
            self.input_schema_override
            if self.input_schema_override is not None
            else self.input_model.model_json_schema()
        )

    @property
    def output_schema(self) -> dict[str, Any]:
        return self.output_model.model_json_schema()


class ToolRegistryPort(Protocol):
    def get(self, identifier: str, version: int | None = None) -> RegisteredTool: ...

    def schemas(self, identifiers: list[str] | None = None) -> list[dict[str, Any]]: ...


class TypedToolRegistry:
    """Registry that validates input/output and enforces policy at execution."""

    def __init__(self) -> None:
        self._tools: dict[tuple[str, int], RegisteredTool] = {}
        self._latest: dict[str, RegisteredTool] = {}

    def register(
        self,
        definition: ToolDefinition,
        *,
        input_model: type[BaseModel],
        output_model: type[BaseModel],
        handler: ToolHandler,
        input_schema_override: dict[str, Any] | None = None,
    ) -> None:
        key = (definition.identifier, definition.version)
        if key in self._tools:
            raise ValueError(
                f"Tool already registered: {definition.identifier}@{definition.version}"
            )
        self._tools[key] = RegisteredTool(
            definition, input_model, output_model, handler, input_schema_override
        )
        current = self._latest.get(definition.identifier)
        if current is None or definition.version > current.definition.version:
            self._latest[definition.identifier] = self._tools[key]

    def get(self, identifier: str, version: int | None = None) -> RegisteredTool:
        if version is not None:
            tool = self._tools.get((identifier, version))
        else:
            tool = self._latest.get(identifier)
        if tool is None:
            raise KeyError(f"Unknown tool: {identifier}")
        return tool

    def schemas(self, identifiers: list[str] | None = None) -> list[dict[str, Any]]:
        allowed = set(identifiers) if identifiers is not None else None
        tools = [
            tool
            for tool in self._latest.values()
            if allowed is None or tool.definition.identifier in allowed
        ]
        return [
            {
                "name": tool.definition.identifier,
                "description": tool.definition.description,
                "parameters": tool.input_schema,
                "version": tool.definition.version,
            }
            for tool in sorted(tools, key=lambda item: item.definition.identifier)
        ]

    def registered_identifiers(self) -> list[str]:
        return sorted(self._latest)

    def descriptors(self, identifiers: list[str] | None = None) -> list[ToolDescriptor]:
        """Return permission-neutral metadata for discovery and evaluation."""

        keys = set(identifiers) if identifiers is not None else set(self._latest)
        tools = sorted(
            (self._latest[key] for key in keys if key in self._latest),
            key=lambda item: item.definition.identifier,
        )
        return [
            ToolDescriptor(
                identifier=tool.definition.identifier,
                description=tool.definition.description,
                version=tool.definition.version,
                input_schema=tool.input_schema,
                output_schema=tool.output_schema,
                required_permissions=tool.definition.required_permissions,
                side_effect=tool.definition.side_effect,
                approval_requirement=tool.definition.approval_requirement,
                external=tool.definition.external,
                origin=tool.definition.origin,
                timeout_seconds=tool.definition.timeout_seconds,
            )
            for tool in tools
        ]

    def authorize(
        self, identifier: str, context: ToolExecutionContext, version: int | None = None
    ) -> RegisteredTool:
        tool = self.get(identifier, version)
        definition = tool.definition
        require_supported_execution(definition)
        if definition.allowed_tenants and context.tenant_id not in definition.allowed_tenants:
            raise ToolExecutionDenied("Tool is not available for this tenant")
        if not definition.required_permissions.issubset(context.permissions):
            raise ToolExecutionDenied("Tool permission denied")
        return tool

    async def execute(
        self,
        identifier: str,
        parameters: dict[str, Any],
        context: ToolExecutionContext,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> ToolExecutionResult:
        tool = self.authorize(identifier, context, version)
        definition = tool.definition
        validated_input, parameters_hash = tool.validate_action(parameters, context)
        if (
            definition.approval_requirement != ApprovalRequirement.NEVER
            and parameters_hash not in context.approved_action_hashes
        ):
            raise ToolApprovalRequired(
                ToolApprovalRequest(
                    tool_identifier=identifier,
                    tool_version=definition.version,
                    parameters_hash=parameters_hash,
                    tenant_id=context.tenant_id,
                    run_id=context.run_id,
                    expires_at="pending",
                )
            )
        key = idempotency_key or parameters_hash
        context.idempotency_key = key
        output = await tool.handler(validated_input, context)
        validated_output = TypeAdapter(tool.output_model).validate_python(output)
        return ToolExecutionResult(
            tool_identifier=identifier,
            tool_version=definition.version,
            output=validated_output.model_dump(mode="json"),
            idempotency_key=key,
            audit_metadata={
                "side_effect": definition.side_effect.value,
                "audit_policy": definition.audit_policy.value,
                "parameters_hash": parameters_hash,
            },
        )


def immutable_action_hash(
    *,
    tool_identifier: str,
    tool_version: int,
    parameters: dict[str, Any],
    tenant_id: str,
    run_id: str,
    organization_id: str | None = None,
) -> str:
    payload = {
        "tool_identifier": tool_identifier,
        "tool_version": tool_version,
        "parameters": parameters,
        "tenant_id": tenant_id,
        "organization_id": organization_id,
        "run_id": run_id,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(slots=True)
class AgentRunState:
    run_id: str
    organization_id: str | None = None
    processing_policy: str | None = None
    internal_data_seen: bool = False
    external_destination_id: str | None = None
    provenance_labels: list[str] = field(default_factory=list)
    checkpoint_sequence: int = 0
    status: str = "running"
    step: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_micros: int = 0
    elapsed_ms: int = 0
    messages: list[dict[str, Any]] = field(default_factory=list)
    last_error: str | None = None
    last_error_kind: str | None = None
    last_error_reason: str | None = None
    last_error_retryable: bool | None = None
    approval: ToolApprovalRequest | None = None
    pending_tool_call: dict[str, Any] | None = None
    pending_tool_calls: list[dict[str, Any]] = field(default_factory=list)
    # Exact tool identifiers and versions exposed to the model for this run.
    # Approval resumption re-authorizes these revisions instead of re-running
    # prompt-scored discovery from an empty message.
    selected_tools: list[dict[str, Any]] = field(default_factory=list)
    completed_tool_call_ids: list[str] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    output_text: str | None = None
    output_json: dict[str, Any] | None = None

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens
