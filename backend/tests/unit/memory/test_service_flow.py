"""Service-level tests for the semantic memory flow (no database required)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.ai.contracts import AiProviderRequest, AiProviderResponse
from backend.modules.memory import service as service_module
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.consolidation import MemoryConsolidator
from backend.modules.memory.domain import (
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemoryType,
)
from backend.modules.memory.extraction import MemoryExtractor
from backend.modules.memory.policies import MemoryPolicyService
from backend.modules.memory.service import MemoryService


class _FakeGateway:
    def __init__(self, payload: dict):
        self.payload = payload

    async def generate(self, request: AiProviderRequest) -> AiProviderResponse:  # noqa: ARG002
        return AiProviderResponse(
            provider_key="fake",
            model="test-model",
            output_json=self.payload,
        )


class _FakeMem0:
    def __init__(self, *, existing: list[MemoryItem] | None = None):
        self.existing = existing or []
        self.added: list[dict] = []
        self.get_all_calls: list[dict] = []

    async def add(self, **kwargs):
        self.added.append(kwargs)
        return {"id": f"memory-{len(self.added)}"}

    async def get_all(self, **kwargs):
        self.get_all_calls.append(kwargs)
        return list(self.existing)

    async def delete(self, memory_id: str) -> None:  # noqa: ARG002
        return None


def _config(**overrides: object) -> MemoryConfig:
    base = replace(
        MemoryConfig.from_settings(),
        enabled=True,
        write_enabled=True,
        audit_enabled=False,
        min_confidence=0.65,
        extraction_enabled=True,
        extraction_fallback_enabled=False,
        consolidation_enabled=False,
        entity_extraction_enabled=True,
    )
    return replace(base, **overrides)


def _registry_row(*, memory_id: str = "existing-1", status: str = "active"):
    return SimpleNamespace(
        external_memory_id=memory_id,
        user_id="user-1",
        project_id=None,
        memory_level="user",
        agent_id="default",
        run_id=None,
        scope=None,
        expires_at=None,
        status=status,
    )


def _service(
    monkeypatch: pytest.MonkeyPatch,
    *,
    payload: dict,
    config: MemoryConfig | None = None,
    mem0: _FakeMem0 | None = None,
    existing_rows: list | None = None,
) -> tuple[MemoryService, _FakeMem0]:
    resolved_config = config or _config()
    service = object.__new__(MemoryService)
    service.config = resolved_config
    service.db = SimpleNamespace(commit=AsyncMock())
    service.policy = MemoryPolicyService(resolved_config.min_confidence)
    service.extractor = MemoryExtractor(gateway=_FakeGateway(payload), config=resolved_config)
    service.consolidator = MemoryConsolidator(dedup_threshold=resolved_config.dedup_threshold)
    fake_mem0 = mem0 or _FakeMem0()
    service.mem0 = fake_mem0
    service.registry_repo = SimpleNamespace(
        find_active_by_content_hash=AsyncMock(return_value=None),
        get_active_by_external_ids=AsyncMock(return_value=existing_rows or []),
        register=AsyncMock(),
        mark_superseded=AsyncMock(),
    )
    service.audit_repo = SimpleNamespace(log_operation=AsyncMock())
    service.project_access = SimpleNamespace(
        filter_accessible_project_ids=AsyncMock(return_value=set()),
        get_project_for_user=AsyncMock(return_value=object()),
    )
    monkeypatch.setattr(service_module, "invalidate_memory_search_cache", AsyncMock())
    return service, fake_mem0


def _preference_payload(content: str, *, confidence: float = 0.9) -> dict:
    return {
        "memories": [
            {
                "content": content,
                "memory_type": "preference",
                "confidence": confidence,
                "importance": 0.8,
            }
        ]
    }


@pytest.mark.asyncio
async def test_process_turn_persists_validated_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    service, mem0 = _service(
        monkeypatch,
        payload=_preference_payload("The user prefers FastAPI examples."),
    )

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="I prefer FastAPI examples.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    assert len(results) == 1
    assert results[0].accepted is True
    assert mem0.added[0]["memory_level"] == MemoryLevel.USER
    registered = service.registry_repo.register.await_args.kwargs
    assert registered["content_hash"]
    assert registered["status"] == "active"
    assert registered["user_id"] == "user-1"


@pytest.mark.asyncio
async def test_process_turn_supersedes_changed_preference(monkeypatch: pytest.MonkeyPatch) -> None:
    existing = MemoryItem(
        id="existing-1",
        content="The user prefers Flask.",
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
            confidence=0.8,
        ),
    )
    service, mem0 = _service(
        monkeypatch,
        payload=_preference_payload("The user now prefers FastAPI."),
        config=_config(consolidation_enabled=True),
        mem0=_FakeMem0(existing=[existing]),
        existing_rows=[_registry_row()],
    )

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="I now prefer FastAPI.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    assert results[0].accepted is True
    assert len(mem0.added) == 1
    service.registry_repo.mark_superseded.assert_awaited_once_with(
        "existing-1", results[0].memory_id
    )


@pytest.mark.asyncio
async def test_process_turn_skips_duplicate_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    service, mem0 = _service(
        monkeypatch,
        payload=_preference_payload("The user prefers FastAPI examples."),
    )
    service.registry_repo.find_active_by_content_hash.return_value = SimpleNamespace(
        external_memory_id="existing-1"
    )

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="I prefer FastAPI examples.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    assert results[0].accepted is True
    assert results[0].memory_id == "existing-1"
    assert mem0.added == []


@pytest.mark.asyncio
async def test_assistant_hallucination_is_rejected_by_confidence_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, mem0 = _service(
        monkeypatch,
        payload={
            "memories": [
                {
                    "content": "The user is a senior engineer.",
                    "memory_type": "semantic",
                    "confidence": 0.9,
                    "importance": 0.9,
                }
            ]
        },
    )

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="What do you think I do?",
        assistant_message="You are a senior engineer.",
        source_message_id="message-1",
    )

    assert results[0].accepted is False
    assert mem0.added == []


@pytest.mark.asyncio
async def test_forget_all_marks_every_active_memory_deleted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _mem0 = _service(monkeypatch, payload={"memories": []})
    service.registry_repo.list_for_user = AsyncMock(
        return_value=[
            SimpleNamespace(external_memory_id="memory-1"),
            SimpleNamespace(external_memory_id="memory-2"),
        ]
    )
    service.registry_repo.mark_deleted = AsyncMock()

    deleted = await service.forget_all(user_id="user-1", reason="user_deleted_all")

    assert deleted == 2
    assert service.registry_repo.mark_deleted.await_count == 2
    service.db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_project_candidate_without_project_is_downgraded_not_leaked_globally(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, mem0 = _service(
        monkeypatch,
        payload={
            "memories": [
                {
                    "content": "The project uses PostgreSQL for persistence.",
                    "memory_type": "decision",
                    "confidence": 0.9,
                    "importance": 0.9,
                }
            ]
        },
    )

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="We decided to use PostgreSQL.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    assert results[0].accepted is True
    assert mem0.added[0]["memory_level"] == MemoryLevel.USER
    assert mem0.added[0]["project_id"] is None
