from unittest.mock import AsyncMock

import pytest
from backend.modules.agents.contracts import (
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolOrigin,
    ToolSideEffect,
    TypedToolRegistry,
)
from pydantic import BaseModel


class Payload(BaseModel):
    value: str


@pytest.mark.asyncio
async def test_registry_rejects_external_write_even_without_runtime():
    registry = TypedToolRegistry()
    handler = AsyncMock(return_value={"value": "executed"})
    registry.register(
        ToolDefinition(
            identifier="external.write",
            origin=ToolOrigin.MCP,
            side_effect=ToolSideEffect.DATA_MODIFYING,
        ),
        handler=handler,
        input_model=Payload,
        output_model=Payload,
    )
    with pytest.raises(ToolExecutionDenied, match="External writes"):
        await registry.execute(
            "external.write",
            {"value": "example"},
            ToolExecutionContext(user_id="owner", tenant_id="owner", run_id="run"),
        )
    handler.assert_not_awaited()
