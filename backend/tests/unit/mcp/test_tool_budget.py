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
