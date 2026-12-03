"""Version-fenced proposal review; unknown remote outcomes never blindly replay."""

import json
from datetime import UTC, datetime

from fastapi import HTTPException

from backend.core.processing_policy import PolicyViolation
from backend.modules.memory.cache import invalidate_memory_search_cache
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.domain import (
    MemoryCandidate,
    MemoryLevel,
    MemoryOperation,
    MemoryPrivacy,
    MemoryType,
)
from backend.modules.memory.entity_index import MemoryEntityIndex
from backend.modules.memory.management import MemoryManagement, record_status
from backend.modules.memory.metadata import provider_metadata
from backend.modules.memory.relations import identify_candidate
from backend.modules.memory.search import provider_read
from backend.modules.memory.vector_store import NATIVE_PREFIX, NativeMemoryProvider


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
        if row.version != version or row.status != "pending_confirmation":
            raise HTTPException(
                status_code=409, detail="Memory review changed; refresh before retrying"
            )
        if record_status(row) == "expired":
            raise HTTPException(status_code=410, detail="Memory proposal expired")
        return row

    async def confirm(  # noqa: C901 - remote and native review share validation but different commit paths
        self, user_id: str, memory_id: str, version: int, *, consent_status: str = "explicit"
    ):
        row = await self.resolve(user_id, memory_id, version)
        if row.status == "active":
            return await self.management.record(row)
        if row.status != "pending_confirmation":
            raise HTTPException(status_code=409, detail="Memory proposal is not pending")
        self.service._enforce_memory_policy()
        if consent_status != "explicit" or row.consent_status == "withdrawn":
            raise HTTPException(status_code=422, detail="Explicit, non-withdrawn consent required")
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
            memory_level=MemoryLevel(row.memory_level),
            run_id=row.run_id,
            project_id=row.project_id,
        )
        provenance = self.service._registry_provenance(row)
        provenance.update(await self._relations(row, record))
        provenance.update(
            verification="manual_confirmation", inferred=False, requires_confirmation=False
        )
        if isinstance(self.service.mem0, NativeMemoryProvider):
            return await self._confirm_native(row, record, version, provenance)
        if not await self.repo.transition(
            row.id, user_id, version, "pending_confirmation", status="confirming"
        ):
            raise HTTPException(status_code=409, detail="Memory review changed")
        external_id = await self._publish(row, record, version)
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
            raise HTTPException(
                status_code=503, detail="Approval requires reconciliation"
            ) from None
        await invalidate_memory_search_cache(user_id=user_id)
        await self.service.db.refresh(row)
        return await self.management.record(row)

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

    async def _relations(self, row, record):
        """Reassess against fresh active records; approval remains additive."""
        if not self.service.config.consolidation_enabled or row.memory_level == "session":
            return {}
        candidate = MemoryCandidate(
            content=record.content,
            memory_type=MemoryType(row.memory_type),
            confidence=row.confidence,
            importance=row.importance,
            valid_from=row.valid_from,
            expires_at=row.expires_at,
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
                level=MemoryLevel(row.memory_level),
                agent_id=row.agent_id or "default",
                run_id=row.run_id,
                project_id=row.project_id,
            )
            existing = await self.service._filter_authorized_read_items(
                row.user_id,
                existing,
                levels=[MemoryLevel(row.memory_level)],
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
            return {"consolidation": list(decision.relations), "canonical_identity": identity}
        except Exception:
            return {"consolidation": [], "canonical_identity": None}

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

    async def _publish(self, row, record, version):
        external_id = row.external_memory_id
        try:
            if row.proposal_content is not None:
                metadata = provider_metadata(record.metadata)
                metadata.update(
                    version=version + 1,
                    consent_status="explicit",
                    operation_id=f"review:{row.id}:{version}",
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
                if not external_id or external_id.startswith("proposal:"):
                    raise RuntimeError("Unknown write outcome")
        except Exception:
            await self.repo.transition(
                row.id, row.user_id, version, "confirming", status="approval_uncertain"
            )
            raise HTTPException(
                status_code=503, detail="Approval outcome unknown; reconciliation required"
            ) from None
        return external_id

    async def reject(self, user_id: str, memory_id: str, version: int):
        row = await self.resolve(user_id, memory_id, version)
        if row.status == "rejected":
            return await self.management.record(row)
        if row.status != "pending_confirmation":
            raise HTTPException(status_code=409, detail="Memory is not pending")
        if not await self.repo.transition(
            row.id,
            user_id,
            version,
            "pending_confirmation",
            commit=False,
            status="rejected",
            version=version + 1,
            proposal_content=None,
        ):
            raise HTTPException(status_code=409, detail="Memory review changed")
        await self._audit(row, MemoryOperation.REJECT, version)
        await self.service.db.commit()
        await invalidate_memory_search_cache(user_id=user_id)
        await self.service.db.refresh(row)
        return await self.management.record(row)
