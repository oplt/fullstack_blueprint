from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from backend.modules.identity.models import User
from backend.modules.identity.public import UserSummary, get_active_user, get_user
from backend.modules.notifications.public import record_in_app_notification
from backend.modules.projects.errors import ProjectError, ProjectErrorCode
from backend.modules.projects.permissions import SqlAlchemyProjectAccessPort
from backend.modules.projects.repository import ProjectsRepository
from backend.modules.projects.schemas import ProjectTaskCreate
from backend.modules.projects.service import ProjectsService
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_identity_public_lookup_returns_only_display_fields(monkeypatch) -> None:
    db = AsyncMock(spec=AsyncSession)
    user = User(id="member", email="member@example.test", full_name="Member")
    lookup = AsyncMock(return_value=user)
    monkeypatch.setattr(
        "backend.modules.identity.public.UsersRepository.get_active_user_by_id", lookup
    )

    summary = await get_active_user(db, user.id)

    assert summary == UserSummary(id=user.id, email=user.email, full_name=user.full_name)
    assert not hasattr(summary, "password_hash")
    lookup.assert_awaited_once_with(user.id)
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_identity_public_unfiltered_lookup_preserves_tool_actor_policy(monkeypatch) -> None:
    db = AsyncMock(spec=AsyncSession)
    user = User(id="actor", email="actor@example.test", is_active=False)
    lookup = AsyncMock(return_value=user)
    monkeypatch.setattr("backend.modules.identity.public.IdentityRepository.get_user_by_id", lookup)

    summary = await get_user(db, user.id)

    assert summary == UserSummary(id=user.id, email=user.email, full_name=None)
    lookup.assert_awaited_once_with(user.id)


@pytest.mark.asyncio
async def test_project_read_model_does_not_return_identity_orm_row() -> None:
    db = AsyncMock(spec=AsyncSession)
    task = SimpleNamespace(id="task-1")
    user = SimpleNamespace(id="user-2", email="a@example.test", full_name="A")
    result = MagicMock()
    result.tuples.return_value.first.return_value = (task, user)
    db.execute.return_value = result

    row = await ProjectsRepository(db).get_task_with_assignee("project-1", task.id)

    assert row == (task, UserSummary(id="user-2", email="a@example.test", full_name="A"))
    assert row[1] is not user


@pytest.mark.asyncio
async def test_project_member_read_model_returns_user_summary() -> None:
    db = AsyncMock(spec=AsyncSession)
    member = SimpleNamespace(user_id="user-2", role="viewer")
    user = SimpleNamespace(id="user-2", email="a@example.test", full_name=None)
    result = MagicMock()
    result.tuples.return_value.all.return_value = [(member, user)]
    db.execute.return_value = result
    db.scalar.return_value = 1

    rows, total = await ProjectsRepository(db).list_members_with_users(
        "project-1", limit=50, offset=0
    )

    assert rows == [(member, UserSummary(id="user-2", email="a@example.test", full_name=None))]
    assert total == 1


@pytest.mark.asyncio
async def test_project_task_list_preserves_unassigned_task() -> None:
    db = AsyncMock(spec=AsyncSession)
    db.scalar.return_value = 1
    task = SimpleNamespace(id="task-1")
    result = MagicMock()
    result.tuples.return_value.all.return_value = [(task, None)]
    db.execute.return_value = result

    rows, total = await ProjectsRepository(db).list_tasks_with_assignees("project-1")

    assert rows == [(task, None)]
    assert total == 1


@pytest.mark.asyncio
async def test_assignment_uses_caller_session_for_notification(monkeypatch) -> None:
    db = AsyncMock(spec=AsyncSession)
    service = ProjectsService(db)
    record = AsyncMock()
    monkeypatch.setattr("backend.modules.projects.service.record_in_app_notification", record)
    project = SimpleNamespace(name="Project")
    task = SimpleNamespace(title="Task")
    actor = UserSummary(id="actor", email="actor@example.test", full_name="Actor")
    assignee = UserSummary(id="member", email="member@example.test", full_name="Member")

    await service._notify_assignment(project, task, actor, None, assignee)

    assert record.await_args.args == (db,)
    assert record.await_args.kwargs["user_id"] == "member"
    assert record.await_args.kwargs["notification_type"] == "task_assigned"
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_assignee_still_requires_active_project_membership(monkeypatch) -> None:
    service = ProjectsService(AsyncMock(spec=AsyncSession))
    service.repo.get_membership = AsyncMock(return_value=None)
    user = UserSummary(id="member", email="member@example.test", full_name=None)
    monkeypatch.setattr(
        "backend.modules.projects.service.get_active_user", AsyncMock(return_value=user)
    )

    with pytest.raises(ProjectError) as exc:
        await service._require_assignee("project-1", user.id)

    assert exc.value.code == ProjectErrorCode.ASSIGNEE_NOT_MEMBER


