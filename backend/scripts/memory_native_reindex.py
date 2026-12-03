"""Dry-run or explicitly add embeddings for the configured native model."""

import argparse
import asyncio
import json
from dataclasses import asdict

from backend.core.config import settings
from backend.modules.memory.config import MemoryConfig, validate_memory_config
from backend.modules.memory.native_reindex import NativeMemoryReindexer
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


async def run(*, apply: bool) -> None:
    config = MemoryConfig.from_settings()
    validate_memory_config(config)
    engine = create_async_engine(settings.DATABASE_URL)
    try:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        report = await NativeMemoryReindexer(sessions, config).run(apply=apply)
        print(json.dumps(asdict(report)))  # noqa: T201 - CLI result
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Re-embed native memories for the local model")
    parser.add_argument("--apply", action="store_true", help="write missing embeddings")
    parser.add_argument("--approved", action="store_true", help="confirm operator approval")
    args = parser.parse_args()
    if args.apply and not args.approved:
        parser.error("--apply requires --approved")
    asyncio.run(run(apply=args.apply))


if __name__ == "__main__":
    main()
