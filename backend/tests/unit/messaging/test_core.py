"""Regression tests for messaging input and inference boundaries."""

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.ai.models import AiPromptVersion
from backend.modules.ai.prompts import _render_template
from backend.modules.messaging import readiness as messaging_readiness
from backend.modules.messaging.commands import parse_command
from backend.modules.messaging.providers import (
    DeliveryError,
    _telegram_message_id,
    _whatsapp_message_id,
)
from backend.modules.messaging.readiness import prompt_valid
from backend.modules.messaging.service import decode_cursor
from backend.modules.messaging.worker import _command, backoff_seconds, main
from fastapi import HTTPException


@pytest.mark.parametrize("template", ["{{user_message}}", "{{ user_message }}"])
def test_message_placeholder_is_rendered(template):
    assert _render_template(template, {"user_message": "hello"}) == "hello"


@pytest.mark.parametrize(
    "raw", ["2026-01-01|bad", "2026-01-01T00:00:00|00000000-0000-0000-0000-000000000000"]
)
def test_cursor_requires_timezone_and_uuid(raw):
    cursor = base64.urlsafe_b64encode(raw.encode()).decode()
    with pytest.raises(HTTPException) as error:
        decode_cursor(cursor)
    assert error.value.status_code == 422


def test_oversized_cursor_is_rejected():
    with pytest.raises(HTTPException):
        decode_cursor("a" * 1000)


@pytest.mark.parametrize(
    "text, command, argument",
    [
        ("/ask", "help", ""),
        ("/ask\thello", "ask", "hello"),
        ("/unknown", "unknown", ""),
        ("/help", "help", ""),
        ("/status extra", "unknown", ""),
    ],
)
def test_commands_are_explicit(text, command, argument):
    assert _command(text) == (command, argument)


def test_unlink_requires_the_exact_confirmation_phrase():
    confirmed = parse_command("/unlink confirm")
    assert confirmed.name == "unlink" and confirmed.scope == "link_management"
    assert parse_command("/unlink").name == "unknown"
    assert parse_command("/unlink confirm now").name == "unknown"


@pytest.mark.parametrize("value", [None, True, False, [], {}])
def test_provider_ids_cannot_be_coerced(value):

    with pytest.raises(DeliveryError):
        _telegram_message_id({"ok": True, "result": {"message_id": value}})
    with pytest.raises(DeliveryError):
        _whatsapp_message_id({"messages": [{"id": value}]})


def test_provider_retry_after_exceeds_local_backoff_cap(monkeypatch):

    monkeypatch.setattr(settings, "MESSAGING_RETRY_MAX_SECONDS", 60)
    assert backoff_seconds(1, 3600) >= 3600


@pytest.mark.asyncio
async def test_disabled_worker_does_not_open_connections(monkeypatch):

    monkeypatch.setattr(settings, "MESSAGING_ENABLED", False)
    await main()


@pytest.mark.parametrize(
    "user_template, system_template, valid",
    [
        ("{{ user_message }}", "Be helpful", True),
        ("{user_message}", "Be helpful", False),
        ("{{user_message}}", "{{ user_message }}", False),
    ],
)
def test_prompt_readiness_enforces_role_boundary(user_template, system_template, valid):
    version = AiPromptVersion(user_prompt_template=user_template, system_prompt=system_template)
    assert prompt_valid(version) is valid


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("Ready.", True),
        ("ready", True),
        ("The assistant is ready.", True),
        ("ready!", True),
        ("Not ready", False),
        ("No", False),
        ("Ready? No", False),
        ("Ready. Extra error text", False),
        ("", False),
        ("ready " + "x" * 300, False),
    ],
)
async def test_readiness_test_requires_expected_response(monkeypatch, output, expected):
    monkeypatch.setattr(messaging_readiness, "readiness", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        messaging_readiness,
        "messaging_prompt_snapshot",
        AsyncMock(return_value=SimpleNamespace(version_id="version")),
    )
    run_prompt = AsyncMock(return_value=SimpleNamespace(output_text=output))
    monkeypatch.setattr(
        messaging_readiness,
        "AiRunService",
        lambda _db: SimpleNamespace(run_resolved_prompt=run_prompt),
    )
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    assert await messaging_readiness.test_inference(db, SimpleNamespace(id="owner")) is expected


@pytest.mark.asyncio
async def test_readiness_reports_disabled_platform_ai_module(monkeypatch):
    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "AI_COMPATIBLE_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setattr(messaging_readiness, "external_delivery_allowed", lambda: True)
    monkeypatch.setattr(
        messaging_readiness,
        "PlatformConfigService",
        lambda _db: SimpleNamespace(
            get_platform_metadata=AsyncMock(return_value=SimpleNamespace(enabled_modules=[]))
        ),
    )
    monkeypatch.setattr(
        messaging_readiness,
        "_messaging_prompt_row",
        AsyncMock(
            return_value=(
                SimpleNamespace(),
                AiPromptVersion(user_prompt_template="{{user_message}}", system_prompt="Help"),
            )
        ),
    )

    assert "ai_module_disabled" in await messaging_readiness.readiness(object(), "owner")