@pytest.mark.asyncio
async def test_project_access_port_denies_missing_membership() -> None:
    db = AsyncMock(spec=AsyncSession)
    access = SqlAlchemyProjectAccessPort(db)
    access._repo.get_by_id_for_user = AsyncMock(return_value=None)

    with pytest.raises(ProjectError) as exc:
        await access.ensure_project_access("user-1", "project-1")

    assert exc.value.code == ProjectErrorCode.PROJECT_ACCESS_DENIED


@pytest.mark.asyncio
async def test_project_service_reports_missing_project_without_http_dependency() -> None:
    service = ProjectsService(AsyncMock(spec=AsyncSession))
    service.repo.get_by_id_for_user = AsyncMock(return_value=None)

    with pytest.raises(ProjectError) as exc:
        await service.get_project("user-1", "project-1")

    assert exc.value.code == ProjectErrorCode.PROJECT_NOT_FOUND


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role", "required_role", "expected_code"),
    [
        ("viewer", "editor", ProjectErrorCode.EDITOR_REQUIRED),
        (None, "editor", ProjectErrorCode.EDITOR_REQUIRED),
        ("editor", "owner", ProjectErrorCode.OWNER_REQUIRED),
        (None, "owner", ProjectErrorCode.OWNER_REQUIRED),
    ],
)
async def test_project_write_role_failures_remain_typed(
    role: str | None, required_role: str, expected_code: ProjectErrorCode
) -> None:
    service = ProjectsService(AsyncMock(spec=AsyncSession))
    project = SimpleNamespace(id="project-1")
    service.repo.get_by_id_for_user = AsyncMock(return_value=project)
    service.repo.get_membership = AsyncMock(
        return_value=SimpleNamespace(role=role) if role else None
    )

    with pytest.raises(ProjectError) as exc:
        if required_role == "editor":
            await service._require_project_editor("user-1", project.id)
        else:
            await service._require_project_owner("user-1", project.id)

    assert exc.value.code == expected_code


@pytest.mark.asyncio
async def test_notification_record_participates_without_committing() -> None:
    db = AsyncMock(spec=AsyncSession)
    await record_in_app_notification(
        db,
        user_id="member",
        notification_type="task_assigned",
        title="Task assigned",
        body="Actor assigned a task",
    )

    row = db.add.call_args.args[0]
    assert (row.user_id, row.type, row.title, row.body) == (
        "member",
        "task_assigned",
        "Task assigned",
        "Actor assigned a task",
    )
    db.flush.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_project_task_records_notification_before_owning_commit(monkeypatch) -> None:
    events: list[str] = []
    db = AsyncMock(spec=AsyncSession)

    async def commit() -> None:
        events.append("commit")

    async def record(*args, **kwargs) -> None:  # noqa: ARG001
        events.append("notification")

    db.commit.side_effect = commit
    service = ProjectsService(db)
    project = SimpleNamespace(id="project-1", name="Project", owner_id="owner")
    task = SimpleNamespace(id="task-1", title="Task", due_date=None, status="todo")
    actor = UserSummary(id="owner", email="owner@example.test", full_name="Owner")
    assignee = UserSummary(id="member", email="member@example.test", full_name=None)
    service.repo.get_by_id_for_user = AsyncMock(return_value=project)
    service.repo.get_membership = AsyncMock(return_value=SimpleNamespace(role="owner"))
    service.repo.lock_task_ordering = AsyncMock()
    service.repo.get_next_task_position = AsyncMock(return_value=0)
    service.repo.create_task = AsyncMock(return_value=task)
    service.repo.get_task_with_assignee = AsyncMock(return_value=(task, assignee))
    service._invalidate_project_view_caches = AsyncMock()
    monkeypatch.setattr(
        "backend.modules.projects.service.get_active_user", AsyncMock(return_value=assignee)
    )
    monkeypatch.setattr("backend.modules.projects.service.record_in_app_notification", record)

    result = await service.create_task(
        actor.id,
        actor,
        project.id,
        ProjectTaskCreate(title="Task", status="todo", assignee_id=assignee.id),
    )

    assert result == (task, assignee)
    assert events == ["notification", "commit"]
    service._invalidate_project_view_caches.assert_awaited_once_with(project.id)
