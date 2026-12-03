"""Authoritative temporal metadata and private source provenance."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from backend.modules.ai.models import AiConversation, AiConversationMessage, AiRun
from backend.modules.memory import router as memory_router
from backend.modules.memory.cache import deserialize_memory_items, serialize_memory_items
from backend.modules.memory.domain import MemoryCandidate, MemoryLevel, MemoryMetadata, MemoryType
from backend.modules.memory.router import _memory_to_response
from backend.modules.memory.schemas import MemoryWriteRequest
from backend.modules.memory.sources import MemorySourceRepository
from backend.tests.unit.memory.test_hybrid_search import item
from backend.tests.unit.memory.test_service_flow import _registry_row, _service
from fastapi import HTTPException
from sqlalchemy.orm import Session


@pytest.mark.asyncio
async def test_event_metadata_is_persisted_but_private_provenance_is_not_sent_upstream(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    occurred = datetime.now(UTC) + timedelta(days=2)
    await service.remember(
        user_id="user-1",
        agent_id="default",
        content="A planned appointment.",
        memory_level="episodic",
        memory_type="event",
        source="manual",
        occurred_at=occurred,
        provenance_extra={"source_message_ids": ["private-source"], "extraction_model": "test"},
    )
    saved = service.registry_repo.register.await_args.kwargs
    assert saved["occurred_at"] == occurred
    assert saved["provenance"]["source_message_ids"] == ["private-source"]
    assert "provenance" not in provider.added[0]["metadata"]
    assert provider.added[0]["metadata"]["occurred_at"] == occurred.isoformat()


@pytest.mark.asyncio
async def test_registry_replaces_untrusted_provider_event_and_entities(monkeypatch):
    service, _ = _service(monkeypatch, payload={})
    row = _registry_row(memory_id="hit")
    row.occurred_at = datetime(2030, 1, 1, tzinfo=UTC)
    row.last_confirmed_at = datetime(2026, 1, 1, tzinfo=UTC)
    row.importance = 0.2
    row.entities_json = '["PostgreSQL"]'
    service.registry_repo.get_active_by_external_ids.return_value = [row]
    record = item()
    record.metadata.entities = ["forged"]
    result = await service._filter_authorized_read_items("user-1", [record])
    assert result[0].metadata.occurred_at == row.occurred_at
    assert result[0].metadata.last_confirmed_at == row.last_confirmed_at
    assert result[0].metadata.entities == ["PostgreSQL"]
    assert result[0].metadata.importance == 0.2


@pytest.mark.parametrize("field", ["occurred_at", "last_confirmed_at"])
def test_candidate_rejects_naive_event_dates(field):
    with pytest.raises(ValueError):
        MemoryCandidate.model_validate(
            {"content": "A planned appointment.", field: "2030-01-01T10:00:00"}
        )


@pytest.mark.asyncio
async def test_invalid_manual_validity_fails_before_provider_io(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    with pytest.raises(ValueError):
        await service.remember(
            user_id="user-1",
            agent_id="default",
            content="A durable fact.",
            memory_level="user",
            valid_from=datetime.now(UTC),
            expires_at=datetime(2020, 1, 1, tzinfo=UTC),
        )
    assert provider.added == []


def test_reserved_extra_fields_are_rejected_even_when_optional_fields_are_absent():
    with pytest.raises(ValueError):
        MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.FACT,
            user_id="u",
            agent_id="a",
            extra={"run_id": "forged"},
        ).to_dict()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change", [{}, {"user_id": "other"}, {"role": "assistant"}, {"redacted": True}]
)
async def test_source_evidence_uses_authorized_database_message(change):
    engine = sa.create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
        AiRun.__table__.create(connection)
        AiConversation.__table__.create(connection)
        AiConversationMessage.__table__.create(connection)
        connection.execute(
            sa.insert(AiConversation), [{"id": "c", "user_id": "u", "metadata_json": {}}]
        )
        connection.execute(
            sa.insert(AiConversationMessage),
            [
                {
                    "id": "m",
                    "conversation_id": "c",
                    "user_id": "u",
                    "role": "user",
                    "sequence": 1,
                    "content_json": "I prefer concise answers.",
                    **change,
                }
            ],
        )
        with Session(bind=connection) as session:
            repo = MemorySourceRepository(
                SimpleNamespace(execute=AsyncMock(side_effect=session.execute))
            )
            evidence = await repo.resolve_chat(
                user_id="u",
                message_id="m",
                project_id=None,
                run_id=None,
                expected_text="I prefer concise answers.",
            )
            if change:
                assert evidence == []
            else:
                assert evidence[0]["source_message_id"] == "m"
                assert evidence[0]["quote"] == "I prefer concise answers."
                assert len(evidence[0]["revision"]) == 64
                session.execute(
                    sa.insert(AiRun),
                    [
                        {
                            "id": "run",
                            "user_id": "u",
                            "agent_id": "default",
                            "agent_run_id": "scope-run",
                            "provider_key": "test",
                            "model_name": "test",
                            "variables_json": {},
                            "input_messages_json": [
                                {
                                    "role": "user",
                                    "content": "Please help. I prefer concise answers.",
                                }
                            ],
                        }
                    ],
                )
                agent_evidence = await repo.resolve_chat(
                    user_id="u",
                    message_id="run",
                    project_id=None,
                    run_id="scope-run",
                    expected_text="I prefer concise answers.",
                )
                assert agent_evidence[0]["kind"] == "agent"
                assert (
                    await repo.resolve_chat(
                        user_id="u",
                        message_id="run",
                        project_id=None,
                        run_id="wrong-run",
                        expected_text="I prefer concise answers.",
                    )
                    == []
                )
                assert (
                    await repo.resolve_chat(
                        user_id="u",
                        message_id="m",
                        project_id="wrong",
                        run_id=None,
                        expected_text="I prefer concise answers.",
                    )
                    == []
                )


@pytest.mark.asyncio
async def test_unverified_source_never_reaches_extraction(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    service.source_repo.resolve_chat.side_effect = None
    service.source_repo.resolve_chat.return_value = []
    service.extractor.extract_with_metadata = AsyncMock()
    assert (
        await service.process_turn_memories(
            user_id="user-1",
            agent_id="default",
            run_id=None,
            project_id=None,
            user_message="A fact.",
            assistant_message="",
            source_message_id="forged",
        )
        == []
    )
    service.extractor.extract_with_metadata.assert_not_awaited()
    assert provider.added == []


@pytest.mark.asyncio
async def test_canonical_event_round_trip_to_cache_and_api(monkeypatch):
    service, _provider = _service(monkeypatch, payload={})
    event = datetime(2030, 1, 1, tzinfo=UTC)
    await service.remember(
        user_id="user-1",
        agent_id="default",
        content="A planned appointment.",
        memory_level="episodic",
        memory_type="event",
        source="manual",
        occurred_at=event,
    )
    saved = service.registry_repo.register.await_args.kwargs
    row = _registry_row(memory_id="hit")
    row.__dict__.update(
        {
            key: value
            for key, value in saved.items()
            if key not in {"content", "entities", "provenance"}
        }
    )
    row.provenance_json = json.dumps(saved["provenance"])
    row.external_memory_id = "hit"
    row.entities_json = json.dumps(saved["entities"])
    service.registry_repo.get_active_by_external_ids.return_value = [row]
    record = (
        await service._filter_authorized_read_items(
            "user-1", [item(content="A planned appointment.")]
        )
    )[0]
    cached = deserialize_memory_items(serialize_memory_items([record]))[0]
    response = _memory_to_response(cached)
    assert response.metadata.occurred_at == event
    assert response.metadata.last_confirmed_at is not None
    assert response.metadata.provenance == saved["provenance"] | {"status": "active"}


@pytest.mark.asyncio
async def test_hash_mismatch_requests_quarantine(monkeypatch):
    service, _ = _service(monkeypatch, payload={})
    row = _registry_row(memory_id="hit")
    row.content_hash = "different-canonical-hash"
    service.registry_repo.get_active_by_external_ids.return_value = [row]
    assert await service._filter_authorized_read_items("user-1", [item()]) == []
    service.registry_repo.quarantine.assert_awaited_once_with("hit")


@pytest.mark.asyncio
async def test_correction_preserves_evidence_privacy_and_absolute_expiry(monkeypatch):
    service, _ = _service(monkeypatch, payload={})
    row = _registry_row()
    row.version = 3
    row.privacy = "sensitive"
    row.occurred_at = datetime(2026, 1, 1, tzinfo=UTC)
    row.expires_at = datetime.now(UTC) + timedelta(days=2)
    row.provenance_json = json.dumps(
        {
            "source": "chat",
            "source_ref": "m",
            "source_revision": "revision-hash",
            "evidence": [
                {"source_message_id": "m", "origin": "user", "quote": "A fact."},
                {"source_message_id": "n", "origin": "user", "quote": "A second fact."},
            ],
        }
    )
    service.registry_repo.get_by_external_id = AsyncMock(return_value=row)
    service.db.scalar = AsyncMock(return_value=row)
    service.registry_repo.mark_corrected = AsyncMock()
    service.registry_repo.mark_deleted = AsyncMock()
    result = await service.correct(
        user_id="user-1",
        memory_id="existing-1",
        content="The corrected durable fact.",
        reason="explicit correction",
    )
    assert result.accepted
    saved = service.registry_repo.register.await_args.kwargs
    assert saved["version"] == 4
    assert saved["supersedes_external_id"] == "existing-1"
    assert saved["privacy"] == "sensitive"
    assert saved["expires_at"] == row.expires_at
    assert saved["occurred_at"] == row.occurred_at
    assert len(saved["provenance"]["evidence"]) == 2
    assert saved["provenance"]["source_revision"] == "revision-hash"


@pytest.mark.parametrize(
    "payload",
    [
        {"source": "chat", "source_ref": "forged"},
        {"occurred_at": "2030-01-01T10:00:00"},
        {"valid_from": "2030-01-02T00:00:00Z", "expires_at": "2030-01-01T00:00:00Z"},
    ],
)
def test_api_rejects_untrusted_source_and_invalid_dates(payload):
    with pytest.raises(ValueError):
        MemoryWriteRequest.model_validate(
            {"content": "A durable fact.", "memory_level": "user", **payload}
        )


@pytest.mark.asyncio
async def test_retention_policy_error_is_a_safe_422(monkeypatch):
    monkeypatch.setattr(memory_router, "_require_memory_enabled", lambda: None)
    monkeypatch.setattr(
        memory_router.MemoryConfig, "from_settings", lambda: SimpleNamespace(write_enabled=True)
    )
    monkeypatch.setattr(
        memory_router,
        "MemoryService",
        lambda _: SimpleNamespace(remember=AsyncMock(side_effect=ValueError("private error"))),
    )
    with pytest.raises(HTTPException) as error:
        await memory_router.create_memory(
            MemoryWriteRequest(content="A durable fact.", memory_level="user"),
            db=object(),
            current_user=SimpleNamespace(id="u"),
        )
    assert error.value.status_code == 422
    assert "private error" not in error.value.detail
