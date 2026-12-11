"""Request-scoped PostgreSQL memory provider; registry owns access and lifecycle."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import bindparam, cast, delete, func, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.processing_policy import current_policy, ensure_embeddings_allowed
from backend.core.vectors import can_index_embedding
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import MemoryItem, MemoryLevel, MemoryMetadata, MemoryType
from backend.modules.memory.governance import memory_content_hash
from backend.modules.memory.metadata import hydrate_record
from backend.modules.memory.models import (
    MemoryRegistry,
    NativeMemoryContent,
    NativeMemoryEmbedding,
    NativeMemoryEntity,
)
from backend.modules.memory.provider import build_entity_filters
from backend.modules.memory.provider_contract import (
    MemoryProviderUnavailableError,
    ProviderCapabilities,
)
from backend.modules.memory.ranking import lexical_terms
from backend.modules.rag.embedding_registry import EmbeddingModelSpec
from backend.modules.rag.embeddings import EmbeddingService

NATIVE_PREFIX = "native:"
IMPORTABLE_STATUSES = ("active", "corrected", "superseded", "archived")


def native_embedding_identity(spec: EmbeddingModelSpec) -> str:
    if spec.distance_metric != "cosine":
        raise RuntimeError("Native memory requires cosine embedding distance")
    payload = f"{spec.key}\0{spec.dimensions}\0cosine"
    return hashlib.sha256(payload.encode()).hexdigest()


async def delete_native_registry_rows(db: AsyncSession, registry_id: str) -> None:
    """Delete native content/embedding/entity rows without provider or model I/O."""
    for model in (NativeMemoryEmbedding, NativeMemoryEntity, NativeMemoryContent):
        await db.execute(delete(model).where(model.registry_id == registry_id))


class NativeMemoryProvider:
    capabilities = ProviderCapabilities(server_pagination=True, bounded_relevance=True)
    is_native = True

    def __init__(self, db: AsyncSession, config: MemoryConfig):
        self.db = db
        self.config = config
        self.embeddings = EmbeddingService()
        self.spec = self.embeddings.spec
        self.embedding_identity = native_embedding_identity(self.spec)
        self.instance_id = f"postgres:{self.embedding_identity}"
        self._compatible = False

    @property
    def available(self) -> bool:
        return self.config.enabled and self.config.provider_kind == "postgres"

    async def ensure_compatible(self) -> None:
        """Never silently hide active legacy records after provider selection."""
        if self._compatible:
            return
        legacy = await self.db.scalar(
            select(MemoryRegistry.id)
            .where(
                MemoryRegistry.status.in_(IMPORTABLE_STATUSES),
                ~MemoryRegistry.external_memory_id.startswith(NATIVE_PREFIX),
            )
            .limit(1)
        )
        if legacy is not None:
            raise MemoryProviderUnavailableError("legacy_import_required")
        self._compatible = True

    async def prepare_embedding(self, content: str) -> list[float]:
        ensure_embeddings_allowed(current_policy(), provider_key=self.spec.provider)
        vectors = await self.embeddings.embed_texts([content], role="memory")
        if len(vectors) != 1 or not can_index_embedding(
            vectors[0], expected_dimensions=self.spec.dimensions
        ):
            raise MemoryProviderUnavailableError("invalid_embedding")
        return vectors[0]

    async def persist(
        self,
        row: MemoryRegistry,
        content: str,
        vector: list[float] | None,
        *,
        identity: dict | None,
    ) -> None:
        if (
            not row.external_memory_id.startswith(NATIVE_PREFIX)
            or row.status not in IMPORTABLE_STATUSES
            or row.content_hash is None
            or row.content_hash != memory_content_hash(content)
            or (row.status == "active" and vector is None)
            or (
                vector is not None
                and not can_index_embedding(vector, expected_dimensions=self.spec.dimensions)
            )
        ):
            raise MemoryProviderUnavailableError("invalid_native_write")
        subject = str(identity.get("subject", ""))[:256] if identity else None
        predicate = str(identity.get("predicate", ""))[:256] if identity else None
        self.db.add(
            NativeMemoryContent(
                registry_id=row.id,
                content=content,
                subject=subject or None,
                predicate=predicate or None,
            )
        )
        if vector is not None:
            self.db.add(
                NativeMemoryEmbedding(
                    registry_id=row.id,
                    version=row.version,
                    embedding_identity=self.embedding_identity,
                    dimensions=self.spec.dimensions,
                    embedding=vector,
                    content_hash=row.content_hash,
                )
            )
        for entity in json.loads(row.entities_json or "[]"):
            if isinstance(entity, str) and entity.strip():
                self.db.add(NativeMemoryEntity(registry_id=row.id, entity=entity.strip()[:256]))
        await self.db.flush()

    @staticmethod
    def _item(row: MemoryRegistry, content: str, score: float | None = None) -> MemoryItem:
        item = MemoryItem(
            id=row.external_memory_id,
            content=content,
            metadata=MemoryMetadata(
                memory_level=MemoryLevel(row.memory_level),
                memory_type=MemoryType(row.memory_type or "fact"),
                user_id=row.user_id or "",
                agent_id=row.agent_id or "",
            ),
            score=score,
            score_kind="relevance" if score is not None else "opaque",
        )
        return hydrate_record(row, item)

    def _scope(self, filters: dict[str, Any]):
        level = MemoryLevel(filters["memory_level"])
        user_id = filters["user_id"]
        if not isinstance(user_id, str) or not user_id:
            raise ValueError("Native memory requires owner scope")
        now = datetime.now(UTC)
        clauses = [
            MemoryRegistry.user_id == user_id,
            MemoryRegistry.memory_level == level.value,
            MemoryRegistry.status == "active",
            MemoryRegistry.external_memory_id.startswith(NATIVE_PREFIX),
            MemoryRegistry.consent_status != "withdrawn",
            or_(MemoryRegistry.valid_from.is_(None), MemoryRegistry.valid_from <= now),
            or_(MemoryRegistry.expires_at.is_(None), MemoryRegistry.expires_at > now),
        ]
        if self.config.consent_required:
            clauses.append(MemoryRegistry.consent_status == "explicit")
        if level == MemoryLevel.USER:
            clauses.append(MemoryRegistry.project_id.is_(None))
        elif level == MemoryLevel.AGENT:
            clauses.extend(
                [
                    MemoryRegistry.agent_id == filters["agent_id"],
                    MemoryRegistry.project_id.is_(None),
                ]
            )
        elif level == MemoryLevel.SESSION:
            clauses.extend(
                [
                    MemoryRegistry.agent_id == filters["agent_id"],
                    MemoryRegistry.run_id == filters["run_id"],
                    MemoryRegistry.project_id == filters.get("project_id"),
                ]
            )
        elif level == MemoryLevel.PROJECT:
            clauses.append(MemoryRegistry.project_id == filters["project_id"])
        else:
            if filters.get("project_id") is not None:
                clauses.append(MemoryRegistry.project_id == filters["project_id"])
            else:
                clauses.append(MemoryRegistry.project_id.is_(None))
            if filters.get("run_id") is not None:
                clauses.append(MemoryRegistry.run_id == filters["run_id"])
            else:
                clauses.append(MemoryRegistry.run_id.is_(None))
        return clauses

    async def prepare_query_embedding(self, query: str) -> list[float]:
        """Embed one query under the current processing policy."""
        ensure_embeddings_allowed(current_policy(), provider_key=self.spec.provider)
        vector = await self.embeddings.embed_query(query)
        if not can_index_embedding(vector, expected_dimensions=self.spec.dimensions):
            raise MemoryProviderUnavailableError("invalid_embedding")
        return vector

    async def search_scoped(
        self, *, query: str, filters: dict[str, Any], top_k: int
    ) -> list[MemoryItem]:
        items, _partial = await self.search_scoped_detailed(
            query=query, filters=filters, top_k=top_k
        )
        return items

    async def search_scoped_detailed(
        self,
        *,
        query: str,
        filters: dict[str, Any],
        top_k: int,
        query_vector: list[float] | None = None,
    ) -> tuple[list[MemoryItem], bool]:
        await self.ensure_compatible()
        embedding = NativeMemoryEmbedding
        current_embedding = (
            select(embedding.registry_id)
            .where(
                embedding.registry_id == MemoryRegistry.id,
                embedding.version == MemoryRegistry.version,
                embedding.embedding_identity == self.embedding_identity,
                embedding.dimensions == self.spec.dimensions,
                embedding.content_hash == MemoryRegistry.content_hash,
            )
            .exists()
        )
        stale = await self.db.scalar(
            select(MemoryRegistry.id)
            .join(NativeMemoryContent, NativeMemoryContent.registry_id == MemoryRegistry.id)
            .where(*self._scope(filters), ~current_embedding)
            .limit(1)
        )
        vector = (
            query_vector if query_vector is not None else await self.prepare_query_embedding(query)
        )
        if not can_index_embedding(vector, expected_dimensions=self.spec.dimensions):
            raise MemoryProviderUnavailableError("invalid_embedding")
        dimensions = self.spec.dimensions
        distance = cast(embedding.embedding, Vector(dimensions)).cosine_distance(
            cast(
                bindparam("query_vector", value=vector, type_=Vector(dimensions)),
                Vector(dimensions),
            )
        )
        stmt = (
            select(MemoryRegistry, NativeMemoryContent.content, distance.label("distance"))
            .join(NativeMemoryContent, NativeMemoryContent.registry_id == MemoryRegistry.id)
            .join(embedding, embedding.registry_id == MemoryRegistry.id)
            .where(
                *self._scope(filters),
                embedding.version == MemoryRegistry.version,
                embedding.embedding_identity == self.embedding_identity,
                embedding.dimensions == dimensions,
                embedding.content_hash == MemoryRegistry.content_hash,
            )
            .order_by(distance, MemoryRegistry.id)
            .limit(min(max(1, top_k), 200))
        )
        result = await self.db.execute(stmt)
        rows = result.all()
        return (
            [
                self._item(row, content, max(0.0, min(1.0, 1.0 - float(distance))))
                for row, content, distance in rows
            ],
            stale is not None,
        )

    async def search(  # noqa: PLR0913 - matches the established memory provider facade
        self,
        *,
        query: str,
        memory_level: MemoryLevel,
        user_id: str,
        agent_id: str,
        run_id: str | None,
        project_id: str | None,
        top_k: int,
        extra_filters: dict[str, Any] | None = None,
    ) -> list[MemoryItem]:
        filters = build_entity_filters(
            memory_level=memory_level,
            user_id=user_id,
            agent_id=agent_id,
            run_id=run_id,
            project_id=project_id,
            app_id=self.config.app_id,
            extra_metadata=extra_filters,
        )
        return await self.search_scoped(query=query, filters=filters, top_k=top_k)

    async def lexical_search(
        self, *, query: str, filters: dict[str, Any], top_k: int
    ) -> list[MemoryItem]:
        await self.ensure_compatible()
        terms = sorted(lexical_terms(query))[:16]
        if not terms:
            return []
        tsqueries = [
            func.plainto_tsquery(literal_column("'simple'::regconfig"), term) for term in terms
        ]
        tsquery = tsqueries[0]
        for part in tsqueries[1:]:
            # OR-combine meaningful tokens so natural-language keyword queries
            # are not lost when every term must match (plainto_tsquery ANDs).
            tsquery = tsquery.op("||")(part)
        rank = func.ts_rank_cd(NativeMemoryContent.search_tsv, tsquery)
        stmt = (
            select(MemoryRegistry, NativeMemoryContent.content)
            .join(NativeMemoryContent, NativeMemoryContent.registry_id == MemoryRegistry.id)
            .where(*self._scope(filters), NativeMemoryContent.search_tsv.op("@@")(tsquery))
            .order_by(rank.desc(), MemoryRegistry.id)
            .limit(min(max(1, top_k), 200))
        )
        result = await self.db.execute(stmt)
        return [self._item(row, content) for row, content in result.all()]

    async def get(self, memory_id: str) -> MemoryItem | None:
        if not memory_id.startswith(NATIVE_PREFIX):
            raise MemoryProviderUnavailableError("provider_mismatch")
        await self.ensure_compatible()
        stmt = (
            select(MemoryRegistry, NativeMemoryContent.content)
            .join(NativeMemoryContent, NativeMemoryContent.registry_id == MemoryRegistry.id)
            .where(MemoryRegistry.external_memory_id == memory_id)
        )
        result = (await self.db.execute(stmt)).one_or_none()
        return self._item(*result) if result else None

    async def get_all_scoped(self, *, filters: dict[str, Any], top_k: int) -> list[MemoryItem]:
        await self.ensure_compatible()
        stmt = (
            select(MemoryRegistry, NativeMemoryContent.content)
            .join(NativeMemoryContent, NativeMemoryContent.registry_id == MemoryRegistry.id)
            .where(*self._scope(filters))
            .order_by(MemoryRegistry.created_at.desc(), MemoryRegistry.id)
            .limit(min(max(1, top_k), 200))
        )
        result = await self.db.execute(stmt)
        return [self._item(row, content) for row, content in result.all()]

    async def get_all(
        self,
        *,
        memory_level: MemoryLevel,
        user_id: str,
        agent_id: str,
        run_id: str | None,
        project_id: str | None,
        top_k: int,
    ) -> list[MemoryItem]:
        filters = build_entity_filters(
            memory_level=memory_level,
            user_id=user_id,
            agent_id=agent_id,
            run_id=run_id,
            project_id=project_id,
            app_id=self.config.app_id,
        )
        return await self.get_all_scoped(filters=filters, top_k=top_k)

    async def delete(self, memory_id: str) -> None:
        if not memory_id.startswith(NATIVE_PREFIX):
            raise MemoryProviderUnavailableError("provider_mismatch")
        row_id = await self.db.scalar(
            select(MemoryRegistry.id).where(MemoryRegistry.external_memory_id == memory_id)
        )
        if row_id is None:
            return
        await delete_native_registry_rows(self.db, row_id)

    async def aclose(self) -> None:
        # The request owns the SQLAlchemy session and the shared AI gateway.
        return None
