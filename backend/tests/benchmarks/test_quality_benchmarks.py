"""Deterministic CPU benchmark; no database or provider required."""

import pytest

from backend.core.pagination import decode_cursor, encode_cursor


@pytest.mark.benchmark
def test_cursor_codec(benchmark) -> None:
    value = "project/é/2026-12-13?offset=100&limit=50" * 10
    result = benchmark(lambda: decode_cursor(encode_cursor(value)))
    assert result == value
