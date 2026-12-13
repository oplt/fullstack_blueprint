"""Guard the project listing against per-row queries."""

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import event, text

from backend.core.db import session
from backend.modules.identity.models import User
from backend.modules.projects.repository import ProjectsRepository


@pytest.mark.integration
@pytest.mark.asyncio
async def test_project_list_query_budget(migrated_db) -> None:
    _, database = migrated_db
    user_id = uuid4().hex
    database.add(User(id=user_id, email=f"{user_id}@example.test", password_hash=user_id))
    await database.flush()
    repository = ProjectsRepository(database)
    for index in range(100):
        await repository.create(user_id, f"Project {index}", None)
    await database.flush()
    connection = (await database.connection()).sync_connection
    statements = []

    def count_query(_conn, _cursor, statement, _params, _context, _executemany):
        statements.append(statement)

    event.listen(connection, "before_cursor_execute", count_query)
    try:
        for limit in (10, 100):
            statements.clear()
            projects, total = await repository.list_accessible_by_user(user_id, limit=limit)
            assert total == 100
            assert len(projects) == limit
            assert len(statements) <= 2
    finally:
        event.remove(connection, "before_cursor_execute", count_query)


@pytest.mark.integration
@pytest.mark.connection_leaks
@pytest.mark.asyncio
@pytest.mark.usefixtures("migrated_db")
@pytest.mark.parametrize("failure", [None, RuntimeError, asyncio.CancelledError])
async def test_worker_session_returns_connection(failure: type[BaseException] | None) -> None:
    """The worker session override must return checked-out connections on every exit path."""
    engine, token = session.install_worker_engine()
    try:
        pool = engine.sync_engine.pool
        if failure is None:
            async with session.SessionLocal() as database:
                await database.execute(text("SELECT 1"))
                assert pool.checkedout() == 1
        else:
            with pytest.raises(failure, match="simulated failure"):
                async with session.SessionLocal() as database:
                    await database.execute(text("SELECT 1"))
                    assert pool.checkedout() == 1
                    raise failure("simulated failure")
        assert pool.checkedout() == 0
        async with session.SessionLocal() as database:
            assert await database.scalar(text("SELECT 1")) == 1
        assert pool.checkedout() == 0
    finally:
        session.uninstall_worker_engine(token)
        await engine.dispose()
