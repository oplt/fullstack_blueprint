import asyncio
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.workers import async_dispatch as dispatch


@pytest.mark.asyncio
async def test_cancelled_publisher_keeps_capacity_until_thread_finishes(monkeypatch):
    monkeypatch.setattr(dispatch.settings, "CELERY_TASK_ALWAYS_EAGER", False)
    monkeypatch.setattr(dispatch, "_BROKER_WORKERS", 1, raising=False)
    monkeypatch.setattr(dispatch, "_BROKER_PENDING", 1, raising=False)
    started, release = Event(), Event()

    def publish(**_kwargs):
        started.set()
        release.wait(3)
        return SimpleNamespace(id="job")

    task = Mock(apply_async=publish)
    kwargs = dict(
        target=lambda: None,
        kwargs={},
        celery_task=task,
        celery_kwargs={},
        queue="default",
        job_name="test",
    )

    async def submit():
        return await dispatch.dispatch_background_job(**kwargs)

    first = asyncio.create_task(submit())
    try:
        async with asyncio.timeout(2):
            assert await asyncio.to_thread(started.wait, 2)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        with pytest.raises(RuntimeError, match="capacity"):
            await dispatch.dispatch_background_job(**kwargs)
    finally:
        release.set()
        await asyncio.to_thread(dispatch.shutdown_background_runtime)


def test_duplicate_named_broker_error_is_not_success():
    class DuplicateError(Exception):
        pass

    task = Mock()
    task.apply_async.side_effect = DuplicateError()
    with pytest.raises(DuplicateError):
        dispatch._apply_celery(task, {}, task_id="job", job_name="test")
