"""Composition-root event handler registry.

Handlers are intentionally empty until a capability opts into a durable event
contract. Unknown event types stay in the outbox and eventually move to the
dead-letter state rather than being silently discarded.
"""

from collections.abc import Awaitable, Callable

from backend.modules.events.domain import DomainEvent

EventHandler = Callable[[DomainEvent], Awaitable[None]]


async def noop_event_handler(_: DomainEvent) -> None:
    """Useful for integration tests and explicitly registered no-op events."""


def build_event_handlers() -> dict[str, EventHandler]:
    from backend.modules.ai.jobs import publish_evaluation_event  # noqa: PLC0415
    from backend.modules.meetings.indexing_jobs import (  # noqa: PLC0415
        index_finalized_transcript,
        index_published_meeting,
    )
    from backend.modules.meetings.jobs import handle_transcript_finalized_event  # noqa: PLC0415
    from backend.modules.rag.jobs import publish_rag_event  # noqa: PLC0415

    return {
        "ai.evaluation.queued.v1": publish_evaluation_event,
        "rag.index.queued.v1": publish_rag_event,
        "rag.cleanup.queued.v1": publish_rag_event,
        "speech.transcript.finalized.v1": handle_transcript_finalized_event,
        "meetings.analysis.published.v1": index_published_meeting,
        "meetings.transcript.index.v1": index_finalized_transcript,
        "platform.noop.v1": noop_event_handler,
        # Registered as a contract-safe sink until a notification/webhook
        # subscriber is selected by deployment configuration.
        "admin.user_status_changed.v1": noop_event_handler,
    }
