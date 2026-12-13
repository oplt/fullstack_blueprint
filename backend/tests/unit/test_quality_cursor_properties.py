"""Round-trip invariants for the public cursor encoding helpers."""

import pytest
from hypothesis import given, strategies as st

from backend.core.pagination import decode_cursor, encode_cursor


@given(st.text(max_size=128))
def test_cursor_round_trip(value: str) -> None:
    assert decode_cursor(encode_cursor(value)) == value


@given(st.text(max_size=128))
def test_cursor_is_ascii_and_has_no_raw_path_separator(value: str) -> None:
    encoded = encode_cursor(value)
    assert encoded.isascii()
    assert "/" not in encoded


@pytest.mark.parametrize(
    ("raw", "encoded"),
    [("a/b?c=d", "a%2Fb%3Fc%3Dd"), ("é +%", "%C3%A9%20%2B%25"), ("", "")],
)
def test_cursor_encoding_contract(raw: str, encoded: str) -> None:
    assert encode_cursor(raw) == encoded
    assert decode_cursor(encoded) == raw
