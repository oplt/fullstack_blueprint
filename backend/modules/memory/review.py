"""Version-fenced proposal review; unknown remote outcomes never blindly replay."""

import json
import logging
from datetime import UTC, datetime

from fastapi import HTTPException

from backend.core.processing_policy import PolicyViolation, use_policy
from backend.modules.memory.cache import invalidate_memory_search_cache
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.consolidation import (
    ConsolidationDecision,
    requested_expiry_value,
)
from backend.modules.memory.domain import (
    ConsolidationOperation,
    MemoryCandidate,
    MemoryLevel,
    MemoryOperation,
    MemoryPrivacy,
    MemoryType,
)
from backend.modules.memory.entity_index import MemoryEntityIndex
from backend.modules.memory.management import MemoryManagement, record_status
from backend.modules.memory.metadata import provider_metadata
from backend.modules.memory.models import MemoryRegistry
from backend.modules.memory.relations import identify_candidate
from backend.modules.memory.repository import (
    independent_session_factory,
)
from backend.modules.memory.search import provider_read
from backend.modules.memory.vector_store import NATIVE_PREFIX, NativeMemoryProvider

logger = logging.getLogger(__name__)


class MemoryReview:
    def __init__(self, service):
        self.service = service
        self.management = MemoryManagement(service)
        self.repo = self.management.repo

    async def resolve(self, user_id: str, memory_id: str, version: int):
        row = await self.management.owned(user_id, memory_id)
        if row.status == "active" and row.approved_from_version == version:
            return row
        if row.status == "rejected" and row.version == version + 1:
            return row
        if (
            row.status == "deleted"
            and row.approved_from_version == version
            and self.service._registry_provenance(row).get("resolution") == "duplicate"
        ):
            return row
        if row.version != version or row.status != "pending_confirmation":
            raise HTTPException(
                status_code=409, detail="Memory review changed; refresh before retrying"
            )
        if record_status(row) == "expired":
            raise HTTPException(status_code=410, detail="Memory proposal expired")
        return row

    async def confirm(
        self, user_id: str, memory_id: str, version: int, *, consent_status: str = "explicit"
    ):
        row = await self.resolve(user_id, memory_id, version)
        if row.status == "active":
            return await self.management.record(row)
        if row.status == "deleted":
            resolved_to = self.service._registry_provenance(row).get("resolved_to")
            existing = (
                await self.service.registry_repo.get_by_external_id(str(resolved_to))
                if isinstance(resolved_to, str) and resolved_to
                else None
            )
            if existing is None or existing.status != "active":
                raise HTTPException(
                    status_code=409, detail="Resolved equivalent memory is no longer available"
                )
            return await self.management.record(existing)
        if row.status != "pending_confirmation":
            raise HTTPException(status_code=409, detail="Memory proposal is not pending")
        self.service._enforce_memory_policy()
        if consent_status != "explicit" or row.consent_status == "withdrawn":
            raise HTTPException(status_code=422, detail="Explicit, non-withdrawn consent required")
        effective_policy = await self.service._verify_proposal_source(row)
        with use_policy(effective_policy):
            return await self._confirm_with_policy(
                row=row,
                user_id=user_id,
                memory_id=memory_id,
                version=version,
            )

    async def _confirm_with_policy(self, *, row, user_id: str, memory_id: str, version: int):
        if (
            not self.service.config.enabled
            or not self.service.config.write_enabled
            or not self.service.mem0.available
        ):
            raise HTTPException(status_code=503, detail="Memory writes unavailable")
        record = await self.management.record(row)
        if not record.content_available:
            raise HTTPException(status_code=503, detail="Proposal content unavailable")
        decision = self.service.policy.evaluate(
            content=record.content,
            memory_level=MemoryLevel(row.memory_level),
            memory_type=MemoryType(row.memory_type),
            confidence=row.confidence,
            privacy=MemoryPrivacy(row.privacy),
        )
        if not decision.allowed:
            raise HTTPException(status_code=422, detail="Memory policy rejected this proposal")
        await self.service._authorize_write(
            user_id=user_id,
            agent_id=row.agent_id or "default",
            memory_level=MemoryLevel(row.memory_level),
            run_id=row.run_id,
            project_id=row.project_id,
        )
        provenance = self.service._registry_provenance(row)
        decision, relation_provenance = await self._relations(row, record)
        provenance.update(relation_provenance)
        provenance.update(
            verification="manual_confirmation", inferred=False, requires_confirmation=False
        )
        operation_id = f"review:{row.id}:{version}"
        provenance["operation_id"] = operation_id
        provenance["provider_instance_id"] = getattr(self.service.mem0, "instance_id", None)
        registry_id, row_user_id = row.id, row.user_id
        if decision.operation == ConsolidationOperation.NONE and decision.existing_id:
            return await self._resolve_duplicate(row, version, decision.existing_id)
        if isinstance(self.service.mem0, NativeMemoryProvider):
            return await self._confirm_native(row, record, version, provenance)
        if not await self.repo.transition(
            row.id,
            user_id,
            version,
            "pending_confirmation",
            status="confirming",
            provider_instance_id=provenance["provider_instance_id"],
            provenance_json=json.dumps(provenance),
        ):
            raise HTTPException(status_code=409, detail="Memory review changed")
        external_id = await self._publish(row, record, version, operation_id)
        try:
            await self.management.owned(user_id, memory_id)
            changed = await self.repo.transition(
                row.id,
                user_id,
                version,
                "confirming",
                commit=False,
                external_memory_id=external_id,
                provider_instance_id=getattr(self.service.mem0, "instance_id", None),
                status="active",
                version=version + 1,
                approved_from_version=version,
                proposal_content=None,
                review_expires_at=None,
                consent_status="explicit",
                last_confirmed_at=datetime.now(UTC),
                provenance_json=json.dumps(provenance),
            )
            if not changed:
                raise RuntimeError("Review finalization failed")
            await MemoryCandidateIndex(self.service.db).replace(
                row.id,
                user_id=user_id,
                content=record.content,
                identity=provenance.get("canonical_identity"),
            )
            await self.service.db.refresh(row)
            await MemoryEntityIndex(self.service.db).replace(
                row, json.loads(row.entities_json or "[]")
            )
            await self._audit(row, MemoryOperation.CONFIRM, version, external_id)
            await self.service.db.commit()
        except Exception:
            await self.service.db.rollback()
            try:
                await self._recover_lost_publish(registry_id, row_user_id, external_id)
            except Exception:
                logger.exception("Memory approval recovery could not be persisted")
            raise HTTPException(
                status_code=503, detail="Approval requires reconciliation"
            ) from None
        await invalidate_memory_search_cache(user_id=user_id)
        await self.service.db.refresh(row)
        return await self.management.record(row)

    async def _resolve_duplicate(
        self,
        row,
        version: int,
        existing_external_id: str,
    ):
        """Resolve an equivalent proposal to an existing record without a new write."""
        existing = await self.service.registry_repo.get_by_external_id(existing_external_id)
        if (
            existing is None
            or existing.status != "active"
            or (
                existing.user_id,
                existing.agent_id,
                existing.run_id,
                existing.project_id,
                existing.memory_level,
                existing.memory_type,
                existing.scope,
            )
            != (
                row.user_id,
                row.agent_id,
                row.run_id,
                row.project_id,
                row.memory_level,
                row.memory_type,
                row.scope,
            )
            or existing.consent_status == "withdrawn"
            or existing.valid_from != row.valid_from
            or requested_expiry_value(
                self.service._registry_provenance(existing), existing.expires_at
            )
            != requested_expiry_value(self.service._registry_provenance(row), row.expires_at)
            or record_status(existing) != "active"
        ):
            raise HTTPException(
                status_code=409,
                detail=f"Equivalent memory is no longer available: {existing_external_id}",
            )
        current_instance = getattr(self.service.mem0, "instance_id", None)
        external_id = existing.external_memory_id or ""
        if (
            current_instance is not None
            and not external_id.startswith((NATIVE_PREFIX, "proposal:", "operation:"))
            and existing.provider_instance_id != current_instance
        ):
            raise HTTPException(
                status_code=409,
                detail=f"Equivalent memory provider is unavailable: {existing_external_id}",
            )
        if self.service.config.consent_required and existing.consent_status != "explicit":
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Equivalent memory requires explicit consent review: {existing_external_id}"
                ),
            )

        ids = sorted({row.id, existing.id})
        locked = {
            registry_id: await self.service.db.get(
                MemoryRegistry, registry_id, with_for_update=True
            )
            for registry_id in ids
        }
        locked_proposal = locked.get(row.id)
        locked_existing = locked.get(existing.id)
        if (
            locked_proposal is None
            or locked_proposal.status != "pending_confirmation"
            or locked_proposal.version != version
            or locked_existing is None
            or locked_existing.status != "active"
            or locked_existing.consent_status == "withdrawn"
        ):
            await self.service.db.rollback()
            raise HTTPException(status_code=409, detail="Memory review changed")

        changed = await self.repo.transition(
            row.id,
            row.user_id,
            version,
            "pending_confirmation",
            commit=False,
            status="deleted",
            version=version + 1,
            approved_from_version=version,
            proposal_content=None,
            review_expires_at=None,
            entities_json="[]",
            content_hash=None,
            deleted_at=datetime.now(UTC),
            occurred_at=None,
            last_confirmed_at=None,
            consent_status="explicit",
            provenance_json=json.dumps(
                {
                    "resolution": "duplicate",
                    "resolved_to": existing.external_memory_id,
                    "approved_from_version": version,
                }
            ),
        )
        if not changed:
            await self.service.db.rollback()
            raise HTTPException(status_code=409, detail="Memory review changed")
        await MemoryCandidateIndex(self.service.db).remove(row.id)
        await MemoryEntityIndex(self.service.db).remove(row.id)

        locked_existing.consent_status = "explicit"
        locked_existing.last_confirmed_at = datetime.now(UTC)
        locked_existing.updated_at = datetime.now(UTC)
        if self.service.config.audit_enabled:
            await self.service.audit_repo.log_operation(
                user_id=row.user_id,
                agent_id=row.agent_id,
                run_id=row.run_id,
                project_id=row.project_id,
                operation=MemoryOperation.CONFIRM,
                external_memory_id=existing.external_memory_id,
                memory_level=row.memory_level,
                memory_type=row.memory_type,
                metadata={
                    "reviewed_version": version,
                    "duplicate": True,
                    "resolved_to": existing.external_memory_id,
                },
                source_ref=None,
            )
        await self.service.db.commit()
        await invalidate_memory_search_cache(user_id=row.user_id)
        await self.service.db.refresh(locked_existing)
        return await self.management.record(locked_existing)

    async def _confirm_native(self, row, record, version: int, provenance: dict):
        provider = self.service.mem0
        try:
            await provider.ensure_compatible()
            vector = await provider.prepare_embedding(record.content)
        except PolicyViolation:
            raise
        except Exception:
            raise HTTPException(status_code=503, detail="Memory embedding unavailable") from None
        external_id = f"{NATIVE_PREFIX}{row.id}"
        try:
            changed = await self.repo.transition(
                row.id,
                row.user_id,
                version,
                "pending_confirmation",
                commit=False,
                external_memory_id=external_id,
                status="active",
                version=version + 1,
                approved_from_version=version,
                proposal_content=None,
                review_expires_at=None,
                consent_status="explicit",
                last_confirmed_at=datetime.now(UTC),
                provenance_json=json.dumps(provenance),
            )
            if not changed:
                raise HTTPException(status_code=409, detail="Memory review changed")
            await self.service.db.refresh(row)
            await provider.persist(
                row,
                record.content,
                vector,
                identity=provenance.get("canonical_identity"),
            )
            await MemoryCandidateIndex(self.service.db).replace(
                row.id,
                user_id=row.user_id,
                content=record.content,
                identity=provenance.get("canonical_identity"),
            )
            await MemoryEntityIndex(self.service.db).replace(
                row, json.loads(row.entities_json or "[]")
            )
            await self._audit(row, MemoryOperation.CONFIRM, version, external_id)
            await self.service.db.commit()
        except Exception as error:
            await self.service.db.rollback()
            if isinstance(error, HTTPException):
                raise
            raise HTTPException(status_code=503, detail="Memory approval unavailable") from None
        await invalidate_memory_search_cache(user_id=row.user_id)
        await self.service.db.refresh(row)
        return await self.management.record(row)

    async def _relations(self, row, record) -> tuple[ConsolidationDecision, dict]:
        """Reassess fresh records and expose a safe duplicate decision."""
        level = MemoryLevel(row.memory_level)
        mtype = MemoryType(row.memory_type)
        provenance = self.service._registry_provenance(row)
        requested_expiry = requested_expiry_value(provenance, row.expires_at)
        if level != MemoryLevel.SESSION and mtype not in {MemoryType.EVENT, MemoryType.EPISODIC}:
            duplicate = await self.service._existing_duplicate(
                user_id=row.user_id,
                agent_id=row.agent_id or "default",
                level=level,
                project_id=row.project_id,
                scope=row.scope,
                content=row.proposal_content,
                content_hash=row.content_hash or "",
                memory_type=mtype,
                consent_status="explicit" if self.service.config.consent_required else "implicit",
                valid_from=row.valid_from,
                expires_at=requested_expiry,
            )
            if duplicate is not None and duplicate.memory_id:
                return (
                    ConsolidationDecision(
                        ConsolidationOperation.NONE,
                        existing_id=duplicate.memory_id,
                        reason="exact_duplicate",
                    ),
                    {"consolidation": [], "consolidation_status": "exact_duplicate"},
                )
        if not self.service.config.consolidation_enabled or level == MemoryLevel.SESSION:
            return (
                ConsolidationDecision(ConsolidationOperation.ADD, reason="consolidation_disabled"),
                {"consolidation_status": "disabled"},
            )
        candidate = MemoryCandidate(
            content=record.content,
            memory_type=mtype,
            confidence=row.confidence,
            importance=row.importance,
            valid_from=row.valid_from,
            expires_at=requested_expiry,
            inferred=False,
            requires_confirmation=False,
        )
        try:
            gateway = self.service.extractor._resolve_gateway()
            identity = await identify_candidate(
                candidate, gateway=gateway, config=self.service.config
            )
            existing = await self.service._consolidation_candidates(
                candidate,
                identity,
                user_id=row.user_id,
                level=level,
                agent_id=row.agent_id or "default",
                run_id=row.run_id,
                project_id=row.project_id,
            )
            existing = await self.service._filter_authorized_read_items(
                row.user_id,
                existing,
                levels=[level],
                agent_id=row.agent_id or "default",
                run_id=row.run_id,
                project_id=row.project_id,
            )
            decision = await self.service.consolidator.decide_semantic(
                candidate,
                existing,
                config=self.service.config,
                gateway=gateway,
            )
            return decision, {
                "consolidation": list(decision.relations),
                "canonical_identity": identity,
                "consolidation_status": (
                    "unknown" if decision.reason == "relation_unknown" else "verified"
                ),
            }
        except Exception:
            return (
                ConsolidationDecision(ConsolidationOperation.ADD, reason="relation_unknown"),
                {
                    "consolidation": [],
                    "canonical_identity": None,
                    "consolidation_status": "unknown",
                },
            )

    async def _audit(self, row, operation, version, external_id=None):
        if self.service.config.audit_enabled:
            await self.service.audit_repo.log_operation(
                user_id=row.user_id,
                agent_id=row.agent_id,
                run_id=row.run_id,
                project_id=row.project_id,
                operation=operation,
                external_memory_id=external_id or row.external_memory_id,
                memory_level=row.memory_level,
                memory_type=row.memory_type,
                metadata={"reviewed_version": version},
                source_ref=None,
            )

    async def _publish(self, row, record, version, operation_id: str):
        external_id = row.external_memory_id
        try:
            if row.proposal_content is not None:
                metadata = provider_metadata(record.metadata)
                metadata.update(
                    version=version + 1,
                    consent_status="explicit",
                    operation_id=operation_id,
                    content_hash=row.content_hash,
                )
                result = await provider_read(
                    lambda: self.service.mem0.add(
                        content=record.content,
                        memory_level=MemoryLevel(row.memory_level),
                        user_id=row.user_id,
                        agent_id=row.agent_id or "default",
                        run_id=row.run_id,
                        project_id=row.project_id,
                        metadata=metadata,
                    ),
                    self.service.config,
                )
                external_id = self.service._extract_memory_id(result)
                if not external_id or external_id.startswith(
                    ("proposal:", "native:", "operation:", "registry:")
                ):
                    raise RuntimeError("Unknown write outcome")
        except Exception:
            await self.repo.transition(
                row.id, row.user_id, version, "confirming", status="approval_uncertain"
            )
            raise HTTPException(
                status_code=503, detail="Approval outcome unknown; reconciliation required"
            ) from None
        return external_id

    async def _recover_lost_publish(
        self, registry_id: str, user_id: str | None, external_id: str
    ) -> None:
        """Persist known remote write as purge work when local finalize fails."""
        sessions = independent_session_factory(self.service.db)
        if sessions is None:
            return
        await self.service._recover_lost_staged_write(
            registry_id, external_id, self.service.mem0.instance_id, sessions
        )
        if user_id is not None:
            await invalidate_memory_search_cache(user_id=user_id)

    async def reject(self, user_id: str, memory_id: str, version: int):
        row = await self.resolve(user_id, memory_id, version)
        if row.status == "rejected":
            return await self.management.record(row)
        if row.status != "pending_confirmation":
            raise HTTPException(status_code=409, detail="Memory is not pending")
        row.redact_content_metadata()
        if not await self.repo.transition(
            row.id,
            user_id,
            version,
            "pending_confirmation",
            commit=False,
            status="rejected",
            version=version + 1,
            proposal_content=None,
            review_expires_at=None,
            provenance_json=None,
            entities_json="[]",
            content_hash=None,
            occurred_at=None,
            last_confirmed_at=None,
        ):
            raise HTTPException(status_code=409, detail="Memory review changed")
        await MemoryCandidateIndex(self.service.db).remove(row.id)
        await MemoryEntityIndex(self.service.db).remove(row.id)
        await self._audit(row, MemoryOperation.REJECT, version)
        await self.service.db.commit()
        await invalidate_memory_search_cache(user_id=user_id)
        await self.service.db.refresh(row)
        return await self.management.record(row)
