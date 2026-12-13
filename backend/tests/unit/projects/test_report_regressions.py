from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.calendar import service as calendar_service
from backend.modules.calendar.schemas import CalendarItemResponse
from backend.modules.calendar.service import CalendarService
from backend.modules.identity.public import UserSummary
from backend.modules.projects import public as project_public
from backend.modules.projects.errors import ProjectError, ProjectErrorCode
from backend.modules.projects.schemas import (
    ProjectResponse,
    ProjectTaskCreate,
    ProjectTaskMoveRequest,
    ProjectTaskUpdate,
)
from backend.modules.projects.service import ProjectsService
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_revoked_project_is_not_returned_from_cached_list(monkeypatch) -> None:
    service = ProjectsService(AsyncMock(spec=AsyncSession))
    cached = ProjectResponse(
        id="revoked", name="Old", description=None, created_at=datetime.now(UTC)
    )
    monkeypatch.setattr(
        "backend.modules.projects.service.get_cached_model_list",
        AsyncMock(return_value=([cached], 1)),
    )
    monkeypatch.setattr("backend.modules.projects.service.set_cached_model_list", AsyncMock())
    service.repo.accessible_project_count = AsyncMock(return_value=0)
    service.repo.list_accessible_by_user = AsyncMock(return_value=([], 0))

    assert await service.list_projects("former-member") == ([], 0)
    service.repo.list_accessible_by_user.assert_awaited_once()


@pytest.mark.asyncio
async def test_revoked_project_calendar_page_reads_current_memberships(monkeypatch) -> None:
    service = CalendarService(AsyncMock(spec=AsyncSession))
    day = datetime.now(UTC).date()
    service.repo.count_entries_by_user_and_range = AsyncMock(return_value=0)
    monkeypatch.setattr(calendar_service, "count_due_tasks", AsyncMock(return_value=0))

    assert await service.list_items_page(
        SimpleNamespace(id="former-member"), day, day, limit=50, offset=0
    ) == ([], 0)
    calendar_service.count_due_tasks.assert_awaited_once_with(service.db, "former-member", day, day)


@pytest.mark.asyncio
async def test_calendar_page_merges_bounded_sources_in_date_order(monkeypatch) -> None:
    service = CalendarService(AsyncMock(spec=AsyncSession))
    day = datetime.now(UTC).date()
    entries = [SimpleNamespace(id=f"entry-{i}") for i in range(3)]
    tasks = [SimpleNamespace(id=f"task-{i}") for i in range(3)]
    service.repo.count_entries_by_user_and_range = AsyncMock(return_value=3)
    count_tasks = AsyncMock(return_value=3)
    list_tasks = AsyncMock(return_value=tasks)
    monkeypatch.setattr(calendar_service, "count_due_tasks", count_tasks)
    monkeypatch.setattr(calendar_service, "list_due_tasks", list_tasks)
    service.repo.list_entries_by_user_and_range = AsyncMock(
        side_effect=lambda *_args, limit: entries[:limit]
    )
    service._entry_to_response = lambda entry: CalendarItemResponse(
        id=entry.id,
        source="planner",
        type="event",
        title=entry.id,
        description=None,
        date=day,
        created_at=datetime(2026, 1, 1, int(entry.id[-1]), tzinfo=UTC),
    )
    service._task_to_response = lambda task: CalendarItemResponse(
        id=task.id,
        source="task",
        type="task",
        title=task.id,
        description=None,
        date=day,
        created_at=datetime(2026, 1, 1, int(task.id[-1]), 30, tzinfo=UTC),
    )

    page, total = await service.list_items_page(
        SimpleNamespace(id="user"), day, day, limit=2, offset=2
    )

    assert total == 6
    assert [item.id for item in page] == ["entry-1", "task-1"]
    assert service.repo.list_entries_by_user_and_range.await_args.kwargs["limit"] == 4
    list_tasks.assert_awaited_once_with(service.db, "user", day, day, limit=4)


