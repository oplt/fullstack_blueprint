from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from itertools import zip_longest
from time import perf_counter
from typing import Any, Literal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.processing_policy import (
    PolicyViolation,
    current_policy,
    ensure_embeddings_allowed,
    ensure_text_allowed,
)
from backend.modules.memory import telemetry
from backend.modules.memory.cache import (
    invalidate_memory_search_cache,
)
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.consolidation import (
    ConsolidationDecision,
    MemoryConsolidator,
)
from backend.modules.memory.domain import (
    AgentScope,
    ConsolidationOperation,
    MemoryCandidate,
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemoryOperation,
    MemoryPrivacy,
    MemorySearchOutcome,
    MemorySearchRequest,
    MemorySearchStatus,
    MemorySource,
    MemoryType,
    MemoryWriteResult,
    default_level_for_type,
)
from backend.modules.memory.entities import resolve_entities
from backend.modules.memory.extraction import ExtractionContext, MemoryExtractor
from backend.modules.memory.governance import (
    evaluate_memory_governance,
    memory_content_hash,
    provenance_payload,
)
from backend.modules.memory.management import MemoryManagement
from backend.modules.memory.metadata import (
    aware_utc,
    hydrate_record,
    proposal_identity,
    provider_metadata,
    validate_provenance,
    validate_revision,
)
from backend.modules.memory.models import MemoryAuditLog, MemoryRegistry
from backend.modules.memory.policies import MemoryPolicyService, contains_secret, session_expires_at
from backend.modules.memory.prompts import MEMORY_PROMPT_VERSION
from backend.modules.memory.provider import Mem0Client
from backend.modules.memory.provider_config import provider_endpoint, vector_endpoint
from backend.modules.memory.ranking import MemoryRanker
from backend.modules.memory.relations import MAX_RELATIONS, identify_candidate
from backend.modules.memory.repository import (
    MemoryAuditRepository,
    MemoryRegistryRepository,
)
from backend.modules.memory.retrieval import MemoryContextBuilder, included_memory_items
from backend.modules.memory.search import retrieve_channels
from backend.modules.memory.sources import MemorySourceRepository
from backend.modules.memory.vector_store import NATIVE_PREFIX, NativeMemoryProvider
from backend.modules.projects.permissions import ProjectAccessPort, SqlAlchemyProjectAccessPort

logger = logging.getLogger(__name__)


def _agent_scope_for_level(level: MemoryLevel) -> AgentScope | None:
    if level == MemoryLevel.AGENT:
        return AgentScope.USER_AGENT
    return None


def _effective_memory_expiry(
    valid_from: datetime | None,
    requested_expiry: datetime | None,
    retention_expiry: datetime | None,
) -> datetime | None:
    for value in (valid_from, requested_expiry):
        if value is not None and value.utcoffset() is None:
            raise ValueError("Memory validity timestamps must include a timezone")
    if valid_from and requested_expiry and valid_from >= requested_expiry:
        raise ValueError("valid_from must precede expires_at")
    expiry = (
        min(requested_expiry, retention_expiry)
        if requested_expiry and retention_expiry
        else requested_expiry or retention_expiry
    )
    if valid_from and expiry and valid_from >= expiry:
        raise ValueError("Memory validity exceeds retention policy")
    return expiry


