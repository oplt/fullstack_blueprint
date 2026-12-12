"""Lazy database fixtures shared by integration and migration tests."""

from __future__ import annotations

import asyncio
import os
from contextlib import AsyncExitStack
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command
from backend.core.config import settings
from backend.core.db import session
from backend.modules.ai.models import (
    AiEvaluationCase,
    AiEvaluationDataset,
    AiPromptTemplate,
    AiPromptVersion,
)
from backend.modules.identity.models import User

BACKEND_ROOT = Path(__file__).resolve().parents[2]


@pytest_asyncio.fixture
async def migrated_db(monkeypatch, request):
    """Provision a disposable PostgreSQL database migrated to the current head."""
    url = make_url(os.environ["DATABASE_URL"])
    if url.port == 1 and url.database == "unused":
        pytest.skip("Requires disposable PostgreSQL with pgvector")

    name = f"test_backend_{uuid4().hex}"
    async with AsyncExitStack() as cleanup:
        admin = await asyncpg.connect(url.set(drivername="postgresql").render_as_string(False))
        cleanup.push_async_callback(admin.close)
        await admin.execute(f'CREATE DATABASE "{name}"')
        cleanup.push_async_callback(admin.execute, f'DROP DATABASE "{name}" WITH (FORCE)')
        db_url = url.set(database=name)
        monkeypatch.setattr(settings, "DATABASE_URL", db_url.render_as_string(False))
        config = Config()
        config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
        await asyncio.to_thread(command.upgrade, config, getattr(request, "param", "head"))
        engine = create_async_engine(db_url)
        cleanup.push_async_callback(engine.dispose)
        async with AsyncSession(engine) as database:
            yield config, database


async def _seed_evaluation(database: AsyncSession, user_id: str):
    user = User(id=user_id, email=f"{user_id}@example.test", password_hash=user_id)
    database.add(user)
    await database.flush()
    template = AiPromptTemplate(user_id=user_id, key=f"test-{user_id}", name="test")
    dataset = AiEvaluationDataset(user_id=user_id, name="test")
    database.add_all([template, dataset])
    await database.flush()
    version = AiPromptVersion(
        prompt_template_id=template.id,
        version_number=1,
        model_name="test-model",
        user_prompt_template="question",
        system_prompt="original",
    )
    database.add(version)
    cases = [
        AiEvaluationCase(dataset_id=dataset.id, expected_output_text="answer") for _ in range(7)
    ]
    database.add_all(cases)
    await database.commit()
    return user, dataset.id, version.id, [case.id for case in cases]


@pytest_asyncio.fixture
async def evaluation_db(monkeypatch, request):
    """Provide an isolated evaluation session against an already migrated database."""
    url = make_url(os.environ["DATABASE_URL"])
    if url.port == 1 and url.database == "unused":
        pytest.skip("Requires migrated disposable PostgreSQL")
    pool_size = getattr(request, "param", 4)
    engine = create_async_engine(url, pool_size=pool_size, max_overflow=0, pool_timeout=5)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(session, "SessionLocal", sessions)
    user_id = uuid4().hex
    try:
        async with sessions() as database:
            user, dataset_id, version_id, case_ids = await _seed_evaluation(database, user_id)
            yield sessions, database, user, dataset_id, version_id, case_ids
    finally:
        try:
            async with sessions.begin() as cleanup:
                await cleanup.execute(User.__table__.delete().where(User.id == user_id))
        finally:
            await engine.dispose()