@pytest.mark.asyncio
async def test_task_reload_failure_does_not_commit() -> None:
    db = AsyncMock(spec=AsyncSession)
    service = ProjectsService(db)
    project = SimpleNamespace(id="project", name="Project")
    actor = UserSummary(id="owner", email="owner@example.test", full_name="Owner")
    service._require_project_editor = AsyncMock(return_value=project)
    service.repo.lock_task_ordering = AsyncMock()
    service.repo.get_next_task_position = AsyncMock(return_value=0)
    service.repo.create_task = AsyncMock(return_value=SimpleNamespace(id="task", due_date=None))
    service.repo.get_task_with_assignee = AsyncMock(return_value=None)

    with pytest.raises(ProjectError) as error:
        await service.create_task(
            actor.id,
            actor,
            project.id,
            ProjectTaskCreate(title="Task", status="todo", priority="medium"),
        )

    assert error.value.code == ProjectErrorCode.CREATED_TASK_RELOAD_FAILED
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_task_move_updates_only_affected_position_intervals() -> None:
    db = AsyncMock(spec=AsyncSession)
    service = ProjectsService(db)
    project = SimpleNamespace(id="project")
    task = SimpleNamespace(id="task", status="todo", position=1)
    anchor = SimpleNamespace(id="anchor", status="todo", position=3)
    actor = UserSummary(id="owner", email="owner@example.test", full_name="Owner")
    service._require_project_editor = AsyncMock(return_value=project)
    service.repo.lock_task_ordering = AsyncMock()
    service.repo.get_task_by_id = AsyncMock(side_effect=[task, anchor])
    service.repo.shift_task_positions = AsyncMock()
    service.repo.get_task_with_assignee = AsyncMock(return_value=(task, None))

    await service.move_task(
        actor.id,
        actor,
        project.id,
        ProjectTaskMoveRequest(task_id="task", status="todo", before_task_id="anchor"),
        commit=False,
    )

    assert task.position == 2
    assert service.repo.shift_task_positions.await_count == 2
    assert service.repo.shift_task_positions.await_args_list[0].kwargs == {"start": 2, "delta": -1}
    assert service.repo.shift_task_positions.await_args_list[1].kwargs == {"start": 2, "delta": 1}
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_task_status_update_shifts_target_column_positions() -> None:
    db = AsyncMock(spec=AsyncSession)
    service = ProjectsService(db)
    project = SimpleNamespace(id="project")
    task = SimpleNamespace(id="task", status="todo", position=1, assignee_id=None, due_date=None)
    actor = UserSummary(id="owner", email="owner@example.test", full_name="Owner")
    service._require_project_editor = AsyncMock(return_value=project)
    service.repo.lock_task_ordering = AsyncMock()
    service.repo.get_task_by_id = AsyncMock(return_value=task)
    service.repo.get_next_task_position = AsyncMock(return_value=3)
    service.repo.shift_task_positions = AsyncMock()
    service.repo.get_task_with_assignee = AsyncMock(return_value=(task, None))
    service._notify_assignment = AsyncMock()
    service._notify_due_date_change = AsyncMock()
    service._notify_status_change = AsyncMock()

    await service.update_task(
        actor.id,
        actor,
        project.id,
        task.id,
        ProjectTaskUpdate(status="done"),
        commit=False,
    )

    assert task.status == "done"
    assert task.position == 3
    assert service.repo.shift_task_positions.await_args_list[0].kwargs == {
        "start": 2,
        "delta": -1,
    }
    assert service.repo.shift_task_positions.await_args_list[1].kwargs == {
        "start": 3,
        "delta": 1,
    }
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_project_public_calendar_operations_return_typed_scoped_data(monkeypatch) -> None:
    day = datetime.now(UTC).date()
    task = SimpleNamespace(
        id="task-1",
        title="Review",
        description=None,
        due_date=day,
        priority="high",
        status="todo",
        created_at=datetime.now(UTC),
    )
    project = SimpleNamespace(id="project-1", name="Workspace")
    repository = SimpleNamespace(
        list_tasks_due_for_user=AsyncMock(return_value=[(task, project)]),
        get_membership=AsyncMock(return_value=object()),
    )
    monkeypatch.setattr(project_public, "ProjectsRepository", lambda _db: repository)

    rows = await project_public.list_due_tasks(AsyncMock(), "member-1", day, day, limit=5)

    assert rows == [
        project_public.ProjectCalendarTask(
            id="task-1",
            title="Review",
            description=None,
            due_date=day,
            priority="high",
            status="todo",
            created_at=task.created_at,
            project_id="project-1",
            project_name="Workspace",
        )
    ]
    assert await project_public.has_project_membership(AsyncMock(), "project-1", "member-1")
    repository.list_tasks_due_for_user.assert_awaited_once_with("member-1", day, day, limit=5)
    repository.get_membership.assert_awaited_once_with("project-1", "member-1")
