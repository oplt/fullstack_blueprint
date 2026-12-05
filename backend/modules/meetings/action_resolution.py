"""Resolve human meeting references to verified application identities and dates.

A diarization label is not a verified identity. Only participants with an
authorized ``user_id`` mapping can receive a proposal. Relative deadlines are
computed from the meeting date, never from worker processing time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class ResolvedAssignee:
    user_id: str | None
    requires_review: bool
    reason: str | None = None


@dataclass(frozen=True)
class ResolvedDeadline:
    due_date: date | None
    requires_review: bool
    reason: str | None = None


_DAYS_PER_WEEK = 7

_WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


def resolve_assignee(
    *,
    speaker_label: str | None,
    assignee_mention: str | None,
    participants: list,
    allowed_user_ids: set[str],
    first_person: bool = False,
) -> ResolvedAssignee:
    verified = [
        participant
        for participant in participants
        if getattr(participant, "user_id", None) in allowed_user_ids
        and getattr(participant, "user_id", None)
        and getattr(participant, "identity_verified", True)
    ]
    if assignee_mention:
        mention = assignee_mention.strip().casefold()
        matches = [
            participant
            for participant in verified
            if (getattr(participant, "display_name", "") or "").strip().casefold() == mention
        ]
    elif speaker_label and first_person:
        label = speaker_label.strip().casefold()
        matches = [
            participant
            for participant in verified
            if (getattr(participant, "speaker_label", "") or "").strip().casefold() == label
        ]
    else:
        matches = []

    if len(matches) != 1:
        reason = (
            "Assignee could not be resolved uniquely"
            if matches
            else "Assignee is not a verified participant"
        )
        return ResolvedAssignee(user_id=None, requires_review=True, reason=reason)
    return ResolvedAssignee(user_id=matches[0].user_id, requires_review=False)


def resolve_deadline(  # noqa: PLR0911
    *,
    due_date_mention: str | None,
    meeting_date: date,
) -> ResolvedDeadline:
    if not due_date_mention:
        return ResolvedDeadline(due_date=None, requires_review=False)
    text = due_date_mention.strip().casefold().removeprefix("by ").removeprefix("on ").strip()
    if not text:
        return ResolvedDeadline(
            due_date=None,
            requires_review=True,
            reason="Deadline mention was empty",
        )
    if text in {"today"}:
        return ResolvedDeadline(due_date=meeting_date, requires_review=False)
    if text in {"tomorrow"}:
        return ResolvedDeadline(due_date=meeting_date + timedelta(days=1), requires_review=False)
    if text in {"next week"}:
        return ResolvedDeadline(
            due_date=meeting_date + timedelta(days=7),
            requires_review=True,
            reason="'next week' is approximate",
        )
    try:
        return ResolvedDeadline(due_date=date.fromisoformat(text), requires_review=False)
    except ValueError:
        pass

    if text.startswith("next "):
        return ResolvedDeadline(
            due_date=None, requires_review=True, reason="Relative weekday is ambiguous"
        )
    weekday_text = text.removeprefix("next ").strip()
    if weekday_text in _WEEKDAYS:
        target = _WEEKDAYS[weekday_text]
        delta = (target - meeting_date.weekday()) % 7
        if delta == 0:
            delta = _DAYS_PER_WEEK
        return ResolvedDeadline(
            due_date=meeting_date + timedelta(days=delta), requires_review=False
        )

    return ResolvedDeadline(
        due_date=None,
        requires_review=True,
        reason="Deadline could not be resolved from the meeting date",
    )


def meeting_local_date(instant: datetime, timezone: str | None) -> date:
    """Resolve relative dates at the meeting's local calendar boundary."""

    instant = instant if instant.tzinfo else instant.replace(tzinfo=UTC)
    if timezone:
        try:
            zone = ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError):
            zone = UTC
    else:
        zone = UTC
    return instant.astimezone(zone).date()
