"""Local runtime benchmark harness for the assistant execution path.

This measures deterministic orchestration overhead and tool-schema size. It is
not a provider TTFT/latency or production capacity claim; run the live harness
with a configured provider for model timing.
"""

from __future__ import annotations

import json
from time import perf_counter

import pytest
from backend.modules.agents.contracts import ToolDefinition, TypedToolRegistry
from backend.modules.agents.runtime import AgentDefinitionConfig, AgentRuntime
from backend.modules.ai.contracts import AiMessage, AiMessageRole, AiProviderResponse
from pydantic import BaseModel


class EchoInput(BaseModel):
    value: str


class EchoOutput(BaseModel):
    value: str


class FixedProvider:
    def __init__(self) -> None:
        self.requests = []

    async def generate_contract(self, request):
        self.requests.append(request)
        return AiProviderResponse(provider_key="local", model=request.model, output_text="ok")


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = round((percentile / 100) * (len(ordered) - 1))
    return ordered[max(0, min(len(ordered) - 1, index))]


@pytest.mark.asyncio
async def test_assistant_no_tool_runtime_latency_and_schema_tokens(record_property):
    registry = TypedToolRegistry()
    for index in range(16):
        registry.register(
            ToolDefinition(identifier=f"test.read_{index}", description="Read a bounded record."),
            input_model=EchoInput,
            output_model=EchoOutput,
            handler=lambda payload, _context: EchoOutput(value=payload.value),
        )
    definition = AgentDefinitionConfig(
        key="bench",
        name="Bench",
        model_name="local",
        tool_ids=[f"test.read_{index}" for index in range(16)],
        max_tokens=16_000,
    )
    provider = FixedProvider()
    runtime = AgentRuntime(provider=provider, tools=registry)
    latencies: list[float] = []
    for _ in range(30):
        started = perf_counter()
        state, _response = await runtime.run(
            definition,
            run_id="bench-run",
            user_id="user-1",
            tenant_id="user-1",
            messages=[AiMessage(role=AiMessageRole.USER, content="hello")],
        )
        latencies.append((perf_counter() - started) * 1000)
        assert state.status == "completed"
    schema_bytes = len(
        json.dumps(registry.schemas(definition.tool_ids), ensure_ascii=False).encode("utf-8")
    )
    record_property("runtime_p50_ms", round(_percentile(latencies, 50), 3))
    record_property("runtime_p95_ms", round(_percentile(latencies, 95), 3))
    record_property("runtime_p99_ms", round(_percentile(latencies, 99), 3))
    record_property("tool_schema_bytes_16", schema_bytes)
    assert _percentile(latencies, 95) < 100
    assert schema_bytes < 64 * 1024
