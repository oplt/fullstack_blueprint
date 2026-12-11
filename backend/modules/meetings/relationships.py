"""Apply explicit supersession graphs without promoting cyclic decisions."""

from __future__ import annotations

from backend.modules.meetings.analysis_contracts import DecisionCandidate


def _reaches(start: str, target: str, graph: dict[str, list[str]]) -> bool:
    pending, visited = [start], set()
    while pending:
        node = pending.pop()
        if node == target:
            return True
        if node not in visited:
            visited.add(node)
            pending.extend(graph.get(node, []))
    return False


def apply_supersession(decisions: list[DecisionCandidate]) -> None:
    by_id = {item.candidate_id: item for item in decisions}
    graph = {item.candidate_id: item.supersedes for item in decisions if item.candidate_id}
    confirmed = {item.candidate_id for item in decisions if item.status == "confirmed"}
    for item in decisions:
        if item.candidate_id is None:
            continue
        if any(_reaches(ref, item.candidate_id, graph) for ref in item.supersedes):
            item.status = "unresolved"
            continue
        if item.candidate_id in confirmed:
            for ref in item.supersedes:
                if ref in by_id:
                    by_id[ref].status = "superseded"
