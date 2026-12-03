"""Explicit administrative import. Dry-run is the default; no remote deletes."""

import argparse
import asyncio
import json
from dataclasses import asdict

from backend.core.config import settings
from backend.modules.memory.config import MemoryConfig, validate_memory_config
from backend.modules.memory.native_import import NativeMemoryImporter
from backend.modules.memory.provider import close_memory_providers
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


async def run(*, apply: bool, rollback: bool) -> None:
    config = MemoryConfig.from_settings()
    validate_memory_config(config)
    engine = create_async_engine(settings.DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        importer = NativeMemoryImporter(sessions, config)
        if rollback:
            print(json.dumps({"rolled_back": await importer.rollback()}))  # noqa: T201 - CLI result
        else:
            print(json.dumps(asdict(await importer.run(apply=apply))))  # noqa: T201 - CLI result
    finally:
        await close_memory_providers()
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate or import Mem0 memories to PostgreSQL")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="write validated rows and checkpoints")
    mode.add_argument("--rollback", action="store_true", help="restore unchanged imported rows")
    parser.add_argument(
        "--approved", action="store_true", help="confirm an administrator approved the write"
    )
    parser.add_argument(
        "--orphans-reconciled",
        action="store_true",
        help="confirm provider-only records were reviewed separately",
    )
    args = parser.parse_args()
    if (args.apply or args.rollback) and not args.approved:
        parser.error("--apply and --rollback require --approved")
    if args.apply and not args.orphans_reconciled:
        parser.error("--apply requires --orphans-reconciled")
    asyncio.run(run(apply=args.apply, rollback=args.rollback))


if __name__ == "__main__":
    main()
