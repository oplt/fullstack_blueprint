from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from functools import cached_property
from itertools import zip_longest
from time import perf_counter
from typing import Any, Literal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.processing_policy import (
    PolicyViolation,
    ProcessingPolicy,
    current_policy,
    ensure_embeddings_allowed,
    ensure_text_allowed,
    parse_policy,
    strictest,
    use_policy,
)
from backend.modules.ai.errors import AiProviderError
from backend.modules.memory import telemetry
from backend.modules.memory.cache import (
    invalidate_memory_search_cache,
)
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.consolidation import (
    ConsolidationDecision,
    MemoryConsolidator,
    requested_expiry_value,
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
    PermanentExtractionError,
    default_level_for_type,
    type_allows_level,
)
from backend.modules.memory.entities import extract_entities, resolve_entities
from backend.modules.memory.entity_index import MemoryEntityIndex
from backend.modules.memory.extraction import ExtractionContext, MemoryExtractor
from backend.modules.memory.governance import (
    canonical_memory_content,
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
from backend.modules.memory.models import MemoryAuditLog, MemoryRegistry, NativeMemoryImport
from backend.modules.memory.policies import MemoryPolicyService, contains_secret
from backend.modules.memory.prompts import MEMORY_PROMPT_VERSION
from backend.modules.memory.provider import Mem0Client
from backend.modules.memory.provider_config import provider_endpoint, vector_endpoint
from backend.modules.memory.provider_contract import (
    MemoryProviderUnavailableError,
    classify_error,
)
from backend.modules.memory.ranking import MemoryRanker
from backend.modules.memory.relations import MAX_RELATIONS, identify_candidate
from backend.modules.memory.repository import (
    MemoryAuditRepository,
    MemoryRegistryRepository,
    independent_session_factory,
)
from backend.modules.memory.retrieval import MemoryContextBuilder, included_memory_items
from backend.modules.memory.search import provider_read, retrieve_channels
from backend.modules.memory.sources import MemorySourceRepository
from backend.modules.memory.vector_store import (
    NATIVE_PREFIX,
    NativeMemoryProvider,
    delete_native_registry_rows,
)
from backend.modules.projects.permissions import ProjectAccessPort, SqlAlchemyProjectAccessPort

logger = logging.getLogger(__name__)

_MAX_EVIDENCE_QUOTE_CHARS = 1000
_MAX_VERSION_CHAIN_LENGTH = 100
_PROPOSAL_TOMBSTONE_STATUSES = frozenset(
    {"rejected", "deleted", "delete_pending", "quarantined", "withdrawn", "expired"}
)


def _row_operation_id(row: MemoryRegistry) -> str | None:
    external_id = row.external_memory_id or ""
    if external_id.startswith("operation:"):
        return external_id.removeprefix("operation:")
    try:
        provenance = json.loads(row.provenance_json or "{}")
    except (ValueError, TypeError):
        return None
    operation_id = provenance.get("operation_id") if isinstance(provenance, dict) else None
    return str(operation_id) if operation_id else None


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

    @cached_property
    def mem0(self) -> NativeMemoryProvider | Mem0Client:
        if self.config.provider_kind == "postgres":
            return NativeMemoryProvider(self.db, self.config)
        return Mem0Client(self.config)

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
        correction_root: str | None = None,
        prepared_vector: list[float] | None = None,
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
        if not type_allows_level(mtype, level):
            raise HTTPException(status_code=422, detail="Memory type is invalid for this scope")
        rejection = self._write_rejection(level, mtype, consent_status)
        if rejection:
            return rejection

        privacy_level = MemoryPrivacy(privacy)

        await self._authorize_write(
            user_id=user_id,
            agent_id=agent_id,
            memory_level=level,
            run_id=run_id,
            project_id=project_id,
        )
        if level in {MemoryLevel.USER, MemoryLevel.AGENT, MemoryLevel.PROJECT}:
            # Unused run identifiers are canonicalized out, never trusted as scope.
            run_id = None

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

        retention_limit = self.config.default_retention_days
        if level == MemoryLevel.SESSION:
            retention_limit = min(retention_limit, self.config.session_ttl_days)
        governance = evaluate_memory_governance(
            content=content,
            level=level,
            confidence=confidence,
            consent_status=consent_status,
            retention_days=min(retention_days or retention_limit, retention_limit),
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

        effective_expiry = _effective_memory_expiry(valid_from, expires_at, governance.expires_at)
        duplicate = None
        if (
            deduplicate
            and status == "active"
            and level != MemoryLevel.SESSION
            and mtype not in {MemoryType.EVENT, MemoryType.EPISODIC}
        ):
            # Redis leases are coordination only; this transaction-scoped lock
            # makes the exact-dedup check and insert durably atomic.
            await self.registry_repo.lock_exact_duplicate_scope(
                user_id=user_id,
                content_hash=governance.content_hash,
                memory_level=level.value,
                memory_type=mtype.value,
                project_id=project_id if level == MemoryLevel.PROJECT else None,
                agent_id=agent_id if level == MemoryLevel.AGENT else None,
                scope=AgentScope.USER_AGENT.value if level == MemoryLevel.AGENT else None,
            )
            duplicate = await self._existing_duplicate(
                user_id=user_id,
                agent_id=agent_id,
                level=level,
                project_id=project_id,
                scope=AgentScope.USER_AGENT.value if level == MemoryLevel.AGENT else None,
                content=content,
                content_hash=governance.content_hash,
                memory_type=mtype,
                consent_status=consent_status,
                valid_from=valid_from,
                expires_at=expires_at,
                retention_deadline=effective_expiry if retention_days is not None else None,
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
        meta.expires_at = effective_expiry

        provenance = provenance_payload(
            source=source,
            source_ref=source_ref,
            run_id=run_id,
            consent_status=consent_status,
            extra={
                **(provenance_extra or {}),
                "verification": "source_verified"
                if provenance_extra.get("evidence_verified")
                else "manual_claim"
                if source == MemorySource.MANUAL
                else "unverified",
                "privacy": privacy_level.value,
                "valid_from": valid_from.isoformat() if valid_from else None,
                "requested_expires_at": expires_at.isoformat() if expires_at else None,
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
        if (
            native is None
            and status == "active"
            and independent_session_factory(self.db) is not None
        ):
            return await self._remember_remote_with_staging(
                user_id=user_id,
                agent_id=agent_id,
                run_id=run_id,
                project_id=project_id,
                content=content,
                level=level,
                mtype=mtype,
                meta=meta,
                merged_meta=merged_meta,
                provenance=provenance,
                content_hash=governance.content_hash,
                privacy=privacy_level.value,
                version=version,
                supersedes_external_id=supersedes_external_id,
                source_ref=source_ref,
                commit=commit,
                correction_root=correction_root,
                deduplicate=deduplicate,
            )
        if status == "pending_confirmation":
            proposal_id = proposal_identity(
                meta, governance.content_hash, provenance_extra.get("source_revision"), expires_at
            )
            external_id = f"proposal:{proposal_id}"
        elif native is not None:
            if prepared_vector is not None:
                native_vector = prepared_vector
            else:
                try:
                    await native.ensure_compatible()
                    native_vector = await native.prepare_embedding(content)
                except PolicyViolation:
                    raise
                except (AiProviderError, MemoryProviderUnavailableError) as exc:
                    reason = "embedding_unavailable" if exc.retryable else "embedding_rejected"
                    return MemoryWriteResult("", level, mtype, False, reason)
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
            if proposal_id and registered is not None:
                replay_memory_id = (
                    f"registry:{registered.id}"
                    if registered.external_memory_id.startswith("proposal:")
                    else registered.external_memory_id
                )
                if registered.status in _PROPOSAL_TOMBSTONE_STATUSES:
                    # A rejected/deleted proposal must never be recreated by a
                    # replay. Report a terminal outcome so the job completes.
                    return MemoryWriteResult(
                        memory_id=replay_memory_id,
                        memory_level=level,
                        memory_type=mtype,
                        accepted=False,
                        rejection_reason=f"proposal_{registered.status}",
                        status=registered.status,
                        registry_id=registered.id,
                    )
                if registered.status != "pending_confirmation":
                    # The proposal advanced through review (or approval is in
                    # flight); do not create a second proposal for the same turn.
                    return MemoryWriteResult(
                        memory_id=replay_memory_id,
                        memory_level=level,
                        memory_type=mtype,
                        accepted=True,
                        rejection_reason=None,
                        status=registered.status,
                        registry_id=registered.id,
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

    async def _remember_remote_with_staging(
        self,
        *,
        user_id: str,
        agent_id: str,
        run_id: str | None,
        project_id: str | None,
        content: str,
        level: MemoryLevel,
        mtype: MemoryType,
        meta: MemoryMetadata,
        merged_meta: dict[str, Any],
        provenance: dict[str, Any],
        content_hash: str,
        privacy: str,
        version: int,
        supersedes_external_id: str | None,
        source_ref: str | None,
        commit: bool,
        correction_root: str | None,
        deduplicate: bool,
    ) -> MemoryWriteResult:
        """Stage a remote operation durably before mutating the provider.

        Known successes whose local finalization fails are converted into detached
        purge work. Ambiguous outcomes keep an operation row for reconciliation
        instead of blindly retrying the provider write.
        """
        if not getattr(self.mem0, "available", True):
            return MemoryWriteResult("", level, mtype, False, "mem0_unavailable")
        sessions = independent_session_factory(self.db)
        if sessions is None:  # pragma: no cover - guarded by the caller
            raise RuntimeError("Remote memory staging requires a bound session")

        operation_id = f"write:{uuid4()}"
        instance_id = self.mem0.instance_id
        staging_provenance = {
            **provenance,
            "operation_id": operation_id,
            "provider_instance_id": instance_id,
        }
        async with sessions() as db, db.begin():
            repo = MemoryRegistryRepository(db)
            await repo.lock_chain(user_id=user_id, root_registry_id=f"remote-intent:{content_hash}")
            existing = await self._existing_remote_write(
                db,
                meta,
                content,
                content_hash,
                supersedes_external_id,
                provenance,
                deduplicate,
                retention_deadline=meta.expires_at
                if merged_meta["retention_policy"] == "custom"
                else None,
            )
            if existing is not None:
                return existing
            staged = await repo.register(
                external_memory_id=f"operation:{operation_id}",
                provider_instance_id=instance_id,
                user_id=user_id,
                agent_id=agent_id,
                run_id=run_id,
                project_id=project_id,
                memory_level=level.value,
                memory_type=mtype.value,
                scope=meta.scope.value if meta.scope else None,
                confidence=meta.confidence,
                consent_status=meta.consent_status or "implicit",
                retention_policy=merged_meta["retention_policy"],
                expires_at=meta.expires_at,
                valid_from=meta.valid_from,
                privacy=privacy,
                version=version,
                supersedes_external_id=supersedes_external_id,
                content_hash=content_hash,
                provenance=staging_provenance,
                status="confirming",
                occurred_at=meta.occurred_at,
                last_confirmed_at=meta.last_confirmed_at,
                importance=meta.importance,
                entities=meta.entities,
            )

        # The committed intent reserves the operation (and the unique successor
        # for corrections). Release preflight locks during provider I/O.
        if commit or correction_root is not None:
            await self._finish_remote_preflight(staged.id, sessions)
        try:
            external_id = await self._add_remote(
                content,
                meta,
                {**merged_meta, "operation_id": operation_id},
            )
        except Exception as exc:
            telemetry.memory_add_failure.inc()
            kind = classify_error(exc, mutation=True)
            if kind.kind in {"invalid_request", "authentication", "configuration"}:
                await self._discard_staged_operation(staged.id, sessions)
                return MemoryWriteResult("", level, mtype, False, "mem0_unavailable")
            await self._mark_staged_uncertain(staged.id, sessions)
            return MemoryWriteResult(
                "", level, mtype, False, "remote_write_uncertain", registry_id=staged.id
            )

        try:
            if correction_root is not None:
                await self.registry_repo.lock_chain(
                    user_id=user_id, root_registry_id=correction_root
                )
            registered = await self.registry_repo.finalize_staged_registry(
                staged.id,
                operation_id=operation_id,
                user_id=user_id,
                version=version,
                external_memory_id=external_id,
                provider_instance_id=instance_id,
                content=content,
                provenance=staging_provenance,
                entities=meta.entities,
            )
            if self.config.audit_enabled:
                await self.audit_repo.log_operation(
                    user_id=user_id,
                    agent_id=agent_id,
                    run_id=run_id,
                    project_id=project_id,
                    operation=MemoryOperation.ADD,
                    external_memory_id=external_id,
                    memory_level=level.value,
                    memory_type=mtype.value,
                    metadata={"version": version, "status": "active"},
                    source_ref=source_ref,
                )
            if commit:
                await self.db.commit()
        except Exception:
            await self.db.rollback()
            try:
                await self._recover_lost_staged_write(staged.id, external_id, instance_id, sessions)
            except Exception:
                logger.exception("Memory remote-write recovery could not be persisted")
            logger.warning("Memory remote write requires purge after local finalize failure")
            return MemoryWriteResult("", level, mtype, False, "remote_write_uncertain")

        if commit:
            await invalidate_memory_search_cache(user_id=user_id)
        return MemoryWriteResult(
            memory_id=external_id,
            memory_level=level,
            memory_type=mtype,
            accepted=True,
            status="active",
            registry_id=registered.id,
        )

    async def _finish_remote_preflight(self, registry_id: str, sessions) -> None:
        try:
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            await self._discard_staged_operation(registry_id, sessions)
            raise

    async def _existing_remote_write(  # noqa: PLR0917 - staged-write parameters remain explicit
        self,
        db: AsyncSession,
        meta: MemoryMetadata,
        content: str,
        content_hash: str,
        supersedes_external_id: str | None,
        provenance: dict,
        deduplicate: bool,
        *,
        retention_deadline: datetime | None,
    ) -> MemoryWriteResult | None:
        if supersedes_external_id is not None:
            predecessor = await db.scalar(
                select(MemoryRegistry)
                .where(MemoryRegistry.external_memory_id == supersedes_external_id)
                # PostgreSQL NO KEY UPDATE permits the correction caller
                # to retain KEY SHARE while this transaction reserves its successor.
                .with_for_update(key_share=True)
            )
            if (
                predecessor is None
                or predecessor.status != "active"
                or getattr(predecessor, "consent_status", None) == "withdrawn"
                or (
                    predecessor.expires_at is not None
                    and predecessor.expires_at <= datetime.now(UTC)
                )
            ):
                raise HTTPException(
                    status_code=409, detail="Memory changed; refresh before correcting"
                )
            existing_successor = await db.scalar(
                select(MemoryRegistry.id)
                .where(MemoryRegistry.supersedes_external_id == supersedes_external_id)
                .limit(1)
            )
            if existing_successor is not None:
                raise HTTPException(status_code=409, detail="Memory already has a successor")
        unresolved = await db.scalar(
            select(MemoryRegistry.id)
            .where(
                MemoryRegistry.user_id == meta.user_id,
                MemoryRegistry.project_id == meta.project_id,
                MemoryRegistry.agent_id == meta.agent_id,
                MemoryRegistry.run_id == meta.run_id,
                MemoryRegistry.provider_instance_id == self.mem0.instance_id,
                MemoryRegistry.content_hash == content_hash,
                MemoryRegistry.memory_level == meta.memory_level.value,
                MemoryRegistry.memory_type == meta.memory_type.value,
                MemoryRegistry.supersedes_external_id == supersedes_external_id,
                MemoryRegistry.valid_from == meta.valid_from,
                MemoryRegistry.occurred_at == meta.occurred_at,
                MemoryRegistry.status.in_(("confirming", "approval_uncertain")),
            )
            .limit(1)
        )
        if unresolved:
            return MemoryWriteResult(
                "",
                meta.memory_level,
                meta.memory_type,
                False,
                "remote_write_uncertain",
                registry_id=unresolved,
            )
        # A previous publisher may have adopted its intent between the
        # initial exact-match lookup and acquisition of this intent lock.
        if deduplicate:
            return await self._existing_duplicate(
                user_id=meta.user_id,
                agent_id=meta.agent_id,
                level=meta.memory_level,
                project_id=meta.project_id,
                scope=meta.scope.value if meta.scope else None,
                content=content,
                content_hash=content_hash,
                memory_type=meta.memory_type,
                consent_status=meta.consent_status or "implicit",
                valid_from=meta.valid_from,
                expires_at=requested_expiry_value(provenance, None),
                retention_deadline=retention_deadline,
            )
        return None

    async def _add_remote(self, content: str, meta: MemoryMetadata, metadata: dict) -> str:
        provider = self.mem0
        if not isinstance(provider, Mem0Client):
            raise RuntimeError("Remote write requires a remote memory provider")
        result = await provider.add(
            content=content,
            memory_level=meta.memory_level,
            user_id=meta.user_id,
            agent_id=meta.agent_id,
            run_id=meta.run_id,
            project_id=meta.project_id,
            metadata=metadata,
        )
        telemetry.memory_add_success.inc()
        external_id = self._extract_memory_id(result)
        if not external_id or external_id.startswith(
            ("proposal:", "native:", "operation:", "registry:")
        ):
            raise MemoryProviderUnavailableError("outcome_unknown")
        return external_id

    @staticmethod
    async def _discard_staged_operation(registry_id: str, sessions) -> None:
        async with sessions() as db, db.begin():
            row = await db.get(MemoryRegistry, registry_id, with_for_update=True)
            if row is not None and row.status in {"confirming", "approval_uncertain"}:
                row.status = "deleted"
                row.supersedes_external_id = None
                row.redact_content_metadata()
                row.deleted_at = datetime.now(UTC)

    @staticmethod
    async def _mark_staged_uncertain(registry_id: str, sessions) -> None:
        async with sessions() as db, db.begin():
            row = await db.get(MemoryRegistry, registry_id, with_for_update=True)
            if row is not None and row.status == "confirming":
                row.status = "approval_uncertain"

    @staticmethod
    async def _recover_lost_staged_write(
        registry_id: str,
        external_id: str,
        provider_instance_id: str | None,
        sessions,
    ) -> None:
        async with sessions() as db, db.begin():
            repo = MemoryRegistryRepository(db)
            row = await db.get(MemoryRegistry, registry_id, with_for_update=True)
            # A commit can succeed even when its acknowledgement is lost. A
            # provider ID already mapped locally must never become orphan cleanup.
            mapped = await repo.get_by_external_id(external_id)
            if mapped is not None:
                if row is not None and row.status == "confirming":
                    row.status = "approval_uncertain"
                return
            await repo.enqueue_purge_target(
                external_memory_id=external_id,
                provider_instance_id=provider_instance_id,
            )
            if row is not None and row.status in {"confirming", "approval_uncertain"}:
                row.status = "deleted"
                row.supersedes_external_id = None
                row.redact_content_metadata()
                row.deleted_at = datetime.now(UTC)

    async def _write_provider(
        self, content: str, meta: MemoryMetadata, metadata: dict
    ) -> str | None:
        add: Callable[..., Awaitable[dict]] | None = getattr(self.mem0, "add", None)
        if isinstance(self.mem0, (NativeMemoryProvider, Mem0Client)) or add is None:
            raise RuntimeError("Configured memory provider requires a registry transaction")
        try:
            result = await add(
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

    async def _existing_duplicate(  # noqa: PLR0912 - explicit provider, consent and scope guards
        self,
        *,
        user_id: str,
        agent_id: str,
        level: MemoryLevel,
        project_id: str | None,
        content_hash: str,
        memory_type: MemoryType,
        consent_status: str = "implicit",
        valid_from: datetime | None = None,
        expires_at: datetime | None = None,
        retention_deadline: datetime | None = None,
        scope: str | None = None,
        content: str | None = None,
    ) -> MemoryWriteResult | None:
        if level == MemoryLevel.SESSION or memory_type in {MemoryType.EVENT, MemoryType.EPISODIC}:
            return None
        native = isinstance(self.mem0, NativeMemoryProvider)
        provider_instance_id = None if native else getattr(self.mem0, "instance_id", None)
        if not native and provider_instance_id is None:
            return None
        candidates = await self.registry_repo.find_active_duplicates(
            user_id=user_id,
            content_hash=content_hash,
            project_id=project_id if level == MemoryLevel.PROJECT else None,
            memory_level=level.value,
            memory_type=memory_type.value,
            agent_id=agent_id if level == MemoryLevel.AGENT else None,
            scope=scope,
            consent_status=consent_status,
            provider_is_native=native,
            provider_instance_id=provider_instance_id,
            valid_from=valid_from,
            limit=50,
        )
        now = datetime.now(UTC)
        for existing in candidates:
            if retention_deadline and (
                not existing.expires_at or existing.expires_at > retention_deadline
            ):
                continue
            if existing.consent_status == "withdrawn":
                continue
            if consent_status == "explicit" and existing.consent_status != "explicit":
                continue
            if native:
                if existing.provider_instance_id is not None:
                    continue
            elif existing.provider_instance_id != provider_instance_id:
                continue
            if content is not None:
                existing_content = getattr(existing, "proposal_content", None)
                if existing_content is None:
                    try:
                        item = await provider_read(
                            lambda external_id=existing.external_memory_id: self.mem0.get(
                                external_id
                            ),
                            self.config,
                        )
                        existing_content = item.content if item else None
                    except Exception:
                        existing_content = None
                if existing_content is None or canonical_memory_content(
                    existing_content
                ) != canonical_memory_content(content):
                    continue
            if existing.expires_at is not None and existing.expires_at <= now:
                continue
            try:
                existing_provenance = json.loads(existing.provenance_json or "{}")
            except (TypeError, ValueError):
                existing_provenance = {}
            existing_requested_expiry = requested_expiry_value(
                existing_provenance if isinstance(existing_provenance, dict) else {},
                existing.expires_at,
            )
            if existing_requested_expiry != expires_at:
                continue
            telemetry.memory_duplicate_count.inc()
            return MemoryWriteResult(
                memory_id=existing.external_memory_id,
                memory_level=level,
                memory_type=memory_type,
                accepted=True,
                rejection_reason=None,
                status=existing.status,
                registry_id=existing.id,
            )
        return None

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
        elif consent_status == "withdrawn":
            reason = "consent_withdrawn"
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
        *,
        audit_commit: bool = True,
    ) -> list[MemoryItem]:
        outcome = await self.search(request, audit_commit=audit_commit)
        if outcome.status == MemorySearchStatus.UNAVAILABLE:
            raise HTTPException(status_code=503, detail="Memory search unavailable")
        return outcome.items

    async def search(  # noqa: PLR0915 - authorization and channel status handling
        self,
        request: MemorySearchRequest,
        *,
        audit_commit: bool = True,
    ) -> MemorySearchOutcome:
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
        if levels and MemoryLevel.SESSION in levels and not run_id:
            raise HTTPException(status_code=422, detail="run_id is required for session search")
        if levels and MemoryLevel.PROJECT in levels and not project_id:
            raise HTTPException(status_code=422, detail="project_id is required for project search")
        if run_id and not await self.source_repo.owned_run(
            user_id=user_id,
            run_id=run_id,
            agent_id=agent_id,
            project_id=project_id,
        ):
            raise HTTPException(status_code=403, detail="Run is not owned by this user or agent")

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
        except Exception as error:
            telemetry.memory_search_failure.inc()
            logger.warning("Memory search unavailable kind=%s", getattr(error, "kind", "unknown"))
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
            if audit_commit:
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
        if memory_id.startswith(("proposal:", "operation:")):
            await MemoryManagement(self).forget_proposal(registry, reason)
            await invalidate_memory_search_cache(user_id=registry.user_id or user_id)
            return

        root_id = await self._chain_root_id(registry)
        await self.registry_repo.lock_chain(
            user_id=registry.user_id or user_id, root_registry_id=root_id
        )
        latest = await self._latest_version(registry)
        versions = [latest, *await self._version_predecessors(latest)]
        tombstones = await self._tombstone_rows(
            versions,
            reason=reason,
            audit_operation=MemoryOperation.FORGET,
            audit_external_id=memory_id,
            audit_agent_id=registry.agent_id,
            audit_run_id=registry.run_id,
            audit_project_id=registry.project_id,
            audit_memory_level=registry.memory_level,
            audit_memory_type=registry.memory_type,
        )
        cache_user_id = registry.user_id or user_id
        await self.db.commit()
        await invalidate_memory_search_cache(user_id=cache_user_id)
        await self._purge_native_tombstones(tombstones)

    async def _tombstone_rows(
        self,
        rows: list[MemoryRegistry],
        *,
        reason: str,
        audit_operation: MemoryOperation | None = None,
        audit_external_id: str | None = None,
        audit_agent_id: str | None = None,
        audit_run_id: str | None = None,
        audit_project_id: str | None = None,
        audit_memory_level: str | None = None,
        audit_memory_type: str | None = None,
    ) -> list[tuple[str, str, str | None]]:
        """Hide a chain/batch first; physical provider deletion is separate."""
        ids = sorted({row.id for row in rows})
        if not ids:
            return []
        now = datetime.now(UTC)
        locked = list(
            (
                await self.db.scalars(
                    select(MemoryRegistry)
                    .where(MemoryRegistry.id.in_(ids))
                    .order_by(MemoryRegistry.id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).all()
        )
        if len(locked) != len(ids):
            raise HTTPException(status_code=409, detail="Memory changed; refresh before deletion")
        owner = locked[0].user_id
        if any(row.user_id != owner for row in locked):
            raise HTTPException(status_code=409, detail="Memory version chain changed")
        index, entities = MemoryCandidateIndex(self.db), MemoryEntityIndex(self.db)
        tombstones: list[tuple[str, str, str | None]] = []
        for row in locked:
            if row.status in {"deleted", "delete_pending"}:
                continue
            operation_id = (
                _row_operation_id(row)
                if row.external_memory_id.startswith(("proposal:", "operation:"))
                else None
            )
            tombstones.append((row.id, row.external_memory_id, row.provider_instance_id))
            mapping = await self.db.get(NativeMemoryImport, row.id)
            if mapping is not None:
                # Import deliberately retained the original Mem0 copy. Queue
                # that exact provider ID before disabling the rollback mapping.
                await self.registry_repo.enqueue_purge_target(
                    external_memory_id=mapping.original_external_id,
                    provider_instance_id=mapping.original_provider_id,
                )
                mapping.purge_on_delete = False
                await self.db.delete(mapping)
            if operation_id:
                await self.registry_repo.enqueue_purge_target(
                    external_memory_id=f"operation:{operation_id}",
                    provider_instance_id=row.provider_instance_id,
                )
            row.status = "delete_pending"
            row.redact_content_metadata()
            row.purge_after = now
            row.purge_attempts = 0
            await index.remove(row.id)
            await entities.remove(row.id)
        if audit_operation is not None and self.config.audit_enabled:
            await self.audit_repo.log_operation(
                user_id=owner,
                agent_id=audit_agent_id,
                run_id=audit_run_id,
                project_id=audit_project_id,
                operation=audit_operation,
                external_memory_id=audit_external_id,
                memory_level=audit_memory_level,
                memory_type=audit_memory_type,
                metadata={"reason_provided": bool(reason), "versions": len(tombstones)},
                source_ref=None,
            )
        return tombstones

    async def _purge_native_tombstones(self, tombstones: list[tuple[str, str, str | None]]) -> None:
        for row_id, external_id, _instance_id in tombstones:
            if not external_id.startswith(NATIVE_PREFIX):
                continue
            try:
                # Native cleanup is local table work; it never needs the current
                # embedding/provider mode and never restores the tombstone.
                await delete_native_registry_rows(self.db, row_id)
                row = await self.registry_repo.get_by_registry_id(row_id)
                if row is not None and row.status == "delete_pending":
                    row.status = "deleted"
                    row.deleted_at = datetime.now(UTC)
                    row.purge_after = None
                await self.db.commit()
            except Exception:
                await self.db.rollback()
                logger.warning("Native memory purge deferred to lifecycle")

    async def _chain_root_id(self, registry: MemoryRegistry) -> str:
        current = registry
        seen = {current.external_memory_id}
        for _ in range(100):
            previous_id = current.supersedes_external_id
            if not previous_id:
                return current.id
            if previous_id in seen:
                raise HTTPException(status_code=409, detail="Memory version cycle")
            seen.add(previous_id)
            previous = await self.registry_repo.get_by_external_id(previous_id)
            if (
                previous is None
                or previous.user_id != registry.user_id
                or previous.agent_id != registry.agent_id
                or previous.project_id != registry.project_id
                or previous.run_id != registry.run_id
                or previous.memory_level != registry.memory_level
                or previous.scope != registry.scope
            ):
                raise HTTPException(status_code=409, detail="Memory version chain changed")
            current = previous
        raise HTTPException(status_code=409, detail="Memory version chain too long")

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
                or previous.scope != latest.scope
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
                or successor.scope != first.scope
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
        """Logically forget every memory owned by the user, then purge safely.

        All targeted rows are hidden in keyset batches before slow provider I/O.
        The initial cutoff excludes rows created after delete-all begins. The
        returned count is the durable tombstone count, not a claim of physical
        remote deletion. The lifecycle worker handles physical cleanup.
        """
        cutoff = datetime.now(UTC)
        after: tuple[datetime, str] | None = None
        tombstoned_count = 0
        while True:
            rows = await self.registry_repo.list_for_user_batch(
                user_id, cutoff=cutoff, after=after, limit=200
            )
            if not rows:
                break
            after = (rows[-1].created_at, rows[-1].id)
            tombstoned_count += len(await self._tombstone_rows(rows, reason=reason))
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
                metadata={"reason_provided": bool(reason), "deleted_count": tombstoned_count},
                source_ref=None,
            )
        await self.db.commit()
        await invalidate_memory_search_cache(user_id=user_id)
        return tombstoned_count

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

    async def _prepare_native_correction_vector(
        self,
        registry: MemoryRegistry,
        content: str,
    ) -> tuple[list[float] | None, MemoryWriteResult | None]:
        """Compute native correction embedding outside chain locks when policy allows."""
        native = self.mem0 if isinstance(self.mem0, NativeMemoryProvider) else None
        if native is None:
            return None, None
        level = MemoryLevel(registry.memory_level)
        mtype = MemoryType(registry.memory_type or MemoryType.FACT.value)
        privacy_level = MemoryPrivacy(getattr(registry, "privacy", MemoryPrivacy.NORMAL.value))
        decision = self.policy.evaluate(
            content=content,
            memory_level=level,
            memory_type=mtype,
            confidence=registry.confidence,
            privacy=privacy_level,
        )
        if not decision.allowed:
            return None, None
        governance = evaluate_memory_governance(
            content=content,
            level=level,
            confidence=(
                decision.adjusted_confidence
                if decision.adjusted_confidence is not None
                else registry.confidence
            ),
            consent_status=registry.consent_status,
            retention_days=self.config.default_retention_days,
            sensitive_filter_enabled=self.config.sensitive_filter_enabled,
        )
        if not governance.allowed:
            return None, None
        try:
            await native.ensure_compatible()
            return await native.prepare_embedding(governance.content), None
        except PolicyViolation:
            raise
        except (AiProviderError, MemoryProviderUnavailableError) as exc:
            reason = "embedding_unavailable" if exc.retryable else "embedding_rejected"
            return None, MemoryWriteResult("", level, mtype, False, reason)
        except Exception:
            logger.warning("Native memory embedding unavailable")
            return None, MemoryWriteResult("", level, mtype, False, "embedding_unavailable")

    async def _validate_correctable_registry(
        self,
        registry: MemoryRegistry | None,
        *,
        memory_id: str,
        expected_version: int | None,
    ) -> MemoryRegistry:
        if (
            registry is None
            or registry.status != "active"
            or (expected_version is not None and registry.version != expected_version)
            or (registry.expires_at is not None and registry.expires_at <= datetime.now(UTC))
        ):
            raise HTTPException(status_code=409, detail="Memory changed; refresh before correcting")
        if getattr(registry, "consent_status", None) == "withdrawn":
            raise HTTPException(status_code=422, detail="Withdrawn memory cannot be corrected")
        if registry.version >= _MAX_VERSION_CHAIN_LENGTH:
            raise HTTPException(status_code=409, detail="Memory version chain too long")
        if await self.registry_repo.get_successor(memory_id) is not None:
            raise HTTPException(status_code=409, detail="Memory already has a successor")
        return registry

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
        registry = await self._validate_correctable_registry(
            registry, memory_id=memory_id, expected_version=expected_version
        )

        root_id = await self._chain_root_id(registry)
        prepared_vector, failure = await self._prepare_native_correction_vector(registry, content)
        if failure is not None:
            return failure

        await self.registry_repo.lock_chain(
            user_id=registry.user_id or user_id, root_registry_id=root_id
        )
        registry = await self.db.scalar(
            select(MemoryRegistry)
            .where(MemoryRegistry.id == registry.id)
            # Chain lock serializes corrections; permit the staging transaction to
            # validate this predecessor and insert its successor before preflight commits.
            .with_for_update(
                read=not isinstance(self.mem0, NativeMemoryProvider),
                key_share=not isinstance(self.mem0, NativeMemoryProvider),
            )
            .execution_options(populate_existing=True)
        )
        registry = await self._validate_correctable_registry(
            registry, memory_id=memory_id, expected_version=expected_version
        )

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
            entities=(
                resolve_entities(extract_entities(content), limit=32)
                if self.config.entity_extraction_enabled
                else []
            ),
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
                "evidence_origin": "prior_version",
                "correction_reason_provided": bool(reason),
                "inferred": False,
                "requires_confirmation": False,
                "supersedes_external_id": memory_id,
            },
            deduplicate=False,
            commit=False,
            correction_root=root_id,
            prepared_vector=prepared_vector,
        )
        if not result.accepted:
            await self.db.rollback()
            return result
        try:
            corrected = await self.registry_repo.mark_corrected(
                memory_id, result.memory_id, expected_version=registry.version
            )
            if corrected is None:
                raise HTTPException(status_code=409, detail="Memory version chain changed")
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
                    metadata={
                        "replacement_id": result.memory_id,
                        "reason_provided": bool(reason),
                    },
                    source_ref=memory_id,
                )
            await self.db.commit()
        except Exception as exc:
            await self.db.rollback()
            sessions = independent_session_factory(self.db)
            if (
                sessions is not None
                and result.registry_id
                and not isinstance(self.mem0, NativeMemoryProvider)
            ):
                try:
                    await self._recover_lost_staged_write(
                        result.registry_id,
                        result.memory_id,
                        getattr(self.mem0, "instance_id", None),
                        sessions,
                    )
                except Exception:
                    logger.exception("Memory correction recovery could not be persisted")
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(
                status_code=503, detail="Memory correction requires reconciliation"
            ) from None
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
        self,
        request: MemorySearchRequest,
        *,
        audit_commit: bool = True,
    ) -> tuple[str, list[MemoryItem], bool]:
        if not self.config.enabled or getattr(self.config, "provider_kind", None) == "disabled":
            return "", [], False
        try:
            items = await self.context_builder.recall_ranked(request, audit_commit=audit_commit)
            selection = self.context_builder.select_context_block(items)
            return (
                selection.text,
                included_memory_items(items, selection.included_ids),
                self.last_recall_partial,
            )
        except Exception:
            logger.exception("Memory recall failed for user=%s", request.user_id)
            return "", [], True

    async def process_turn_memories(  # noqa: PLR0911 - explicit terminal outcomes
        self,
        *,
        user_id: str,
        agent_id: str,
        run_id: str | None,
        project_id: str | None,
        user_message: str,
        assistant_message: str,
        source_message_id: str,
        source_revision: str | None = None,
        source_kind: str | None = None,
        source_item_id: str | None = None,
        organization_id: str | None = None,
        commit: bool = True,
    ) -> list[MemoryWriteResult]:
        if not self.config.enabled or not self.config.write_enabled:
            return []
        if not source_message_id or not source_message_id.strip():
            return []
        if self.config.consent_required:
            return []
        if contains_secret(user_message) or contains_secret(assistant_message):
            return []
        if project_id:
            await self._ensure_project_access(user_id, project_id)

        started = perf_counter()
        evidence = await self.source_repo.resolve_chat(
            user_id=user_id,
            message_id=source_message_id,
            expected_text=user_message,
            project_id=project_id,
            run_id=run_id,
            agent_id=agent_id,
            source_kind=source_kind,
            source_item_id=source_item_id,
        )
        if not evidence:
            return []
        if source_revision and evidence[0].get("revision") != source_revision:
            return []
        from backend.modules.identity.organizations.policy import (  # noqa: PLC0415
            resolve_for_organization,
        )

        org_id = (
            organization_id
            if isinstance(organization_id, str) and organization_id
            else evidence[0].get("organization_id")
            if isinstance(evidence[0].get("organization_id"), str)
            else None
        )
        organization_policy = await resolve_for_organization(self.db, org_id)
        effective_policy = strictest(organization_policy, current_policy())
        with use_policy(effective_policy):
            self._enforce_memory_policy()
            outcome = await self.extractor.extract_with_metadata(
                user_message=user_message,
                assistant_message=assistant_message,
                context=ExtractionContext(
                    user_id=user_id,
                    agent_id=agent_id,
                    run_id=run_id,
                    project_id=project_id,
                    source_message_id=source_message_id,
                    source=MemorySource(evidence[0]["kind"]),
                ),
            )
            if outcome.failure_reason in {"local_provider", "provider_rejected"}:
                raise PermanentExtractionError(
                    f"Memory extraction failed: {outcome.failure_reason}"
                )
            if outcome.failure_reason and outcome.failure_reason != "extraction_disabled":
                raise RuntimeError(f"Memory extraction failed: {outcome.failure_reason}")
            candidates = outcome.candidates
            if evidence[0].get("kind") == MemorySource.MEETING.value:
                allowed = {
                    MemoryType.DECISION,
                    MemoryType.PROJECT,
                    MemoryType.PROJECT_CONTEXT,
                    MemoryType.EPISODIC,
                    MemoryType.EVENT,
                }
                candidates = [
                    candidate for candidate in candidates if candidate.memory_type in allowed
                ]
            telemetry.memory_extraction_latency_ms.observe((perf_counter() - started) * 1000)
            if not candidates:
                return []

            if any(not (c.requires_confirmation or c.inferred) for c in candidates):
                raise PermanentExtractionError("Automatic extraction requires staged review")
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
                    commit=commit,
                )
                for candidate in candidates
            ]

    async def _persist_candidate(  # noqa: PLR0911, PLR0912, PLR0915 - persistence gates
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
        commit: bool = True,
    ) -> MemoryWriteResult:
        self._enforce_memory_policy()
        level = default_level_for_type(candidate.memory_type)
        if project_id and level == MemoryLevel.USER:
            # Project-derived facts are never promoted to user-global scope
            # automatically; stage them as project review candidates instead.
            level = MemoryLevel.PROJECT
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
            agent_id=agent_id,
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
        needs_transition = bool(
            write_status == "active"
            and decision.existing_id
            and decision.operation
            in {
                ConsolidationOperation.SUPERSEDE,
                ConsolidationOperation.MERGE,
                ConsolidationOperation.UPDATE,
            }
        )
        write_version = 1
        supersedes_external_id: str | None = None
        if needs_transition:
            existing_row = await self.registry_repo.get_by_external_id(decision.existing_id or "")
            if existing_row is None or existing_row.status != "active":
                return MemoryWriteResult(
                    memory_id="",
                    memory_level=level,
                    memory_type=candidate.memory_type,
                    accepted=False,
                    rejection_reason="version_chain_changed",
                )
            root_id = await self._chain_root_id(existing_row)
            await self.registry_repo.lock_chain(user_id=user_id, root_registry_id=root_id)
            existing_row = await self.registry_repo.get_by_external_id(decision.existing_id or "")
            if existing_row is None or existing_row.status != "active":
                return MemoryWriteResult(
                    memory_id="",
                    memory_level=level,
                    memory_type=candidate.memory_type,
                    accepted=False,
                    rejection_reason="version_chain_changed",
                )
            write_version = existing_row.version + 1
            supersedes_external_id = existing_row.external_memory_id
        result = await self.remember(
            user_id=user_id,
            agent_id=agent_id,
            content=content,
            memory_level=level.value,
            memory_type=candidate.memory_type.value,
            run_id=run_id if level in {MemoryLevel.SESSION, MemoryLevel.EPISODIC} else None,
            project_id=project_id if level in {MemoryLevel.PROJECT, MemoryLevel.EPISODIC} else None,
            confidence=candidate.confidence,
            importance=candidate.importance,
            entities=candidate.entities,
            source=evidence[0]["kind"] if evidence else MemorySource.CHAT.value,
            source_ref=(evidence[0].get("source_ref") or source_message_id if evidence else None),
            status=write_status,
            version=write_version,
            supersedes_external_id=supersedes_external_id,
            commit=commit and not needs_transition,
            valid_from=candidate.valid_from,
            expires_at=candidate.expires_at,
            occurred_at=candidate.occurred_at,
            provenance_extra={
                "source_message_ids": [entry["source_message_id"] for entry in evidence or []],
                "evidence": evidence or [],
                "evidence_verified": bool(candidate.evidence_quote),
                "evidence_quote": candidate.evidence_quote,
                "source_revision": evidence[0]["revision"] if evidence else None,
                "processing_policy": current_policy().value,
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
        if needs_transition:
            if not result.accepted or not result.memory_id:
                await self.db.rollback()
                return result
            try:
                transitioned = await self.registry_repo.mark_superseded(
                    decision.existing_id or "", result.memory_id
                )
            except ValueError:
                transitioned = None
            if transitioned is None:
                await self.db.rollback()
                sessions = independent_session_factory(self.db)
                if (
                    sessions is not None
                    and result.registry_id
                    and not isinstance(self.mem0, NativeMemoryProvider)
                ):
                    try:
                        await self._recover_lost_staged_write(
                            result.registry_id,
                            result.memory_id,
                            getattr(self.mem0, "instance_id", None),
                            sessions,
                        )
                    except Exception:
                        logger.exception("Memory supersession recovery could not be persisted")
                return MemoryWriteResult(
                    memory_id="",
                    memory_level=level,
                    memory_type=candidate.memory_type,
                    accepted=False,
                    rejection_reason="version_chain_changed",
                )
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
        scoped_project = (
            project_id if level in {MemoryLevel.PROJECT, MemoryLevel.EPISODIC} else None
        )
        native = isinstance(self.mem0, NativeMemoryProvider)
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
            consent_required=self.config.consent_required,
            native_only=native,
            provider_instance_id=None if native else getattr(self.mem0, "instance_id", None),
        )
        indexed = []
        async with asyncio.timeout(self.config.extraction_timeout_seconds):
            vector = await self.mem0.search(
                query=candidate.content,
                memory_level=level,
                user_id=user_id,
                agent_id=agent_id,
                run_id=run_id if level in {MemoryLevel.SESSION, MemoryLevel.EPISODIC} else None,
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
        agent_id: str,
        memory_level: MemoryLevel,
        run_id: str | None,
        project_id: str | None,
    ) -> None:
        if memory_level in {MemoryLevel.USER, MemoryLevel.AGENT} and project_id:
            raise HTTPException(
                status_code=422,
                detail=f"project_id is not allowed for {memory_level.value} memory",
            )
        if memory_level == MemoryLevel.PROJECT and not project_id:
            raise HTTPException(
                status_code=422,
                detail="project_id is required for project memory",
            )
        if memory_level == MemoryLevel.SESSION and not run_id:
            raise HTTPException(status_code=422, detail="run_id is required for session memory")
        if project_id:
            # Every supplied project is authorized, not only PROJECT-level writes.
            await self._ensure_project_access(user_id, project_id)
        if run_id:
            owned = await self.source_repo.owned_run(
                user_id=user_id,
                run_id=run_id,
                agent_id=agent_id,
                project_id=project_id,
            )
            if owned is None:
                raise HTTPException(
                    status_code=403, detail="Run is not owned by this user or agent"
                )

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
        if operation == "correct" and getattr(registry, "consent_status", None) == "withdrawn":
            raise HTTPException(status_code=422, detail="Withdrawn memory cannot be corrected")
        if registry.project_id and operation != "forget":
            await self._ensure_project_access(user_id, registry.project_id)
        return registry

    async def _verify_proposal_source(self, row: MemoryRegistry) -> ProcessingPolicy:
        provenance = self._registry_provenance(row)
        snapshot_policy = (
            parse_policy(provenance.get("processing_policy"))
            if isinstance(provenance.get("processing_policy"), str)
            else None
        )
        evidence = provenance.get("evidence")
        first_evidence = evidence[0] if isinstance(evidence, list) and evidence else {}
        if not isinstance(first_evidence, dict):
            first_evidence = {}
        source_ref = first_evidence.get("source_message_id") or provenance.get("source_ref")
        if not source_ref:
            source_name = provenance.get("source")
            if source_name not in {None, MemorySource.MANUAL.value}:
                raise HTTPException(
                    status_code=409,
                    detail="Memory source was deleted, redacted or is no longer authorized",
                )
            effective_policy = strictest(snapshot_policy, current_policy())
            with use_policy(effective_policy):
                self._enforce_memory_policy()
            return effective_policy
        source = await self.source_repo.resolve_source(
            user_id=row.user_id or "",
            message_id=str(source_ref),
            project_id=row.project_id,
            run_id=row.run_id,
            agent_id=row.agent_id or "default",
            source_kind=first_evidence.get("kind"),
            source_item_id=first_evidence.get("source_item_id"),
        )
        if source is None:
            raise HTTPException(
                status_code=409,
                detail="Memory source was deleted, redacted or is no longer authorized",
            )
        revision = provenance.get("source_revision")
        if revision and source.get("revision") != revision:
            raise HTTPException(
                status_code=409, detail="Memory source changed; refresh before approving"
            )
        quote = provenance.get("evidence_quote")
        if quote is not None and (
            not isinstance(quote, str)
            or not quote.strip()
            or len(quote) > _MAX_EVIDENCE_QUOTE_CHARS
            or quote not in str(source.get("content", ""))
        ):
            raise HTTPException(
                status_code=409,
                detail="Memory evidence does not match the canonical source",
            )
        if isinstance(evidence, list):
            canonical_content = str(source.get("content", ""))
            for entry in evidence:
                if not isinstance(entry, dict):
                    continue
                entry_quote = entry.get("quote")
                if entry_quote is not None and (
                    not isinstance(entry_quote, str)
                    or len(entry_quote) > _MAX_EVIDENCE_QUOTE_CHARS
                    or entry_quote not in canonical_content
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="Memory evidence does not match the canonical source",
                    )
        from backend.modules.identity.organizations.policy import (  # noqa: PLC0415
            resolve_for_organization,
        )

        organization_id = source.get("organization_id")
        organization_policy = await resolve_for_organization(
            self.db,
            organization_id if isinstance(organization_id, str) else None,
        )
        effective_policy = strictest(
            organization_policy,
            snapshot_policy,
            current_policy(),
        )
        with use_policy(effective_policy):
            self._enforce_memory_policy()
        return effective_policy

    async def _filter_authorized_read_items(  # noqa: PLR0912 - explicit read gates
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
            if getattr(registry, "consent_status", None) == "withdrawn":
                continue
            if self.config.consent_required and (
                getattr(registry, "consent_status", None) != "explicit"
            ):
                continue
            external_id = registry.external_memory_id or ""
            current_instance = getattr(getattr(self, "mem0", None), "instance_id", None)
            if not external_id.startswith((NATIVE_PREFIX, "proposal:", "operation:")) and (
                not current_instance or registry.provider_instance_id != current_instance
            ):
                logger.warning("Memory provider identity unavailable id=%s", item.id)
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
    def _matches_requested_scope(  # noqa: PLR0911 - explicit scope contract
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
        if level == MemoryLevel.USER:
            return registry.project_id is None
        if level == MemoryLevel.AGENT:
            return registry.project_id is None and (
                agent_id is None or registry.agent_id == agent_id
            )
        if level == MemoryLevel.PROJECT:
            return bool(project_id and registry.project_id == project_id)
        if level == MemoryLevel.SESSION:
            return bool(
                agent_id
                and run_id
                and registry.agent_id == agent_id
                and registry.run_id == run_id
                and registry.project_id == project_id
            )
        if level == MemoryLevel.EPISODIC:
            # Preserve the supplied authorized event context; never broaden it.
            return registry.project_id == project_id and registry.run_id == run_id
        return False

    async def _ensure_project_access(self, user_id: str, project_id: str) -> None:
        if not await self.project_access.has_project_access(project_id, user_id):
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
