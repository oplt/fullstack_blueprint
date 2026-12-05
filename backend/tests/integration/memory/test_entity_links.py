"""Entity names and aliases never merge across memory owners."""

import os

import pytest
import sqlalchemy as sa
from backend.modules.memory.entity_index import MemoryEntityIndex
from backend.modules.memory.models import (
    MemoryEntity,
    MemoryEntityAlias,
    MemoryEntityLink,
    MemoryRegistry,
)
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@pytest.mark.asyncio
async def test_entity_links_are_scoped_and_deleted_with_registry() -> None:
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Requires an explicitly disposable PostgreSQL database")
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            await connection.execute(sa.text("INSERT INTO users VALUES ('u1'), ('u2')"))
            for table in (
                MemoryRegistry.__table__,
                MemoryEntity.__table__,
                MemoryEntityAlias.__table__,
                MemoryEntityLink.__table__,
            ):
                await connection.run_sync(table.create)
        async with AsyncSession(engine) as db:
            first = MemoryRegistry(
                id="one", external_memory_id="one", user_id="u1", memory_level="user"
            )
            second = MemoryRegistry(
                id="two", external_memory_id="two", user_id="u2", memory_level="user"
            )
            db.add_all([first, second])
            await db.flush()
            await MemoryEntityIndex(db).replace(first, ["Alex", "Postgres"])
            await MemoryEntityIndex(db).replace(second, ["Alex", "PostgreSQL"])
            await db.commit()
        async with AsyncSession(engine) as db:
            links = (await db.scalars(sa.select(MemoryEntityLink))).all()
            assert len(links) == 4
            alex = (
                await db.scalars(
                    sa.select(MemoryEntity).where(MemoryEntity.canonical_label == "Alex")
                )
            ).all()
            assert len(alex) == 2 and alex[0].owner_user_id != alex[1].owner_user_id
            await db.delete(await db.get(MemoryRegistry, "one"))
            await db.commit()
        async with AsyncSession(engine) as db:
            assert len((await db.scalars(sa.select(MemoryEntityLink))).all()) == 2
    finally:
        async with engine.begin() as connection:
            for table in (
                MemoryEntityLink.__table__,
                MemoryEntityAlias.__table__,
                MemoryEntity.__table__,
                MemoryRegistry.__table__,
            ):
                await connection.run_sync(
                    lambda sync, target=table: target.drop(sync, checkfirst=True)
                )
            await connection.execute(sa.text("DROP TABLE IF EXISTS users"))
        await engine.dispose()
