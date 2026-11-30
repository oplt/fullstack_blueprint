"""Lazy MCP database seed and feature-gate fixtures."""

import pytest
from pydantic import SecretStr

from backend.core.config import settings
from backend.tests.factories.integrations import seed_mcp

__all__ = ["enable_mcp", "seed_mcp"]


@pytest.fixture
def enable_mcp(monkeypatch):
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", True)
    monkeypatch.setattr(settings, "INTEGRATIONS_ENABLED", True)
    monkeypatch.setattr(settings, "AI_MCP_CREDENTIAL_KEY", SecretStr("x" * 48))
