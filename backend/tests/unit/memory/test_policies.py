"""Unit tests for memory write policy and secret detection."""

from __future__ import annotations

import pytest
from backend.modules.memory.domain import MemoryLevel, MemoryPrivacy, MemoryType
from backend.modules.memory.policies import (
    MemoryPolicyService,
    contains_secret,
    evaluate_storage_policy,
)


@pytest.mark.parametrize("memory_type", [MemoryType.SEMANTIC, MemoryType.PREFERENCE])
def test_semantic_user_memory_is_allowed(memory_type: MemoryType) -> None:
    decision = evaluate_storage_policy(
        content="The user likes detailed examples.",
        memory_level=MemoryLevel.USER,
        memory_type=memory_type,
        confidence=0.8,
        privacy=MemoryPrivacy.NORMAL,
        min_confidence=0.65,
    )

    assert decision.allowed is True


def test_session_type_is_not_allowed_at_user_level() -> None:
    decision = evaluate_storage_policy(
        content="Working on the migration right now.",
        memory_level=MemoryLevel.USER,
        memory_type=MemoryType.TASK_STATE,
        confidence=0.9,
        privacy=MemoryPrivacy.NORMAL,
        min_confidence=0.65,
    )

    assert decision.allowed is False
    assert decision.reason == "invalid_user_memory_type"


@pytest.mark.parametrize(
    "content",
    [
        "My password is hunter2.",
        "The API key is sk-abcdefghijklmnop.",
        "token: abc123",
        "Use the card 4111111111111111",
        "-----BEGIN RSA PRIVATE KEY-----",
    ],
)
def test_credentials_are_detected(content: str) -> None:
    assert contains_secret(content) is True


def test_do_not_store_privacy_denies_write() -> None:
    decision = MemoryPolicyService(0.65).evaluate(
        content="The user prefers FastAPI.",
        memory_level=MemoryLevel.USER,
        memory_type=MemoryType.PREFERENCE,
        confidence=0.9,
        privacy=MemoryPrivacy.DO_NOT_STORE,
    )

    assert decision.allowed is False
    assert decision.reason == "privacy_do_not_store"
