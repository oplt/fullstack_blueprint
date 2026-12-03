from backend.workers.celery_app import celery_app
from backend.workers.tasks import enforce_memory_lifecycle_task, reindex_native_memories_task


def test_memory_lifecycle_task_is_scheduled() -> None:
    schedule = celery_app.conf.beat_schedule["enforce-memory-lifecycle"]
    assert schedule["task"] == "backend.workers.tasks.enforce_memory_lifecycle_task"
    assert schedule["kwargs"]["limit"] <= 200
    assert enforce_memory_lifecycle_task.name == schedule["task"]
    reindex = celery_app.conf.beat_schedule["reindex-native-memories"]
    assert reindex["task"] == reindex_native_memories_task.name
    assert reindex["kwargs"]["limit"] <= 200
