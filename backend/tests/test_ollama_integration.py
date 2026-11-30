"""Opt-in tests against a real OpenAI-compatible Ollama server.

These tests are skipped unless OLLAMA_BASE_URL is set, for example
``OLLAMA_BASE_URL=http://127.0.0.1:11434/v1``.
"""

from __future__ import annotations

import os

import httpx
import pytest

BASE_URL = os.environ.get("OLLAMA_BASE_URL", "").rstrip("/")
MODEL = os.environ.get("OLLAMA_MODEL", "qwen3.5:4b")
EMBEDDING_MODEL = os.environ.get("OLLAMA_EMBEDDING_MODEL", "qwen3-embedding:0.6b")

pytestmark = pytest.mark.skipif(not BASE_URL, reason="OLLAMA_BASE_URL is not configured")


def _client() -> httpx.Client:
    return httpx.Client(base_url=BASE_URL, timeout=60)


def test_ollama_models_are_installed() -> None:
    with _client() as client:
        payload = client.get("/models").raise_for_status().json()
    installed = {item.get("id") for item in payload.get("data", [])}
    assert MODEL in installed
    assert EMBEDDING_MODEL in installed


def test_ollama_streaming_generation_completes() -> None:
    with (
        _client() as client,
        client.stream(
            "POST",
            "/chat/completions",
            json={
                "model": MODEL,
                "messages": [{"role": "user", "content": "Reply with one word."}],
                "stream": True,
                "max_tokens": 16,
            },
        ) as response,
    ):
        response.raise_for_status()
        body = "".join(response.iter_text())
    assert "data: [DONE]" in body


def test_ollama_embedding_dimensions() -> None:
    with _client() as client:
        payload = (
            client.post("/embeddings", json={"model": EMBEDDING_MODEL, "input": ["hello"]})
            .raise_for_status()
            .json()
        )
    assert len(payload["data"]) == 1
    assert len(payload["data"][0]["embedding"]) == 1024
