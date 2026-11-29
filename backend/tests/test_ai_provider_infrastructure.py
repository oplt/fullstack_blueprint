from __future__ import annotations

import asyncio
import json
import unittest

import pytest

from backend.core.config import settings
from backend.modules.ai.contracts import (
    AiCapability,
    AiMessage,
    AiMessageRole,
    AiProviderRequest,
    AiRunStartedEvent,
    AiTaskType,
    AiTextDeltaEvent,
)
from backend.modules.ai.errors import AiErrorKind, AiProviderError, classify_http_status
from backend.modules.ai.providers import LocalHeuristicProvider
from backend.modules.ai.providers.openai import OpenAICompatibleProvider, OpenAIProvider
from backend.modules.ai.routing import ModelRegistry, ModelSpec, RoutingPolicy, estimate_cost_micros
from backend.modules.ai.streaming import AiStreamingService, sse_encode
from backend.modules.rag.prompts import _default_model_name


class AiRoutingTests(unittest.TestCase):
    pytestmark = pytest.mark.provider_resilience

    def test_routing_is_deterministic_and_respects_capabilities(self) -> None:
        registry = ModelRegistry(
            (
                ModelSpec(
                    provider_key="slow",
                    model_id="expensive",
                    label="Expensive",
                    capabilities=frozenset({AiCapability.TEXT, AiCapability.STREAMING}),
                    context_window=1000,
                    max_output_tokens=100,
                    input_cost_per_million=10,
                    output_cost_per_million=10,
                    reliability_score=100,
                ),
                ModelSpec(
                    provider_key="fast",
                    model_id="cheap",
                    label="Cheap",
                    capabilities=frozenset({AiCapability.TEXT, AiCapability.STREAMING}),
                    context_window=1000,
                    max_output_tokens=100,
                    input_cost_per_million=1,
                    output_cost_per_million=1,
                    reliability_score=90,
                ),
            )
        )

        selected = registry.route(
            AiTaskType.GENERATION,
            policy=RoutingPolicy(required_capabilities=frozenset({AiCapability.STREAMING})),
        )

        self.assertEqual(selected.key, "fast:cheap")
        self.assertEqual(estimate_cost_micros(selected, input_tokens=1000, output_tokens=500), 0)

    def test_provider_statuses_are_classified_without_response_body_leaks(self) -> None:
        self.assertEqual(classify_http_status(429), (AiErrorKind.RATE_LIMIT, True))
        self.assertEqual(classify_http_status(401), (AiErrorKind.AUTHENTICATION, False))
        self.assertEqual(classify_http_status(422), (AiErrorKind.INVALID_REQUEST, False))


class AiProviderAndStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_stream_enforces_overall_timeout(self) -> None:
        class BlockingProvider(LocalHeuristicProvider):
            async def stream_contract(self, request):
                yield AiRunStartedEvent(
                    run_id="run-1", sequence=0, provider_key="local", model=request.model
                )
                await asyncio.Event().wait()

        request = AiProviderRequest(
            model="local-heuristic",
            messages=[AiMessage(role=AiMessageRole.USER, content="Hello")],
            metadata={"run_id": "run-1"},
            timeout_seconds=0.01,
        )

        async def consume() -> None:
            async for _ in AiStreamingService(heartbeat_seconds=0.001).stream(
                BlockingProvider(), request
            ):
                pass

        with self.assertRaises(AiProviderError) as error:
            await asyncio.wait_for(consume(), timeout=0.5)
        self.assertEqual(error.exception.kind, AiErrorKind.TIMEOUT)

    async def test_stream_rejects_provider_output_over_the_configured_budget(self) -> None:
        class OversizedProvider(LocalHeuristicProvider):
            async def stream_contract(self, request):
                yield AiRunStartedEvent(
                    run_id="run-1", sequence=0, provider_key="local", model=request.model
                )
                yield AiTextDeltaEvent(run_id="run-1", sequence=1, delta="123456789")

        request = AiProviderRequest(
            model="local-heuristic",
            messages=[AiMessage(role=AiMessageRole.USER, content="Hello")],
            metadata={"run_id": "run-1"},
            max_output_tokens=1,
        )

        with self.assertRaises(AiProviderError) as error:
            async for _ in AiStreamingService(heartbeat_seconds=60).stream(
                OversizedProvider(), request
            ):
                pass

        self.assertEqual(error.exception.kind, AiErrorKind.BUDGET_EXCEEDED)

    async def test_local_structured_output_uses_application_contract(self) -> None:
        request = AiProviderRequest(
            model="local-heuristic",
            messages=[
                AiMessage(role=AiMessageRole.SYSTEM, content="Return JSON."),
                AiMessage(role=AiMessageRole.USER, content="Answer."),
            ],
            response_format="json",
        )

        response = await LocalHeuristicProvider().generate_contract(request)

        self.assertTrue(response.output_json)
        self.assertEqual(
            response.usage.total_tokens, response.usage.input_tokens + response.usage.output_tokens
        )
        self.assertIsNotNone(response.provider_request_id)

    async def test_stream_is_versioned_and_emits_completion(self) -> None:
        request = AiProviderRequest(
            model="local-heuristic",
            messages=[AiMessage(role=AiMessageRole.USER, content="Hello")],
            metadata={"run_id": "run-1"},
        )
        events = [
            event
            async for event in AiStreamingService(heartbeat_seconds=60).stream(
                LocalHeuristicProvider(), request
            )
        ]

        self.assertEqual(events[0].type, "run.started")
        self.assertEqual(events[-1].type, "run.completed")
        self.assertTrue(all(event.protocol_version == "1" for event in events))

    async def test_stream_cancellation_closes_the_provider_iterator(self) -> None:
        class BlockingProvider(LocalHeuristicProvider):
            async def stream_contract(self, request):
                yield AiRunStartedEvent(
                    run_id="run-1", sequence=0, provider_key="local", model=request.model
                )
                await asyncio.Event().wait()

        request = AiProviderRequest(
            model="local-heuristic",
            messages=[AiMessage(role=AiMessageRole.USER, content="Hello")],
            metadata={"run_id": "run-1"},
        )

        task = asyncio.create_task(self._collect_stream(BlockingProvider(), request))
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    @staticmethod
    async def _collect_stream(provider, request):
        return [
            event
            async for event in AiStreamingService(heartbeat_seconds=60).stream(provider, request)
        ]

    def test_sse_encoding_is_json_and_protocol_stable(self) -> None:
        encoded = sse_encode(
            AiRunStartedEvent(run_id="run-1", sequence=0, provider_key="local", model="local")
        )
        payload = json.loads(encoded.split("data: ", 1)[1].strip())

        self.assertEqual(encoded.splitlines()[0], "event: run.started")
        self.assertEqual(payload["protocol_version"], "1")
        self.assertEqual(payload["run_id"], "run-1")


class _FakeStreamResponse:
    status_code = 200

    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _FakeStreamClient:
    def __init__(self, lines: list[str]) -> None:
        self._lines = lines
        self.payload: dict | None = None

    def stream(self, _method: str, _path: str, *, headers, json):
        del headers
        self.payload = json
        return _FakeStreamResponse(self._lines)


def test_chat_completions_stream_emits_completion_with_usage() -> None:
    async def run():
        provider = OpenAICompatibleProvider()
        provider.api_key = "ollama"
        provider.api_mode = "chat_completions"
        client = _FakeStreamClient(
            [
                'data: {"id":"chat-1","choices":[{"delta":{"content":"Hel"},'
                '"finish_reason":null}]}',
                'data: {"id":"chat-1","choices":[{"delta":{"content":"lo"},'
                '"finish_reason":"stop"}],"usage":{"prompt_tokens":7,'
                '"completion_tokens":2}}',
                "data: [DONE]",
            ]
        )
        provider._client = lambda: client
        request = AiProviderRequest(
            model="qwen3.5:4b",
            messages=[AiMessage(role=AiMessageRole.USER, content="Hi")],
            metadata={"run_id": "run-1"},
        )
        return [event async for event in provider.stream_contract(request)]

    events = asyncio.run(run())
    assert [event.type for event in events] == [
        "run.started",
        "text.delta",
        "text.delta",
        "run.completed",
    ]
    assert events[-1].response.output_text == "Hello"
    assert events[-1].response.finish_reason == "stop"
    assert events[-1].response.usage.input_tokens == 7
    assert events[-1].response.usage.output_tokens == 2


def test_compatible_api_mode_is_independent(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_OPENAI_API_MODE", "responses")
    monkeypatch.setattr(settings, "AI_COMPATIBLE_API_MODE", "chat_completions")
    assert OpenAIProvider().api_mode == "responses"
    assert OpenAICompatibleProvider().api_mode == "chat_completions"


def test_rag_prompt_default_model_for_compatible_provider(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_COMPATIBLE_DEFAULT_MODEL", "qwen3.5:4b")
    assert _default_model_name("openai_compatible") == "qwen3.5:4b"
