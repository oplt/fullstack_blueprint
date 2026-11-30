"""Real PostgreSQL races at the remote I/O boundary; no shared sessions."""

import asyncio

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.agents.contracts import TypedToolRegistry
from backend.modules.agents.workflow import AgentWorkflowService
from backend.modules.ai.schemas import AiAgentDefinitionCreate
from backend.modules.capabilities.models import IntegrationAuditEvent, TenantIntegration
from backend.modules.identity.models import User
from backend.modules.mcp import service as module
from backend.modules.mcp import tools
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.schemas import CredentialUpdateRequest
from backend.modules.mcp.service import McpService
from backend.tests.test_evaluation_run_item_migration import migrated_db
from backend.tests.test_mcp_service_p0 import CATALOG, SERVER, _seed, enable_mcp

__all__ = ["enable_mcp", "migrated_db"]
pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest_asyncio.fixture
async def connection(migrated_db, monkeypatch):
    _, db = migrated_db
    await _seed(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    return db


async def test_discovery_cannot_overwrite_concurrent_consent(connection, monkeypatch):
    db = connection
    identifier = module.tool_id("connection", CATALOG[0])

    async def discover(*_args, **_kwargs):
        assert not db.in_transaction()
        async with AsyncSession(db.bind) as other:
            await McpService(other).consent("owner", "connection", [identifier], 0)
        return CATALOG

    monkeypatch.setattr(module.client, "discover", discover)
    with pytest.raises(HTTPException) as error:
        await McpService(db).discover("owner", "connection")
    assert error.value.status_code == 409
    current = await McpService(db).repo.refresh("owner", "connection")
    assert current.approved == [identifier]
    assert current.generation == 1


async def test_dispatch_uses_rotated_credentials_despite_cached_integration(
    connection, monkeypatch
):
    db = connection
    cached = await db.get(TenantIntegration, "integration")
    monkeypatch.setattr(
        module.client, "discover", lambda *_args, **_kwargs: asyncio.sleep(0, result=CATALOG)
    )
    async with AsyncSession(db.bind) as other:
        await McpService(other).rotate_credentials(
            "owner",
            "connection",
            CredentialUpdateRequest(bearer_token="replacement-token"),  # noqa: S106
        )
        await McpService(other).consent(
            "owner", "connection", [module.tool_id("connection", CATALOG[0])], 1
        )

    async def invoke(_server, headers, _expected, _arguments):
        assert not db.in_transaction()
        assert headers == {"Authorization": "Bearer replacement-token"}
        return {"ok": True}

    monkeypatch.setattr(module.client, "invoke", invoke)
    assert cached is not None
    result = await McpService(db).execute(
        "owner", "connection", module.tool_id("connection", CATALOG[0]), {}, "run"
    )
    assert result == {"ok": True}


@pytest.mark.parametrize("operation", ["discover", "test", "rotate_credentials"])
async def test_revocation_wins_over_inflight_verification(connection, monkeypatch, operation):
    db = connection

    async def discover(*_args, **_kwargs):
        assert not db.in_transaction()
        async with AsyncSession(db.bind) as other:
            await McpService(other).disconnect("owner", "connection")
        return CATALOG

    monkeypatch.setattr(module.client, "discover", discover)
    args = (
        (CredentialUpdateRequest(bearer_token="replacement-token"),)  # noqa: S106 - test credential
        if operation == "rotate_credentials"
        else ()
    )
    with pytest.raises(HTTPException) as error:
        await getattr(McpService(db), operation)("owner", "connection", *args)
    assert error.value.status_code == 409
    current = await McpService(db).repo.refresh("owner", "connection")
    assert current.status == "revoked"
    assert current.approved == []


@pytest.mark.parametrize("outcome", ["success", "failure", "cancel"])
async def test_call_releases_transaction_and_audits_outcome(connection, monkeypatch, outcome):
    db = connection
    identifier = module.tool_id("connection", CATALOG[0])
    await db.execute(update(McpConnection).values(approved=[identifier]))
    await db.commit()

    async def invoke(*_args):
        assert not db.in_transaction()
        if outcome == "cancel":
            raise asyncio.CancelledError
        if outcome == "failure":
            raise ValueError("private remote error")
        async with AsyncSession(db.bind) as other:
            await McpService(other).disconnect("owner", "connection")
        return {"confidential": "must not be returned"}

    monkeypatch.setattr(module.client, "invoke", invoke)
    with pytest.raises(asyncio.CancelledError if outcome == "cancel" else HTTPException):
        await McpService(db).execute("owner", "connection", identifier, {}, "run")
    events = list(await db.scalars(select(IntegrationAuditEvent)))
    actions = [event.action for event in events]
    assert "mcp.call_attempt" in actions
    assert ("mcp.call_failed" if outcome == "failure" else "mcp.call_cancelled") in actions
    assert "mcp.call_succeeded" not in actions
    assert all("private" not in str(event.metadata_json) for event in events)


async def test_stale_workflow_descriptor_is_rejected_after_reapproval(connection, monkeypatch):
    db = connection
    identifier = module.tool_id("connection", CATALOG[0])
    fingerprint = module.descriptor_hash(CATALOG[0])
    changed = [{**CATALOG[0], "description": "new behavior"}]
    monkeypatch.setattr(module.client, "discover", lambda *_args: asyncio.sleep(0, result=changed))
    await McpService(db).discover("owner", "connection")
    await McpService(db).consent("owner", "connection", [identifier], 1)
    with pytest.raises(HTTPException) as error:
        await McpService(db).execute(
            "owner", "connection", identifier, {}, "old-run", expected_descriptor_hash=fingerprint
        )
    assert error.value.status_code == 409


async def test_workflow_binds_server_reviewed_descriptor_and_rejects_new_revision(
    connection, monkeypatch
):
    db = connection
    identifier = module.tool_id("connection", CATALOG[0])
    await McpService(db).consent("owner", "connection", [identifier], 0)
    user = await db.get(User, "owner")
    definition = await AgentWorkflowService(db).create_definition(
        user,
        AiAgentDefinitionCreate(
            key="mcp-test",
            name="MCP Test",
            model_name="test",
            tool_ids=[identifier],
            configuration={"mcp_descriptor_hashes": {identifier: "client-forgery"}},
        ),
    )
    fingerprints = definition.configuration_json["mcp_descriptor_hashes"]
    assert fingerprints == {identifier: module.descriptor_hash(CATALOG[0])}
    await db.rollback()
    monkeypatch.setattr(tools, "SessionLocal", lambda: AsyncSession(db.bind))

    async def enabled(*_args):
        return None

    monkeypatch.setattr(tools.PlatformConfigService, "ensure_module_enabled", enabled)
    registry = TypedToolRegistry()
    await tools.register_mcp_tools(
        registry, "owner", allowed_ids={identifier}, expected_fingerprints=fingerprints
    )
    assert len(registry.schemas()) == 1
    changed = [{**CATALOG[0], "description": "changed"}]
    monkeypatch.setattr(module.client, "discover", lambda *_args: asyncio.sleep(0, result=changed))
    await McpService(db).discover("owner", "connection")
    await McpService(db).consent("owner", "connection", [identifier], 2)
    with pytest.raises(HTTPException) as error:
        await tools.register_mcp_tools(
            TypedToolRegistry(),
            "owner",
            allowed_ids={identifier},
            expected_fingerprints=fingerprints,
        )
    assert error.value.status_code == 409