class MemoryService:
    def __init__(self, db: AsyncSession, config: MemoryConfig | None = None):
        self.db = db
        self.config = config or MemoryConfig.from_settings()
        self.mem0 = (
            NativeMemoryProvider(db, self.config)
            if self.config.provider_kind == "postgres"
            else Mem0Client(self.config)
        )
        self.audit_repo = MemoryAuditRepository(db)
        self.registry_repo = MemoryRegistryRepository(db)
        self.source_repo = MemorySourceRepository(db)
        self.project_access: ProjectAccessPort = SqlAlchemyProjectAccessPort(db)
        self.policy = MemoryPolicyService(self.config.min_confidence)
        self.extractor = MemoryExtractor(config=self.config)
        self.consolidator = MemoryConsolidator(dedup_threshold=self.config.dedup_threshold)
        self.ranker = MemoryRanker()
        self.last_recall_partial = False
        self.last_search_status = MemorySearchStatus.OK
        self.context_builder = MemoryContextBuilder(
            self,
            config=self.config,
        )

    def _enforce_memory_policy(self) -> None:
        config = getattr(self, "config", None)
        if config is None or not config.enabled:
            return
        policy = current_policy()
        provider_kind = getattr(config, "provider_kind", None)
        if provider_kind == "postgres":
            # Native content reads are local. The provider checks policy only
            # before operations that actually call the embedding model.
            return
        if provider_kind == "disabled":
            return
        mem0_mode = getattr(config, "mem0_mode", "hosted")
        if mem0_mode == "oss":
            llm_provider = getattr(config, "mem0_oss_llm_provider", "").strip().lower()
            embedder_provider = getattr(config, "mem0_oss_embedder_provider", "").strip().lower()
            llm_base_url = provider_endpoint(config)
            embedder_base_url = provider_endpoint(config, embedding=True)
            if endpoint := vector_endpoint(config):
                ensure_text_allowed(policy, provider_key="memory_vector_store", base_url=endpoint)
        else:
            llm_provider = embedder_provider = "mem0"
            llm_base_url = embedder_base_url = getattr(config, "mem0_base_url", "") or None
        ensure_text_allowed(policy, provider_key=llm_provider, base_url=llm_base_url)
        ensure_embeddings_allowed(
            policy, provider_key=embedder_provider, base_url=embedder_base_url
        )

    async def remember(  # noqa: PLR0911, PLR0912, PLR0915 - validation, review and atomic native path
        self,
        *,
        user_id: str,
        agent_id: str,
        content: str,
        memory_level: str,
        run_id: str | None = None,
        project_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        memory_type: str | None = None,
        source: str = MemorySource.CHAT.value,
        source_ref: str | None = None,
        confidence: float = 0.8,
        importance: float = 0.5,
        entities: list[str] | None = None,
        privacy: str = MemoryPrivacy.NORMAL.value,
        consent_status: str = "implicit",
        retention_days: int | None = None,
        skip_policy: bool = False,
        status: str = "active",
        deduplicate: bool = True,
        valid_from: datetime | None = None,
        expires_at: datetime | None = None,
        provenance_extra: dict[str, Any] | None = None,
        version: int = 1,
        supersedes_external_id: str | None = None,
        occurred_at: datetime | None = None,
        last_confirmed_at: datetime | None = None,
        commit: bool = True,
    ) -> MemoryWriteResult:
        self._enforce_memory_policy()
        if metadata:
            raise ValueError("Arbitrary memory metadata is unsupported")
        valid_from, expires_at = aware_utc(valid_from), aware_utc(expires_at)
        occurred_at, last_confirmed_at = aware_utc(occurred_at), aware_utc(last_confirmed_at)
        _effective_memory_expiry(valid_from, expires_at, None)
        validate_revision(version, last_confirmed_at, entities)
        provenance_extra = validate_provenance(provenance_extra)
        level = MemoryLevel(memory_level)
        mtype = MemoryType(memory_type or MemoryType.FACT.value)
        rejection = self._write_rejection(level, mtype, consent_status)
        if rejection:
            return rejection

        privacy_level = MemoryPrivacy(privacy)

        await self._authorize_write(
            user_id=user_id,
            memory_level=level,
            run_id=run_id,
            project_id=project_id,
        )

        if not skip_policy:
            decision = self.policy.evaluate(
                content=content,
                memory_level=level,
                memory_type=mtype,
                confidence=confidence,
                privacy=privacy_level,
            )
            if not decision.allowed:
                telemetry.rejected_memory_count.labels(reason=decision.reason or "unknown").inc()
                return MemoryWriteResult(
                    memory_id="",
                    memory_level=level,
                    memory_type=mtype,
                    accepted=False,
                    rejection_reason=decision.reason,
                )
            confidence = (
                decision.adjusted_confidence
                if decision.adjusted_confidence is not None
                else confidence
            )
            privacy_level = decision.privacy

        governance = evaluate_memory_governance(
            content=content,
            level=level,
            confidence=confidence,
            consent_status=consent_status,
            retention_days=min(
                retention_days or self.config.default_retention_days,
                self.config.default_retention_days,
            ),
            sensitive_filter_enabled=self.config.sensitive_filter_enabled,
        )
        if not governance.allowed:
            return MemoryWriteResult(
                memory_id="",
                memory_level=level,
                memory_type=mtype,
                accepted=False,
                rejection_reason=governance.reason,
            )
        content = governance.content

        duplicate = (
            await self._existing_duplicate(
                user_id=user_id,
                agent_id=agent_id,
                level=level,
                project_id=project_id,
                content_hash=governance.content_hash,
                memory_type=mtype,
                valid_from=valid_from,
                expires_at=expires_at,
            )
            if deduplicate and status == "active"
            else None
        )
        if duplicate is not None:
            return duplicate

        now = datetime.now(UTC)
        meta = MemoryMetadata(
            memory_level=level,
            memory_type=mtype,
            user_id=user_id,
            agent_id=agent_id,
            run_id=run_id,
            project_id=project_id,
            source=MemorySource(source),
            source_ref=source_ref,
            confidence=confidence,
            importance=max(0.0, min(1.0, importance)),
            entities=resolve_entities(
                list(entities or []),
                limit=32,
            ),
            created_at=now,
            last_seen_at=now,
            privacy=privacy_level,
            version=version,
            scope=_agent_scope_for_level(level),
            valid_from=valid_from,
            consent_status=consent_status,
            occurred_at=occurred_at,
            last_confirmed_at=last_confirmed_at
            or (now if source == MemorySource.MANUAL and status == "active" else None),
        )
        retention_expiry = (
            session_expires_at(self.config.session_ttl_days)
            if level == MemoryLevel.SESSION
            else governance.expires_at
        )
        meta.expires_at = _effective_memory_expiry(valid_from, expires_at, retention_expiry)

        provenance = provenance_payload(
            source=source,
            source_ref=source_ref,
            run_id=run_id,
            consent_status=consent_status,
            extra={
                **(provenance_extra or {}),
                "verification": "source_verified"
                if provenance_extra.get("evidence")
                else "manual_claim"
                if source == MemorySource.MANUAL
                else "unverified",
                "privacy": privacy_level.value,
                "valid_from": valid_from.isoformat() if valid_from else None,
            },
        )
        meta.provenance = provenance

        merged_meta = {
            **provider_metadata(meta),
            "content_hash": governance.content_hash,
            "consent_status": consent_status,
            "retention_policy": "custom" if retention_days is not None else "default",
        }
        external_id = ""
        proposal_id = None
        registered = None
        native_vector: list[float] | None = None
        native = self.mem0 if isinstance(self.mem0, NativeMemoryProvider) else None
        if status == "pending_confirmation":
            proposal_id = proposal_identity(
                meta, governance.content_hash, provenance_extra.get("source_revision"), expires_at
            )
            external_id = f"proposal:{proposal_id}"
        elif native is not None:
            try:
                await native.ensure_compatible()
                native_vector = await native.prepare_embedding(content)
            except PolicyViolation:
                raise
            except Exception:
                logger.warning("Native memory embedding unavailable")
                return MemoryWriteResult("", level, mtype, False, "embedding_unavailable")
            external_id = f"{NATIVE_PREFIX}{uuid4()}"
        else:
            external_id = await self._write_provider(content, meta, merged_meta)
            if external_id is None:
                return MemoryWriteResult("", level, mtype, False, "mem0_unavailable")

        if external_id:
            registered = await self.registry_repo.register(
                external_memory_id=external_id,
                provider_instance_id=(
                    self.mem0.instance_id
                    if isinstance(self.mem0, Mem0Client) and not proposal_id
                    else None
                ),
                user_id=user_id,
                agent_id=agent_id,
                run_id=run_id,
                project_id=project_id,
                memory_level=level.value,
                memory_type=mtype.value,
                scope=meta.scope.value if meta.scope else None,
                confidence=confidence,
                consent_status=consent_status,
                retention_policy=merged_meta["retention_policy"],
                expires_at=meta.expires_at,
                valid_from=valid_from,
                privacy=privacy_level.value,
                version=version,
                supersedes_external_id=supersedes_external_id,
                content_hash=governance.content_hash,
                provenance=provenance,
                status=status,
                content=content,
                occurred_at=meta.occurred_at,
                last_confirmed_at=meta.last_confirmed_at,
                importance=meta.importance,
                entities=meta.entities,
                proposal_content=content if proposal_id else None,
                registry_id=proposal_id,
                review_expires_at=now + timedelta(days=7) if proposal_id else None,
            )
            if native_vector is not None and native is not None:
                try:
                    await native.persist(
                        registered,
                        content,
                        native_vector,
                        identity=provenance.get("canonical_identity"),
                    )
                except Exception:
                    await self.db.rollback()
                    logger.warning("Native memory persistence failed")
                    return MemoryWriteResult("", level, mtype, False, "native_write_failed")
        if self.config.audit_enabled:
            await self.audit_repo.log_operation(
                user_id=user_id,
                agent_id=agent_id,
                run_id=run_id,
                project_id=project_id,
                operation=MemoryOperation.ADD,
                external_memory_id=external_id or None,
                memory_level=level.value,
                memory_type=mtype.value,
                metadata={"version": version, "status": status},
                source_ref=source_ref,
            )
        # Registry and audit become durable together, including when audit is disabled.
        if commit:
            await self.db.commit()
            if external_id:
                await invalidate_memory_search_cache(user_id=user_id)

        return MemoryWriteResult(
            memory_id=f"registry:{proposal_id}" if proposal_id else external_id or str(uuid4()),
            memory_level=level,
            memory_type=mtype,
            accepted=bool(external_id),
            rejection_reason=None if external_id else "mem0_empty_response",
            status=status,
            registry_id=proposal_id
            or (
                registered.id if registered is not None and isinstance(registered.id, str) else None
            ),
        )

    async def _write_provider(
        self, content: str, meta: MemoryMetadata, metadata: dict
    ) -> str | None:
        if isinstance(self.mem0, NativeMemoryProvider):
            raise RuntimeError("Native memory must use a registry transaction")
        try:
            result = await self.mem0.add(
                content=content,
                memory_level=meta.memory_level,
                user_id=meta.user_id,
                agent_id=meta.agent_id,
                run_id=meta.run_id,
                project_id=meta.project_id,
                metadata=metadata,
            )
            telemetry.memory_add_success.inc()
            return self._extract_memory_id(result)
        except Exception:
            telemetry.memory_add_failure.inc()
            logger.warning("Memory provider write failed")
            return None

    async def _existing_duplicate(
        self,
        *,
        user_id: str,
        agent_id: str,
        level: MemoryLevel,
        project_id: str | None,
        content_hash: str,
        memory_type: MemoryType,
        valid_from: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> MemoryWriteResult | None:
        if level == MemoryLevel.SESSION or memory_type in {MemoryType.EVENT, MemoryType.EPISODIC}:
            return None
        existing = await self.registry_repo.find_active_by_content_hash(
            user_id=user_id,
            content_hash=content_hash,
            project_id=project_id if level == MemoryLevel.PROJECT else None,
            memory_level=level.value,
            memory_type=memory_type.value,
            agent_id=agent_id if level == MemoryLevel.AGENT else None,
        )
        if existing is None:
            return None
        if getattr(existing, "valid_from", None) != valid_from:
            return None
        if expires_at is not None and existing.expires_at != expires_at:
            return None
        telemetry.memory_duplicate_count.inc()
        return MemoryWriteResult(
            memory_id=existing.external_memory_id,
            memory_level=level,
            memory_type=memory_type,
            accepted=True,
            rejection_reason=None,
        )

    def _write_rejection(
        self,
        level: MemoryLevel,
        memory_type: MemoryType,
        consent_status: str,
    ) -> MemoryWriteResult | None:
        reason = None
        if not self.config.enabled or getattr(self.config, "provider_kind", None) == "disabled":
            reason = "memory_disabled"
        elif not self.config.write_enabled:
            reason = "memory_write_disabled"
        elif self.config.consent_required and consent_status != "explicit":
            reason = "consent_required"
        if reason is None:
            return None
        return MemoryWriteResult(
            memory_id="",
            memory_level=level,
            memory_type=memory_type,
            accepted=False,
            rejection_reason=reason,
        )

    async def recall(
        self,
        request: MemorySearchRequest,
    ) -> list[MemoryItem]:
        outcome = await self.search(request)
        if outcome.status == MemorySearchStatus.UNAVAILABLE:
            raise HTTPException(status_code=503, detail="Memory search unavailable")
        return outcome.items

    async def search(self, request: MemorySearchRequest) -> MemorySearchOutcome:
        self.last_recall_partial = False
        self.last_search_status = MemorySearchStatus.OK
        self._enforce_memory_policy()
        if not self.config.enabled or getattr(self.config, "provider_kind", None) == "disabled":
            self.last_search_status = MemorySearchStatus.DISABLED
            return MemorySearchOutcome([], self.last_search_status)
        if not self.mem0.available:
            self.last_search_status = MemorySearchStatus.UNAVAILABLE
            return MemorySearchOutcome([], self.last_search_status)

        user_id = request.user_id
        agent_id = request.agent_id
        query = request.query
        run_id = request.run_id
        project_id = request.project_id
        limit = request.limit
        memory_levels = request.memory_levels
        resolved_limit = limit or self.config.default_limit
        levels = [MemoryLevel(level) for level in memory_levels] if memory_levels else None
        search_levels = levels or list(MemoryLevel)
        if project_id:
            await self._ensure_project_access(user_id, project_id)

        level_values = [level.value for level in search_levels]

        started = perf_counter()
        try:
            channels = await retrieve_channels(
                self.mem0,
                MemoryCandidateIndex(self.db),
                self.config,
                request,
                search_levels,
            )
            collected, partial = channels.items, channels.partial
            self.last_recall_partial = partial
            self.last_search_status = (
                MemorySearchStatus.PARTIAL if partial else MemorySearchStatus.OK
            )
            if partial:
                telemetry.memory_search_partial.inc()
            collected = await self._filter_authorized_read_items(
                user_id,
                collected,
                levels=search_levels,
                agent_id=agent_id,
                run_id=run_id,
                project_id=project_id,
            )
            telemetry.memory_search_success.inc()
        except HTTPException:
            raise
        except Exception:
            telemetry.memory_search_failure.inc()
            logger.warning("Memory search unavailable")
            self.last_search_status = MemorySearchStatus.UNAVAILABLE
            return MemorySearchOutcome([], self.last_search_status)
        finally:
            elapsed_ms = (perf_counter() - started) * 1000
            telemetry.memory_search_latency_ms.observe(elapsed_ms)

        logger.debug(
            "Memory search completed user=%s results=%s duration_ms=%.2f",
            user_id,
            len(collected),
            elapsed_ms,
        )

        if self.config.audit_enabled:
            await self.audit_repo.log_operation(
                user_id=user_id,
                agent_id=agent_id,
                run_id=run_id,
                project_id=project_id,
                operation=MemoryOperation.SEARCH,
                external_memory_id=None,
                memory_level=search_levels[0].value if len(search_levels) == 1 else None,
                memory_type=None,
                metadata={"levels": level_values, "result_count": len(collected)},
                source_ref=None,
            )
            await self.db.commit()

        consolidated = self.consolidator.mark_contradictions(
            self.consolidator.consolidate(collected)
        )
        result = self.ranker.rank(
            consolidated,
            query=query,
            limit=resolved_limit,
            hybrid_enabled=self.config.hybrid_search_enabled,
            project_id=request.project_id,
        )
        return MemorySearchOutcome(result, self.last_search_status)

    async def forget(
        self,
        *,
        user_id: str,
        memory_id: str,
        reason: str,
        is_admin: bool = False,
    ) -> None:
        registry = await self._get_mutable_registry(
            user_id=user_id,
            memory_id=memory_id,
            is_admin=is_admin,
            operation="forget",
        )
        memory_id = registry.external_memory_id
        if memory_id.startswith("proposal:"):
            await MemoryManagement(self).forget_proposal(registry, reason)
            await invalidate_memory_search_cache(user_id=registry.user_id or user_id)
            return

        latest = await self._latest_version(registry)
        versions = [latest, *await self._version_predecessors(latest)]
        native = isinstance(self.mem0, NativeMemoryProvider)
        for version in versions:
            await self.registry_repo.mark_delete_pending(version.external_memory_id)
        if not native:
            await self.db.commit()
            await invalidate_memory_search_cache(user_id=registry.user_id or user_id)
        try:
            for version in versions:
                await self.mem0.delete(version.external_memory_id)
                await self.registry_repo.mark_deleted(version.external_memory_id)
                if not native:
                    await self.db.commit()
        except Exception as exc:
            if native:
                await self.db.rollback()
            logger.warning("Memory provider delete failed")
            raise HTTPException(status_code=503, detail="Memory service unavailable") from exc

        if self.config.audit_enabled:
            await self.audit_repo.log_operation(
                user_id=user_id,
                agent_id=registry.agent_id,
                run_id=registry.run_id,
                project_id=registry.project_id,
                operation=MemoryOperation.FORGET,
                external_memory_id=memory_id,
                memory_level=registry.memory_level,
                memory_type=registry.memory_type,
                metadata={"reason": reason},
                source_ref=None,
            )
        await self.db.commit()
        cache_user_id = registry.user_id or user_id
        await invalidate_memory_search_cache(user_id=cache_user_id)

    async def _version_predecessors(self, latest: MemoryRegistry) -> list[MemoryRegistry]:
        current = latest
        seen = {current.external_memory_id}
        predecessors: list[MemoryRegistry] = []
        for _ in range(100):
            previous_id = current.supersedes_external_id
            if not previous_id:
                return predecessors
            if previous_id in seen:
                raise HTTPException(status_code=409, detail="Memory version cycle")
            seen.add(previous_id)
            previous = await self.registry_repo.get_by_external_id(previous_id)
            if (
                previous is None
                or previous.user_id != latest.user_id
                or previous.agent_id != latest.agent_id
                or previous.project_id != latest.project_id
                or previous.run_id != latest.run_id
                or previous.memory_level != latest.memory_level
                or previous.version >= current.version
            ):
                raise HTTPException(status_code=409, detail="Memory version chain changed")
            predecessors.append(previous)
            current = previous
        raise HTTPException(status_code=409, detail="Memory version chain too long")

    async def _latest_version(self, first: MemoryRegistry) -> MemoryRegistry:
        current = first
        seen = {current.external_memory_id}
        for _ in range(100):
            successor = await self.registry_repo.get_successor(current.external_memory_id)
            if successor is None:
                return current
            if (
                successor.external_memory_id in seen
                or successor.user_id != first.user_id
                or successor.agent_id != first.agent_id
                or successor.project_id != first.project_id
                or successor.run_id != first.run_id
                or successor.memory_level != first.memory_level
                or successor.version != current.version + 1
            ):
                raise HTTPException(status_code=409, detail="Memory version chain changed")
            seen.add(successor.external_memory_id)
            current = successor
        raise HTTPException(status_code=409, detail="Memory version chain too long")

    async def forget_all(
        self,
        *,
        user_id: str,
        agent_id: str = "default",
        reason: str,
    ) -> int:
        """Delete every active memory owned by the authenticated user.

        Provider deletion is attempted per memory. The registry is marked
        deleted even when the provider call fails so the record stops being
        retrievable; the returned count reflects registry deletions.
        """

        rows = await self.registry_repo.list_for_user(user_id)
        native = isinstance(self.mem0, NativeMemoryProvider)
        deleted = 0
        failures = 0
        for row in rows:
            if row.status == "deleted":
                continue
            if row.external_memory_id.startswith("proposal:"):
                try:
                    await MemoryManagement(self).forget_proposal(row, reason)
                except HTTPException:
                    failures += 1
                else:
                    deleted += 1
                continue
            await self.registry_repo.mark_delete_pending(row.external_memory_id)
            if not native:
                await self.db.commit()
            try:
                await self.mem0.delete(row.external_memory_id)
            except Exception:
                if native:
                    await self.db.rollback()
                    raise HTTPException(
                        status_code=503, detail="Memory service unavailable"
                    ) from None
                failures += 1
                logger.warning(
                    "Memory provider delete failed during delete-all",
                    exc_info=True,
                )
                continue
            await self.registry_repo.mark_deleted(row.external_memory_id)
            deleted += 1
        if self.config.audit_enabled:
            await self.audit_repo.log_operation(
                user_id=user_id,
                agent_id=agent_id,
                run_id=None,
                project_id=None,
                operation=MemoryOperation.DELETE,
                external_memory_id=None,
                memory_level=None,
                memory_type=None,
                metadata={"reason": reason, "deleted_count": deleted, "failures": failures},
                source_ref=None,
            )
        await self.db.commit()
        await invalidate_memory_search_cache(user_id=user_id)
        return deleted

    async def get_memory_history(
        self,
        *,
        user_id: str,
        memory_id: str,
        is_admin: bool = False,
        limit: int,
        offset: int,
    ) -> tuple[list[MemoryAuditLog], int]:
        registry = await self.registry_repo.get_by_external_id(memory_id)
        if registry is None:
            raise HTTPException(status_code=404, detail="Memory not found")
        if registry.user_id is None and not is_admin:
            raise HTTPException(status_code=403, detail="Only admins can view global memory")
        if registry.user_id != user_id and not is_admin:
            raise HTTPException(status_code=403, detail="You cannot view another user's memory")
        if registry.project_id:
            await self._ensure_project_access(user_id, registry.project_id)
        return await self.audit_repo.list_for_memory(
            user_id=None if is_admin else user_id,
            external_memory_id=registry.external_memory_id,
            registry_id=getattr(registry, "id", None),
            limit=limit,
            offset=offset,
        )

    async def correct(
        self,
        *,
        user_id: str,
        memory_id: str,
        content: str,
        reason: str,
        is_admin: bool = False,
        expected_version: int | None = None,
    ) -> MemoryWriteResult:
        self._enforce_memory_policy()
        registry = await self._get_mutable_registry(
            user_id=user_id,
            memory_id=memory_id,
            is_admin=is_admin,
            operation="correct",
        )
        memory_id = registry.external_memory_id
        if expected_version is not None and registry.version != expected_version:
            raise HTTPException(status_code=409, detail="Memory changed; refresh before correcting")

        registry = await self.db.scalar(
            select(MemoryRegistry)
            .where(MemoryRegistry.id == registry.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            registry is None
            or registry.status != "active"
            or (expected_version is not None and registry.version != expected_version)
        ):
            raise HTTPException(status_code=409, detail="Memory changed; refresh before correcting")

        result = await self.remember(
            user_id=user_id,
            agent_id=registry.agent_id or "default",
            content=content,
            memory_level=registry.memory_level,
            memory_type=registry.memory_type,
            run_id=registry.run_id,
            project_id=registry.project_id,
            source=MemorySource.MANUAL.value,
            source_ref=memory_id,
            confidence=registry.confidence,
            consent_status=registry.consent_status,
            privacy=getattr(registry, "privacy", MemoryPrivacy.NORMAL.value),
            valid_from=getattr(registry, "valid_from", None),
            expires_at=registry.expires_at,
            version=getattr(registry, "version", 1) + 1,
            supersedes_external_id=memory_id,
            occurred_at=getattr(registry, "occurred_at", None),
            importance=getattr(registry, "importance", 0.5),
            entities=json.loads(getattr(registry, "entities_json", "[]")),
            provenance_extra={
                **{
                    key: value
                    for key, value in self._registry_provenance(registry).items()
                    if key
                    in {
                        "source_message_ids",
                        "evidence",
                        "extraction_provider",
                        "extraction_model",
                        "extraction_prompt_version",
                        "source_revision",
                        "confidence_rationale",
                        "inferred",
                    }
                },
                "origin_kind": self._registry_provenance(registry).get("source"),
                "origin_ref": self._registry_provenance(registry).get("source_ref"),
                "correction_reason": reason,
                "inferred": False,
                "requires_confirmation": False,
                "supersedes_external_id": memory_id,
            },
            deduplicate=False,
            commit=False,
        )
        if not result.accepted:
            await self.db.rollback()
            return result
        await self.registry_repo.mark_corrected(memory_id, result.memory_id)
        if self.config.audit_enabled:
            await self.audit_repo.log_operation(
                user_id=user_id,
                agent_id=registry.agent_id,
                run_id=registry.run_id,
                project_id=registry.project_id,
                operation=MemoryOperation.UPDATE,
                external_memory_id=memory_id,
                memory_level=registry.memory_level,
                memory_type=registry.memory_type,
                metadata={"reason": reason, "replacement_id": result.memory_id},
                source_ref=memory_id,
            )
        await self.db.commit()
        await invalidate_memory_search_cache(user_id=user_id)
        return result

    async def export_user_memories(self, *, user_id: str) -> list[MemoryItem]:
        if not self.config.enabled:
            return []
        return [item async for item in MemoryManagement(self).export_rows(user_id)]

    async def list_user_memories(
        self,
        *,
        user_id: str,
        memory_level: str | None = None,
        project_id: str | None = None,
        agent_id: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        run_id: str | None = None,
        status: str | None = "active",
    ) -> tuple[list[MemoryItem], int]:
        return await MemoryManagement(self).page(
            user_id=user_id,
            memory_level=memory_level,
            project_id=project_id,
            agent_id=agent_id,
            run_id=run_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def get_memory(self, *, user_id: str, memory_id: str) -> MemoryItem:
        management = MemoryManagement(self)
        return await management.record(await management.owned(user_id, memory_id))

    async def get_memory_versions(self, *, user_id: str, memory_id: str) -> list[MemoryItem]:
        management = MemoryManagement(self)
        latest = await self._latest_version(await management.owned(user_id, memory_id))
        rows = [latest, *await self._version_predecessors(latest)]
        return [await management.record(row) for row in rows]

    async def build_prompt_context(self, request: MemorySearchRequest) -> str:
        context, _degraded = await self.build_prompt_context_with_status(request)
        return context

    async def build_prompt_context_with_status(
        self, request: MemorySearchRequest
    ) -> tuple[str, bool]:
        context, _items, degraded = await self.recall_for_prompt(request)
        return context, degraded

    async def recall_for_prompt(
        self, request: MemorySearchRequest
    ) -> tuple[str, list[MemoryItem], bool]:
        if not self.config.enabled or getattr(self.config, "provider_kind", None) == "disabled":
            return "", [], False
        try:
            items = await self.context_builder.recall_ranked(request)
            selection = self.context_builder.select_context_block(items)
            return (
                selection.text,
                included_memory_items(items, selection.included_ids),
                self.last_recall_partial,
            )
        except Exception:
            logger.exception("Memory recall failed for user=%s", request.user_id)
            return "", [], True

    async def process_turn_memories(
        self,
        *,
        user_id: str,
        agent_id: str,
        run_id: str | None,
        project_id: str | None,
        user_message: str,
        assistant_message: str,
        source_message_id: str | None = None,
    ) -> list[MemoryWriteResult]:
        if not self.config.enabled or not self.config.write_enabled:
            return []
        if self.config.consent_required:
            return []
        if contains_secret(user_message) or contains_secret(assistant_message):
            return []
        if project_id:
            await self._ensure_project_access(user_id, project_id)
        self._enforce_memory_policy()

        started = perf_counter()
        evidence = []
        if source_message_id:
            evidence = await self.source_repo.resolve_chat(
                user_id=user_id,
                message_id=source_message_id,
                expected_text=user_message,
                project_id=project_id,
                run_id=run_id,
                agent_id=agent_id,
            )
            if not evidence:
                return []
        outcome = await self.extractor.extract_with_metadata(
            user_message=user_message,
            assistant_message=assistant_message,
            context=ExtractionContext(
                user_id=user_id,
                agent_id=agent_id,
                run_id=run_id,
                project_id=project_id,
                source_message_id=source_message_id,
                source=MemorySource(evidence[0]["kind"]) if evidence else MemorySource.CHAT,
            ),
        )
        if outcome.failure_reason in {"model_unavailable", "invalid_output"}:
            raise RuntimeError(f"Memory extraction failed: {outcome.failure_reason}")
        candidates = outcome.candidates
        telemetry.memory_extraction_latency_ms.observe((perf_counter() - started) * 1000)
        if not candidates:
            return []

        return [
            await self._persist_candidate(
                candidate,
                user_id=user_id,
                agent_id=agent_id,
                run_id=run_id,
                project_id=project_id,
                source_message_id=source_message_id,
                extraction_provider=outcome.provider_key,
                extraction_model=outcome.model,
                evidence=evidence,
            )
            for candidate in candidates
        ]

    async def _persist_candidate(
        self,
        candidate: MemoryCandidate,
        *,
        user_id: str,
        agent_id: str,
        run_id: str | None,
        project_id: str | None,
        source_message_id: str | None,
        extraction_provider: str | None = None,
        extraction_model: str | None = None,
        evidence: list[dict] | None = None,
    ) -> MemoryWriteResult:
        self._enforce_memory_policy()
        level = default_level_for_type(candidate.memory_type)
        rejection = self._write_rejection(level, candidate.memory_type, "implicit")
        if rejection:
            return rejection
        if contains_secret(candidate.content):
            return MemoryWriteResult(
                "", level, candidate.memory_type, False, "sensitive_information"
            )
        if level == MemoryLevel.PROJECT and not project_id:
            return MemoryWriteResult(
                memory_id="",
                memory_level=level,
                memory_type=candidate.memory_type,
                accepted=False,
                rejection_reason="project_scope_required",
            )

        await self._authorize_write(
            user_id=user_id,
            memory_level=level,
            run_id=run_id,
            project_id=project_id,
        )

        decision = ConsolidationDecision(
            ConsolidationOperation.ADD, reason="consolidation_disabled"
        )
        existing: list[MemoryItem] = []
        canonical_identity = None
        if (
            self.config.consolidation_enabled
            and level != MemoryLevel.SESSION
            and not candidate.requires_confirmation
            and not candidate.inferred
        ):
            try:
                gateway = self.extractor._resolve_gateway()
                canonical_identity = await identify_candidate(
                    candidate, gateway=gateway, config=self.config
                )
                existing = await self._consolidation_candidates(
                    candidate,
                    canonical_identity,
                    user_id=user_id,
                    level=level,
                    agent_id=agent_id,
                    run_id=run_id,
                    project_id=project_id,
                )
                existing = await self._filter_authorized_read_items(
                    user_id,
                    existing,
                    levels=[level],
                    agent_id=agent_id,
                    run_id=run_id,
                    project_id=project_id,
                )
                decision = await self.consolidator.decide_semantic(
                    candidate,
                    existing,
                    config=self.config,
                    gateway=gateway,
                )
            except Exception:
                telemetry.memory_consolidation_failure.inc()
                logger.warning("Memory consolidation lookup failed")
                decision = ConsolidationDecision(
                    ConsolidationOperation.ADD, reason="consolidation_unavailable"
                )

        telemetry.memory_consolidation_operations.labels(operation=decision.operation.value).inc()

        if decision.operation == ConsolidationOperation.NONE:
            telemetry.memory_duplicate_count.inc()
            return MemoryWriteResult(
                memory_id=decision.existing_id or "",
                memory_level=level,
                memory_type=candidate.memory_type,
                accepted=True,
                rejection_reason=None,
            )
        if decision.operation == ConsolidationOperation.DELETE:
            # Consolidation may propose deletion, but it is never executed here.
            return MemoryWriteResult(
                memory_id=decision.existing_id or "",
                memory_level=level,
                memory_type=candidate.memory_type,
                accepted=False,
                rejection_reason="consolidation_delete_requires_confirmation",
            )

        content = decision.merged_content or candidate.content
        write_status = (
            "pending_confirmation"
            if candidate.requires_confirmation or candidate.inferred
            else "active"
        )
        result = await self.remember(
            user_id=user_id,
            agent_id=agent_id,
            content=content,
            memory_level=level.value,
            memory_type=candidate.memory_type.value,
            run_id=run_id if level == MemoryLevel.SESSION else None,
            project_id=project_id if level == MemoryLevel.PROJECT else None,
            confidence=candidate.confidence,
            importance=candidate.importance,
            entities=candidate.entities,
            source=evidence[0]["kind"] if evidence else MemorySource.CHAT.value,
            source_ref=source_message_id if evidence else None,
            status=write_status,
            valid_from=candidate.valid_from,
            expires_at=candidate.expires_at,
            occurred_at=candidate.occurred_at,
            provenance_extra={
                "source_message_ids": [entry["source_message_id"] for entry in evidence or []],
                "evidence": evidence or [],
                "source_revision": evidence[0]["revision"] if evidence else None,
                "confidence_rationale": candidate.confidence_rationale,
                "inferred": candidate.inferred,
                "requires_confirmation": candidate.requires_confirmation,
                "extraction_provider": extraction_provider,
                "extraction_model": extraction_model,
                "extraction_prompt_version": MEMORY_PROMPT_VERSION,
                "consolidation": list(decision.relations),
                "canonical_identity": canonical_identity,
            },
        )
        if (
            result.accepted
            and result.memory_id
            and write_status == "active"
            and decision.existing_id != result.memory_id
            and decision.operation
            in {
                ConsolidationOperation.SUPERSEDE,
                ConsolidationOperation.MERGE,
                ConsolidationOperation.UPDATE,
            }
            and decision.existing_id
        ):
            await self.registry_repo.mark_superseded(decision.existing_id, result.memory_id)
            await self.db.commit()
            await invalidate_memory_search_cache(user_id=user_id)
        return result

    async def _consolidation_candidates(
        self,
        candidate: MemoryCandidate,
        identity: dict | None,
        *,
        user_id: str,
        level: MemoryLevel,
        agent_id: str,
        run_id: str | None,
        project_id: str | None,
    ) -> list[MemoryItem]:
        limit = min(MAX_RELATIONS, self.config.consolidation_candidate_limit)
        scoped_project = project_id if level == MemoryLevel.PROJECT else None
        indexed_ids = await MemoryCandidateIndex(self.db).find(
            user_id=user_id,
            level=level.value,
            memory_type=candidate.memory_type.value,
            agent_id=agent_id,
            run_id=run_id,
            project_id=scoped_project,
            content=candidate.content,
            identity=identity,
            limit=limit,
        )
        indexed = []
        async with asyncio.timeout(self.config.extraction_timeout_seconds):
            vector = await self.mem0.search(
                query=candidate.content,
                memory_level=level,
                user_id=user_id,
                agent_id=agent_id,
                run_id=run_id if level == MemoryLevel.SESSION else None,
                project_id=scoped_project,
                top_k=limit,
            )
            for memory_id in indexed_ids:
                record = await self.mem0.get(memory_id)
                if record is not None:
                    indexed.append(record)
        # Alternate channels so lexical hits cannot starve semantic candidates.
        combined = [item for pair in zip_longest(indexed, vector) for item in pair if item]
        return list({item.id: item for item in combined}.values())

    async def _authorize_write(
        self,
        *,
        user_id: str,
        memory_level: MemoryLevel,
        run_id: str | None,
        project_id: str | None,
    ) -> None:
        if memory_level == MemoryLevel.SESSION and not run_id:
            raise HTTPException(status_code=422, detail="run_id is required for session memory")
        if memory_level == MemoryLevel.PROJECT:
            if not project_id:
                raise HTTPException(
                    status_code=422,
                    detail="project_id is required for project memory",
                )
            await self._ensure_project_access(user_id, project_id)

    async def _get_mutable_registry(
        self,
        *,
        user_id: str,
        memory_id: str,
        is_admin: bool,
        operation: Literal["forget", "correct"],
    ) -> MemoryRegistry:
        registry = await self.registry_repo.get_by_external_id(memory_id)
        if (
            registry is None
            or (operation == "correct" and registry.status != "active")
            or (operation == "forget" and registry.status == "deleted")
        ):
            raise HTTPException(status_code=404, detail="Memory not found")
        if registry.user_id is None and not is_admin:
            raise HTTPException(status_code=403, detail="Only admins can modify global memory")
        if registry.user_id != user_id and not is_admin:
            raise HTTPException(
                status_code=403,
                detail=f"You cannot {operation} another user's memory",
            )
        if operation == "correct" and registry.user_id != user_id:
            raise HTTPException(status_code=403, detail="Cross-owner correction is unavailable")
        if registry.project_id and operation != "forget":
            await self._ensure_project_access(user_id, registry.project_id)
        return registry

    async def _filter_authorized_read_items(
        self,
        user_id: str,
        items: list[MemoryItem],
        *,
        levels: list[MemoryLevel] | None = None,
        agent_id: str | None = None,
        run_id: str | None = None,
        project_id: str | None = None,
    ) -> list[MemoryItem]:
        if not items:
            return []

        registry_rows = await self.registry_repo.get_active_by_external_ids(
            [item.id for item in items]
        )
        registry_by_id = {row.external_memory_id: row for row in registry_rows}
        project_ids = {
            row.project_id for row in registry_rows if row.user_id == user_id and row.project_id
        }
        accessible_project_ids = await self.project_access.filter_accessible_project_ids(
            user_id,
            project_ids,
        )
        now = datetime.now(UTC)
        authorized: list[MemoryItem] = []
        for item in items:
            registry = registry_by_id.get(item.id)
            if not registry or registry.user_id != user_id:
                continue
            if self.config.consent_required and registry.consent_status != "explicit":
                continue
            valid_from = getattr(registry, "valid_from", None)
            if valid_from is not None and valid_from > now:
                continue
            if registry.expires_at and registry.expires_at <= now:
                continue
            if registry.project_id and registry.project_id not in accessible_project_ids:
                continue
            content_hash = getattr(registry, "content_hash", None)
            if content_hash and content_hash != memory_content_hash(item.content):
                logger.warning("Memory provider content differs from registry id=%s", item.id)
                await self.registry_repo.quarantine(item.id)
                await invalidate_memory_search_cache(user_id=user_id)
                continue
            try:
                level = MemoryLevel(registry.memory_level)
            except ValueError:
                continue
            if not self._matches_requested_scope(
                registry,
                level,
                levels=levels,
                agent_id=agent_id,
                run_id=run_id,
                project_id=project_id,
            ):
                continue
            try:
                hydrate_record(registry, item)
            except (ValueError, TypeError):
                continue
            authorized.append(item)
        return authorized

    @staticmethod
    def _registry_provenance(registry: MemoryRegistry) -> dict[str, Any]:
        try:
            value = json.loads(getattr(registry, "provenance_json", None) or "{}")
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _matches_requested_scope(
        registry: MemoryRegistry,
        level: MemoryLevel,
        *,
        levels: list[MemoryLevel] | None,
        agent_id: str | None,
        run_id: str | None,
        project_id: str | None,
    ) -> bool:
        if levels is not None and level not in levels:
            return False
        if levels is not None and registry.project_id and registry.project_id != project_id:
            return False
        if level == MemoryLevel.AGENT and agent_id is not None and registry.agent_id != agent_id:
            return False
        if levels is not None and level == MemoryLevel.SESSION:
            return bool(run_id and registry.run_id == run_id)
        if levels is not None and level == MemoryLevel.PROJECT:
            return bool(project_id and registry.project_id == project_id)
        return level != MemoryLevel.USER or registry.project_id is None

    async def _ensure_project_access(self, user_id: str, project_id: str) -> None:
        project = await self.project_access.get_project_for_user(project_id, user_id)
        if not project:
            raise HTTPException(status_code=403, detail="Project access denied")

    @staticmethod
    def _extract_memory_id(result: dict[str, Any]) -> str:
        if not result:
            return ""
        if result.get("id"):
            return str(result["id"])
        results = result.get("results")
        if isinstance(results, list) and results:
            first = results[0]
            if isinstance(first, dict) and first.get("id"):
                return str(first["id"])
            if isinstance(first, dict) and first.get("memory_id"):
                return str(first["memory_id"])
        return str(result.get("memory_id", ""))
