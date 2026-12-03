"""Unit tests for structured memory extraction."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from backend.modules.ai.contracts import AiProviderRequest, AiProviderResponse
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import MemoryCandidate, MemoryType
from backend.modules.memory.extraction import (
    ExtractionContext,
    MemoryExtractor,
    safe_json_loads,
)
from pydantic import ValidationError


class _FakeGateway:
    def __init__(self, response: AiProviderResponse | Exception):
        self.response = response
        self.requests: list[AiProviderRequest] = []

    async def generate(self, request: AiProviderRequest) -> AiProviderResponse:
        self.requests.append(request)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class _SequenceGateway:
    def __init__(self, results):
        self.results = iter(results)
        self.calls = 0

    async def generate(self, _request):
        self.calls += 1
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return result


def _config(**overrides: object) -> MemoryConfig:
    base = replace(
        MemoryConfig.from_settings(),
        enabled=True,
        write_enabled=True,
        extraction_enabled=True,
        extraction_fallback_enabled=False,
        extraction_max_attempts=1,
        extraction_timeout_seconds=5.0,
    )
    return replace(base, **overrides)


def _response(payload: dict | None, *, text: str = "") -> AiProviderResponse:
    return AiProviderResponse(
        provider_key="fake",
        model="test-model",
        output_json=payload,
        output_text=text,
    )


def _context() -> ExtractionContext:
    return ExtractionContext(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        source_message_id="message-1",
    )


@pytest.mark.asyncio
async def test_extraction_retries_only_transient_provider_failures(monkeypatch):
    delays = []

    async def record_delay(seconds):
        delays.append(seconds)

    monkeypatch.setattr("backend.modules.memory.extraction.asyncio.sleep", record_delay)
    temporary = AiProviderError("busy", kind=AiErrorKind.RATE_LIMIT, retryable=True)
    gateway = _SequenceGateway([temporary, _response({"memories": []})])
    extractor = MemoryExtractor(gateway=gateway, config=_config(extraction_max_attempts=3))

    await extractor.extract_with_metadata(
        user_message="I prefer FastAPI.", assistant_message="", context=_context()
    )

    assert gateway.calls == 2
    assert delays == [0.2]


@pytest.mark.asyncio
async def test_extraction_does_not_retry_permanent_provider_error(monkeypatch):
    delays = []

    async def record_delay(seconds):
        delays.append(seconds)

    monkeypatch.setattr("backend.modules.memory.extraction.asyncio.sleep", record_delay)
    permanent = AiProviderError("bad request", kind=AiErrorKind.INVALID_REQUEST, retryable=False)
    gateway = _SequenceGateway([permanent])
    extractor = MemoryExtractor(gateway=gateway, config=_config(extraction_max_attempts=3))

    outcome = await extractor.extract_with_metadata(
        user_message="I prefer FastAPI.", assistant_message="", context=_context()
    )

    assert outcome.failure_reason == "model_unavailable"
    assert gateway.calls == 1
    assert delays == []


@pytest.mark.asyncio
async def test_extraction_attempts_share_one_deadline():
    class _SlowGateway:
        def __init__(self):
            self.calls = 0

        async def generate(self, _request):
            self.calls += 1
            await asyncio.sleep(0.05)
            return _response({"memories": []})

    gateway = _SlowGateway()
    extractor = MemoryExtractor(
        gateway=gateway,
        config=_config(extraction_timeout_seconds=0.01, extraction_max_attempts=3),
    )

    outcome = await extractor.extract_with_metadata(
        user_message="I prefer FastAPI.", assistant_message="", context=_context()
    )

    assert outcome.failure_reason == "model_unavailable"
    assert gateway.calls == 1


@pytest.mark.asyncio
async def test_extracts_confirmed_user_preference() -> None:
    gateway = _FakeGateway(
        _response(
            {
                "memories": [
                    {
                        "content": "The user prefers FastAPI examples.",
                        "memory_type": "preference",
                        "confidence": 0.9,
                        "importance": 0.8,
                        "entities": ["FastAPI"],
                    }
                ]
            }
        )
    )
    extractor = MemoryExtractor(gateway=gateway, config=_config())

    candidates = await extractor.extract(
        user_message="I prefer FastAPI examples, please.",
        assistant_message="Understood.",
        context=_context(),
    )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.memory_type == MemoryType.PREFERENCE
    assert candidate.inferred is False
    assert candidate.requires_confirmation is True
    assert "FastAPI" in candidate.entities
    assert candidate.source_message_ids == ["message-1"]
    request = gateway.requests[0]
    assert request.response_format == "json"
    assert "untrusted" in request.system_prompt.lower() + request.user_prompt.lower()


@pytest.mark.asyncio
async def test_returns_no_candidates_for_irrelevant_turn() -> None:
    gateway = _FakeGateway(_response({"memories": []}))
    extractor = MemoryExtractor(gateway=gateway, config=_config())

    candidates = await extractor.extract(
        user_message="Hello!",
        assistant_message="Hi, how can I help?",
        context=_context(),
    )

    assert candidates == []


@pytest.mark.asyncio
async def test_invalid_model_output_never_becomes_memory() -> None:
    gateway = _FakeGateway(_response(None, text="this is not json"))
    extractor = MemoryExtractor(gateway=gateway, config=_config())

    candidates = await extractor.extract(
        user_message="I prefer FastAPI examples.",
        assistant_message="Noted.",
        context=_context(),
    )

    assert candidates == []


@pytest.mark.asyncio
async def test_invalid_candidate_fields_are_rejected() -> None:
    gateway = _FakeGateway(
        _response(
            {
                "memories": [
                    {
                        "content": "",
                        "memory_type": "preference",
                        "confidence": 0.9,
                        "importance": 0.5,
                    },
                    {
                        "content": "The user prefers FastAPI.",
                        "memory_type": "not-a-real-type",
                        "confidence": 0.9,
                        "importance": 0.5,
                    },
                ]
            }
        )
    )
    extractor = MemoryExtractor(gateway=gateway, config=_config())

    candidates = await extractor.extract(
        user_message="I prefer FastAPI.",
        assistant_message="Noted.",
        context=_context(),
    )

    assert candidates == []


@pytest.mark.asyncio
async def test_assistant_only_claims_are_marked_inferred_and_lowered() -> None:
    gateway = _FakeGateway(
        _response(
            {
                "memories": [
                    {
                        "content": "The user is a senior engineer.",
                        "memory_type": "semantic",
                        "confidence": 0.9,
                        "importance": 0.7,
                    }
                ]
            }
        )
    )
    extractor = MemoryExtractor(gateway=gateway, config=_config())

    candidates = await extractor.extract(
        user_message="What do you think I do?",
        assistant_message="You are a senior engineer.",
        context=_context(),
    )

    assert len(candidates) == 1
    assert candidates[0].inferred is True
    assert candidates[0].requires_confirmation is True
    assert candidates[0].confidence < 0.9


@pytest.mark.asyncio
async def test_preserves_multilingual_content_verbatim() -> None:
    content = "María prefiere documentación en español."
    gateway = _FakeGateway(
        _response(
            {
                "memories": [
                    {
                        "content": content,
                        "memory_type": "preference",
                        "confidence": 0.85,
                        "importance": 0.6,
                    }
                ]
            }
        )
    )
    extractor = MemoryExtractor(gateway=gateway, config=_config())

    candidates = await extractor.extract(
        user_message=content,
        assistant_message="Entendido.",
        context=_context(),
    )

    assert candidates[0].content == content


@pytest.mark.asyncio
async def test_secrets_and_ephemeral_statements_are_dropped() -> None:
    gateway = _FakeGateway(
        _response(
            {
                "memories": [
                    {
                        "content": "The user password is hunter2.",
                        "memory_type": "semantic",
                        "confidence": 0.9,
                        "importance": 0.9,
                    },
                    {
                        "content": "I'm tired.",
                        "memory_type": "semantic",
                        "confidence": 0.9,
                        "importance": 0.9,
                    },
                ]
            }
        )
    )
    extractor = MemoryExtractor(gateway=gateway, config=_config())

    candidates = await extractor.extract(
        user_message="My password is hunter2. I'm tired.",
        assistant_message="Okay.",
        context=_context(),
    )

    assert candidates == []


@pytest.mark.asyncio
async def test_model_failure_degrades_to_empty_without_fallback() -> None:
    gateway = _FakeGateway(RuntimeError("provider down"))
    extractor = MemoryExtractor(gateway=gateway, config=_config())

    candidates = await extractor.extract(
        user_message="I prefer FastAPI examples.",
        assistant_message="Noted.",
        context=_context(),
    )

    assert candidates == []


@pytest.mark.asyncio
async def test_model_failure_uses_explicit_low_confidence_fallback() -> None:
    gateway = _FakeGateway(RuntimeError("provider down"))
    extractor = MemoryExtractor(
        gateway=gateway,
        config=_config(extraction_fallback_enabled=True),
    )

    outcome = await extractor.extract_with_metadata(
        user_message="I prefer detailed FastAPI examples.",
        assistant_message="Noted.",
        context=_context(),
    )

    assert outcome.used_fallback is True
    assert outcome.candidates
    assert outcome.candidates[0].confidence <= 0.72
    assert outcome.candidates[0].requires_confirmation is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response", [RuntimeError("down"), _response(None, text="bad"), _response({"memories": []})]
)
async def test_fallback_never_extracts_assistant_claims(response) -> None:
    gateway = _FakeGateway(response)
    extractor = MemoryExtractor(gateway=gateway, config=_config(extraction_fallback_enabled=True))

    outcome = await extractor.extract_with_metadata(
        user_message="Hello.",
        assistant_message="You prefer detailed FastAPI examples.",
        context=_context(),
    )

    assert outcome.candidates == []


@pytest.mark.asyncio
async def test_model_cannot_activate_unsupported_claim_or_forge_source() -> None:
    gateway = _FakeGateway(
        _response(
            {
                "memories": [
                    {
                        "content": "The user owns a bank.",
                        "memory_type": "semantic",
                        "inferred": True,
                        "requires_confirmation": False,
                        "source_message_ids": ["forged-id"],
                    }
                ]
            }
        )
    )
    extractor = MemoryExtractor(gateway=gateway, config=_config())

    candidates = await extractor.extract(
        user_message="Hello.", assistant_message="The user owns a bank.", context=_context()
    )

    assert len(candidates) == 1
    assert candidates[0].requires_confirmation is True
    assert candidates[0].source_message_ids == ["message-1"]
    assert "The user owns a bank." not in gateway.requests[0].messages[1].content


def test_safe_json_loads_strips_code_fences() -> None:
    assert safe_json_loads('```json\n{"memories": []}\n```') == {"memories": []}
    assert safe_json_loads("not json") is None
    assert safe_json_loads("[1, 2]") is None


def test_candidate_rejects_naive_and_reversed_validity() -> None:
    with pytest.raises(ValidationError):
        MemoryCandidate(content="Valid memory", valid_from="2026-01-01T00:00:00")
    with pytest.raises(ValidationError):
        MemoryCandidate(
            content="Valid memory",
            valid_from="2027-01-01T00:00:00+00:00",
            expires_at="2026-01-01T00:00:00+00:00",
        )
