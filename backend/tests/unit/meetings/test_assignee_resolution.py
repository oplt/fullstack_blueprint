"""Participant identity and deadline resolution from meeting context."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

from backend.modules.meetings.action_resolution import (
    meeting_local_date,
    resolve_assignee,
    resolve_deadline,
)


def participants():
    return [
        SimpleNamespace(user_id="user-alex", display_name="Alex", speaker_label="Speaker 2"),
        SimpleNamespace(user_id="user-maria", display_name="Maria", speaker_label="Speaker 3"),
        SimpleNamespace(user_id=None, display_name="Guest", speaker_label="Speaker 4"),
    ]


def test_assignee_resolves_by_verified_display_name():
    resolved = resolve_assignee(
        speaker_label=None,
        assignee_mention="alex",
        participants=participants(),
        allowed_user_ids={"user-alex", "user-maria"},
    )
    assert resolved.user_id == "user-alex"
    assert resolved.requires_review is False


def test_assignee_resolves_by_speaker_label_when_verified():
    resolved = resolve_assignee(
        speaker_label="Speaker 3",
        first_person=True,
        assignee_mention=None,
        participants=participants(),
        allowed_user_ids={"user-alex", "user-maria"},
    )
    assert resolved.user_id == "user-maria"


def test_unverified_or_ambiguous_assignee_requires_review():
    guest = resolve_assignee(
        speaker_label="Speaker 4",
        assignee_mention=None,
        participants=participants(),
        allowed_user_ids={"user-alex", "user-maria"},
    )
    assert guest.user_id is None
    assert guest.requires_review is True

    duplicates = [
        *participants(),
        SimpleNamespace(user_id="user-other", display_name="Alex", speaker_label="Speaker 5"),
    ]
    ambiguous = resolve_assignee(
        speaker_label=None,
        assignee_mention="Alex",
        participants=duplicates,
        allowed_user_ids={"user-alex", "user-other"},
    )
    assert ambiguous.user_id is None
    assert ambiguous.requires_review is True


def test_relative_deadlines_use_the_meeting_date():
    meeting_date = date(2026, 12, 1)  # Tuesday
    assert (
        resolve_deadline(due_date_mention="today", meeting_date=meeting_date).due_date
        == meeting_date
    )
    assert resolve_deadline(
        due_date_mention="tomorrow", meeting_date=meeting_date
    ).due_date == date(2026, 12, 2)
    assert resolve_deadline(
        due_date_mention="by Friday", meeting_date=meeting_date
    ).due_date == date(2026, 12, 4)
    assert resolve_deadline(
        due_date_mention="2026-12-15", meeting_date=meeting_date
    ).due_date == date(2026, 12, 15)
    ambiguous = resolve_deadline(due_date_mention="soon", meeting_date=meeting_date)
    assert ambiguous.due_date is None
    assert ambiguous.requires_review is True


def test_speaker_identity_does_not_imply_first_person_commitment():
    resolved = resolve_assignee(
        speaker_label="Speaker 3",
        assignee_mention=None,
        participants=participants(),
        allowed_user_ids={"user-maria"},
    )
    assert resolved.user_id is None
    assert resolved.requires_review


def test_next_weekday_is_ambiguous_without_calendar_convention():
    resolved = resolve_deadline(due_date_mention="next Friday", meeting_date=date(2026, 12, 1))
    assert resolved.due_date is None
    assert resolved.requires_review


def test_relative_deadline_uses_local_meeting_day_near_midnight():
    instant = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)
    local_day = meeting_local_date(instant, "Europe/Brussels")
    assert local_day == date(2026, 12, 2)
    assert resolve_deadline(due_date_mention="tomorrow", meeting_date=local_day).due_date == date(
        2026, 12, 3
    )
