"""PostgreSQL integration checks for the versioned RAG health contract."""

from __future__ import annotations

import os
from dataclasses import replace
from uuid import uuid4

import pytest
from backend.modules.identity.models import User
from backend.modules.rag.config import RagConfig, validate_rag_index_health
from backend.modules.rag.domain import DocumentChunk
from backend.modules.rag.embedding_registry import resolve_embedding_spec
from backend.modules.rag.indexing import EmbeddingIndexService, ann_index_name
from backend.modules.rag.models import (
    RagChunk,
    RagDocument,
    RagDocumentRevision,
    RagEmbeddingModel,
    RagIndexVersion,
)
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytestmark = [pytest.mark.rag, pytest.mark.integration, pytest.mark.postgres]


def _database_url() -> str:
    url = os.environ.get("RAG_INTEGRATION_DATABASE_URL")
    if url:
        return url
    if os.environ.get("CI"):
        pytest.fail("RAG_INTEGRATION_DATABASE_URL is required in CI")
    pytest.skip("RAG_INTEGRATION_DATABASE_URL is required for RAG integration tests")


@pytest.mark.asyncio
@pytest.mark.parametrize("dimensions", [1024, 1536])
async def test_health_accepts_active_model_specific_generation(dimensions: int) -> None:
    url = _database_url()
    engine = create_async_engine(url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            base = RagConfig.from_settings()
            config = replace(
                base,
                enabled=True,
                embedding_provider="local",
                embedding_model=f"health-test-{dimensions}",
                embedding_model_version="v1",
                embedding_dimensions=dimensions,
                expected_vector_dimensions=dimensions,
                embedding_preprocessing_version="test-preprocessing",
                require_ann_index=True,
            )
            spec = resolve_embedding_spec(config)
            user = User(
                email=f"health-{dimensions}-{uuid4().hex}@example.invalid",
                password_hash="disabled",
            )
            db.add(user)
            await db.flush()
            document = RagDocument(
                user_id=user.id,
                filename="health.txt",
                original_filename="health.txt",
                content_type="text/plain",
                status="indexed",
            )
            db.add(document)
            await db.flush()
            revision = RagDocumentRevision(
                document_id=document.id,
                embedding_provider=spec.provider,
                embedding_model=spec.model,
                embedding_model_version=spec.model_version,
                embedding_dimensions=spec.dimensions,
                embedding_preprocessing_version=spec.preprocessing_version,
                index_version=spec.index_version,
            )
            db.add(revision)
            await db.flush()
            document.current_revision_id = revision.id
            chunk = RagChunk(
                user_id=user.id,
                document_id=document.id,
                revision_id=revision.id,
                chunk_index=0,
                content="health check content",
                token_count=3,
            )
            db.add(chunk)
            await db.flush()

            service = EmbeddingIndexService(db)
            model = await service.get_or_create_model(spec)
            index = await service.begin_index(key=spec.key, model=model)
            await service.store_embedded_chunks(
                index,
                model,
                [
                    DocumentChunk(
                        id=chunk.id,
                        document_id=document.id,
                        user_id=user.id,
                        chunk_index=0,
                        content=chunk.content,
                        token_count=3,
                        embedding=[0.1] * dimensions,
                    )
                ],
            )
            await service.ensure_ann_index(index=index, model=model)
            await service.activate(index)
            await db.commit()

            await validate_rag_index_health(db, config=config, strict=True)

            await db.execute(text(f'DROP INDEX IF EXISTS "{ann_index_name(index.id)}"'))
            await db.execute(delete(User).where(User.id == user.id))
            await db.execute(delete(RagIndexVersion).where(RagIndexVersion.id == index.id))
            await db.execute(delete(RagEmbeddingModel).where(RagEmbeddingModel.id == model.id))
            await db.commit()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_health_allows_empty_database_before_first_ingestion() -> None:
    url = _database_url()
    engine = create_async_engine(url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            base = RagConfig.from_settings()
            config = replace(
                base,
                enabled=True,
                embedding_provider="local",
                embedding_model="fresh-install-model",
                embedding_model_version="v1",
                embedding_dimensions=1024,
                expected_vector_dimensions=1024,
                embedding_preprocessing_version="fresh-install",
                require_ann_index=True,
            )
            await validate_rag_index_health(db, config=config, strict=True)
    finally:
        await engine.dispose()
