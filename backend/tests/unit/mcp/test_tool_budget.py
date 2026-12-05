import json
import platform

import pytest
from backend.modules.mcp.tools import _select_tools
from fastapi import HTTPException


def candidate(connection, name, size=1):
    return (connection, name, size)


def test_selection_ranks_relevant_tools_then_rotates_connections():
    candidates = [
        candidate("a", "a_first"),
        candidate("a", "a_second"),
        candidate("b", "find_events"),
        candidate("c", "read"),
    ]
    assert _select_tools(candidates, "events", tool_limit=3, byte_limit=10) == [
        candidate("b", "find_events"),
        candidate("a", "a_first"),
        candidate("c", "read"),
    ]


def test_required_tool_selection_never_partially_registers_tools():
    with pytest.raises(HTTPException) as error:
        _select_tools(
            [candidate("a", "a_first", 12)], "", tool_limit=1, byte_limit=10, required=True
        )
    assert error.value.status_code == 422


def test_unicode_service_and_tool_terms_match_deterministically():
    candidates = [
        candidate("nl", "zoek_dossier"),
        candidate("tr", "kayıt_bul"),
        candidate("en", "find_events"),
    ]
    assert _select_tools(
        candidates,
        "Kayıt bulun",
        tool_limit=3,
        byte_limit=20,
    )[0] == candidate("tr", "kayıt_bul")


def test_trusted_provider_name_and_description_are_ranking_metadata():
    candidates = [candidate("a", "lookup"), candidate("b", "search")]
    metadata = {
        ("a", "lookup"): {
            "server_name": "issues",
            "server_description": "Git issue management",
        },
        ("b", "search"): {
            "server_name": "wiki",
            "server_description": "Documentation search",
        },
    }
    assert _select_tools(
        candidates,
        "GitHub issues",
        tool_limit=2,
        byte_limit=20,
        metadata=metadata,
    )[0] == candidate("a", "lookup")


def test_worst_catalog_payload_report_is_bounded():
    candidates = [candidate(str(account), f"tool_{number}", size=4096)
                  for account in range(32)
                  for number in range(32)]
    selected = _select_tools(
        candidates,
        "tool",
        tool_limit=32,
        byte_limit=128 * 1024,
    )
    serialized_bytes = sum(
        len(
            json.dumps(
                {"name": name, "parameters": {"type": "object"}},
                separators=(",", ":"),
            ).encode()
        )
        for _, name, _ in selected
    )
    report = {
        "catalog_candidates": len(candidates),
        "selected_tools": len(selected),
        "serialized_catalog_bytes": serialized_bytes,
        "tool_cap": 32,
        "platform": f"{platform.system()} {platform.machine()}",
    }
    assert report["selected_tools"] == len(selected)
    assert len(selected) <= 32
    assert serialized_bytes <= 128 * 1024
