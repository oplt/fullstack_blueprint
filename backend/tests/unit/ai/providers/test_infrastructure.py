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
    AiToolCall,
)
from backend.modules.ai.errors import AiErrorKind, AiProviderError, classify_http_status
from backend.modules.ai.providers import AiProviderRegistry, LocalHeuristicProvider
from backend.modules.ai.providers.common import validate_embedding_response
from backend.modules.ai.providers.openai import (
    OpenAICompatibleProvider,
    OpenAIProvider,
    _openai_messages,
    _openai_responses_input,
)
from backend.modules.ai.routing import (
    ModelRegistry,
    ModelSpec,
    RoutingPolicy,
    estimate_cost_micros,
)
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


def test_ollama_native_json_disables_thinking(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_COMPATIBLE_OLLAMA_NATIVE_JSON", True)
    monkeypatch.setattr(settings, "AI_COMPATIBLE_BASE_URL", "http://127.0.0.1:11434/v1")
    provider = OpenAICompatibleProvider()
    captured = {}

    async def fake_post(path, _request, payload):
        captured.update(path=path, payload=payload)
        return {
            "message": {"content": '{"summary":"ok"}'},
            "prompt_eval_count": 10,
            "eval_count": 4,
            "done_reason": "stop",
        }

    provider._post_json = fake_post
    request = AiProviderRequest(
        model="qwen3.5:4b",
        messages=[AiMessage(role=AiMessageRole.USER, content="Hello")],
        response_format="json",
        structured_schema={"type": "object"},
        max_output_tokens=128,
    )
    result = asyncio.run(provider.generate_contract(request))
    assert captured["path"] == "http://127.0.0.1:11434/api/chat"
    assert captured["payload"]["think"] is False
    assert captured["payload"]["format"] == {"type": "object"}
    assert captured["payload"]["options"]["num_predict"] == 128
    assert result.output_json == {"summary": "ok"}


def test_rag_prompt_default_model_for_compatible_provider(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_COMPATIBLE_DEFAULT_MODEL", "qwen3.5:4b")
    assert _default_model_name("openai_compatible") == "qwen3.5:4b"


def _ollama_request() -> AiProviderRequest:
    return AiProviderRequest(
        model="qwen3.5:4b",
        messages=[AiMessage(role=AiMessageRole.USER, content="Hi")],
        metadata={"run_id": "run-1"},
    )


def _collect_chat(lines: list[str]):
    async def run():
        provider = OpenAICompatibleProvider()
        provider.api_key = "ollama"
        provider.api_mode = "chat_completions"
        provider._client = lambda: _FakeStreamClient(lines)
        return [event async for event in provider.stream_contract(_ollama_request())]

    return asyncio.run(run())


def test_chat_stream_unexpected_eof_fails() -> None:
    with pytest.raises(AiProviderError):
        _collect_chat(['data: {"choices":[{"delta":{"content":"partial"}}]}'])


def test_chat_stream_empty_stream_fails() -> None:
    with pytest.raises(AiProviderError):
        _collect_chat(["data: [DONE]"])


def test_chat_stream_provider_error_event_fails() -> None:
    with pytest.raises(AiProviderError):
        _collect_chat(['data: {"error":{"message":"boom"}}'])


def test_chat_stream_marks_output_length_truncation() -> None:
    events = _collect_chat(
        [
            'data: {"choices":[{"delta":{"content":"partial"},"finish_reason":"length"}]}',
            "data: [DONE]",
        ]
    )
    assert events[-1].type == "run.completed"
    assert events[-1].response.finish_reason == "length"
    assert events[-1].response.raw_metadata["truncated"] is True


def test_responses_stream_requires_completed_event() -> None:
    async def run(lines):
        provider = OpenAIProvider()
        provider.api_key = "test"
        provider.api_mode = "responses"
        provider._client = lambda: _FakeStreamClient(lines)
        return [event async for event in provider.stream_contract(_ollama_request())]

    with pytest.raises(AiProviderError):
        asyncio.run(run(['data: {"type":"response.output_text.delta","delta":"partial"}']))
    events = asyncio.run(
        run(
            [
                'data: {"type":"response.output_text.delta","delta":"full"}',
                'data: {"type":"response.completed","response":{"id":"resp-1",'
                '"output_text":"full answer","usage":{"input_tokens":3,"output_tokens":4}}}',
            ]
        )
    )
    assert [event.type for event in events] == ["run.started", "text.delta", "run.completed"]
    assert events[-1].response.output_text == "full answer"


def test_model_registry_defaults_follow_runtime_configuration(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_MODEL_REGISTRY_JSON", "")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(settings, "AI_COMPATIBLE_BASE_URL", "")
    assert [spec.key for spec in ModelRegistry().all()] == [f"local:{settings.AI_LOCAL_MODEL_NAME}"]

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
    keys = {spec.key for spec in ModelRegistry().all()}
    assert f"openai:{settings.OPENAI_DEFAULT_MODEL}" in keys
    assert f"openai:{settings.OPENAI_EMBEDDING_MODEL}" in keys

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "anthropic-test")
    keys = {spec.key for spec in ModelRegistry().all()}
    assert f"anthropic:{settings.ANTHROPIC_DEFAULT_MODEL}" in keys

    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(settings, "AI_COMPATIBLE_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(settings, "AI_COMPATIBLE_DEFAULT_MODEL", "custom-gen")
    monkeypatch.setattr(settings, "AI_COMPATIBLE_EMBEDDING_MODEL", "custom-embed")
    keys = {spec.key for spec in ModelRegistry().all()}
    assert "openai_compatible:custom-gen" in keys
    assert "openai_compatible:custom-embed" in keys


def test_model_registry_respects_explicit_empty_specs() -> None:
    registry = ModelRegistry(())
    assert registry.all() == ()
    with pytest.raises(AiProviderError):
        registry.get("local", settings.AI_LOCAL_MODEL_NAME)


def test_invalid_model_registry_configuration_fails_closed(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_MODEL_REGISTRY_JSON", "not-json")
    with pytest.raises(AiProviderError):
        ModelRegistry()


def test_openai_wire_format_preserves_tool_call_history() -> None:
    request = AiProviderRequest(
        model="qwen3.5:4b",
        messages=[
            AiMessage(
                role=AiMessageRole.ASSISTANT,
                content="",
                tool_calls=[AiToolCall(id="call-1", name="projects.list", arguments={"x": 1})],
            ),
            AiMessage(
                role=AiMessageRole.TOOL,
                content='{"ok":true}',
                tool_call_id="call-1",
            ),
        ],
    )
    chat = _openai_messages(request)
    assert chat[0]["tool_calls"][0]["id"] == "call-1"
    assert chat[0]["tool_calls"][0]["function"]["arguments"] == '{"x": 1}'
    assert chat[1]["tool_call_id"] == "call-1"
    responses = _openai_responses_input(request)
    assert any(item.get("type") == "function_call" for item in responses)
    assert any(item.get("type") == "function_call_output" for item in responses)


def test_embedding_response_validation_reorders_by_index_and_rejects_duplicates() -> None:
    vectors = validate_embedding_response(
        {"data": [{"index": 1, "embedding": [0.2, 0.3]}, {"index": 0, "embedding": [0.1, 0.2]}]},
        expected_count=2,
        provider_key="test",
        expected_dimensions=2,
    )
    assert vectors == [[0.1, 0.2], [0.2, 0.3]]
    with pytest.raises(AiProviderError):
        validate_embedding_response(
            {"data": [{"index": 0, "embedding": [0.1]}, {"index": 0, "embedding": [0.2]}]},
            expected_count=2,
            provider_key="test",
        )


@pytest.mark.asyncio
async def test_provider_connection_discovery_caches_local_result() -> None:
    registry = AiProviderRegistry()
    result = await registry.test_connection("local")
    assert result["reachable"] is True
    assert result["configured_model_installed"] is True
    assert settings.AI_LOCAL_MODEL_NAME in result["models"]
    assert result["latency_ms"] is not None
