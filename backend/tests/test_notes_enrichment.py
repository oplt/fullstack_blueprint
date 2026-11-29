"""Phase 3: deterministic note classification and transformations."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.modules.notes.service import NotesService, classify_text, transform_text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The app crashes with a bug on upload", "bug"),
        ("Todo: need to fix the deadline", "task"),
        ("Project scope and architecture milestones", "project"),
        ("Remind me tomorrow to follow up", "reminder"),
        ("Research the hypothesis for this study", "research"),
        ("Meeting agenda and attendees decision", "meeting"),
        ("Draft an article for the newsletter", "content"),
        ("Write a prompt for the system message", "prompt"),
    ],
)
def test_classification_categories(text: str, expected: str) -> None:
    category, confidence, _tags = classify_text(text)
    assert category == expected
    assert 0 <= confidence <= 1


def test_unknown_text_defaults_to_idea() -> None:
    category, confidence, tags = classify_text("banana umbrella")
    assert category == "idea"
    assert confidence >= 0.3
    assert tags


def test_organized_transform_has_structure() -> None:
    output = transform_text("Build a voice inbox. Record ideas quickly. Review later.", "organized")
    assert "## Objective" in output
    assert "## Key points" in output
    assert "## Next steps" in output


def test_improved_transform_removes_fillers() -> None:
    output = transform_text("um I like want to, you know, build this", "improved")
    assert "um" not in output.lower()
    assert "you know" not in output.lower()


def test_outline_transform_bullets_sentences() -> None:
    output = transform_text("First point. Second point. Third point.", "outline")
    assert output.splitlines() == ["- First point.", "- Second point.", "- Third point."]


def test_summary_transform_is_bounded() -> None:
    output = transform_text("One. Two. Three. Four.", "summary")
    assert output == "One. Two. Three."


class _AsyncRepo:
    def __init__(self, note, notes):
        self._note = note
        self._notes = notes

    async def get(self, *_args, **_kwargs):
        return self._note

    async def list(self, *_args, **_kwargs):
        return self._notes, len(self._notes)


@pytest.mark.asyncio
async def test_related_notes_rank_by_shared_tokens() -> None:
    service = NotesService(SimpleNamespace())
    service.repo = _AsyncRepo(
        SimpleNamespace(
            id="n1", title="Voice inbox", body="voice search idea", tags_json=["voice"]
        ),
        [
            SimpleNamespace(
                id="n2",
                title="Voice search",
                body="voice search project",
                category="idea",
                tags_json=["voice"],
            ),
            SimpleNamespace(
                id="n3", title="Unrelated", body="banana", category="idea", tags_json=[]
            ),
        ],
    )

    related = await service.related("n1", "user-1")

    assert [item.note_id for item in related] == ["n2"]
    assert related[0].score > 0
