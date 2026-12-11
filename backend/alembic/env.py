import asyncio
import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.alembic import legacy_tables  # noqa: F401
from backend.alembic.safety import guard_baseline_downgrade
from backend.core.audit import models as audit_models  # noqa: F401
from backend.core.config import settings
from backend.core.db.base import Base
from backend.modules.admin.settings import models as settings_models  # noqa: F401
from backend.modules.ai import models as ai_models  # noqa: F401
from backend.modules.calendar import models as calendar_models  # noqa: F401
from backend.modules.capabilities import models as capability_models  # noqa: F401
from backend.modules.events import models as event_models  # noqa: F401
from backend.modules.identity import models as identity_models  # noqa: F401
from backend.modules.identity.organizations import models as organization_models  # noqa: F401
from backend.modules.integrations import models as integration_models  # noqa: F401
from backend.modules.mcp import models as mcp_models  # noqa: F401
from backend.modules.meetings import models as meeting_models  # noqa: F401
from backend.modules.memory import models as memory_models  # noqa: F401
from backend.modules.messaging import models as messaging_models  # noqa: F401
from backend.modules.notes import models as note_models  # noqa: F401
from backend.modules.notifications import models as notification_models  # noqa: F401
from backend.modules.projects import models as project_models  # noqa: F401
from backend.modules.rag import models as rag_models  # noqa: F401
from backend.modules.speech import models as speech_models  # noqa: F401

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
target_metadata = Base.metadata

config.set_main_option("sqlalchemy.url", settings.DATABASE_URL.replace("%", "%%"))

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        migration_context = context.get_context()
        if "destination_rev" in migration_context.opts:
            guard_baseline_downgrade(
                connection,
                context.script,
                migration_context.get_current_heads(),
                context.get_revision_argument(),
            )
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.

    """

    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
