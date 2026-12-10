"""Real PostgreSQL races at the remote I/O boundary; no shared sessions."""

import asyncio

import pytest
import pytest_asyncio
from backend.modules.agents.contracts import TypedToolRegistry
from backend.modules.agents.workflow import AgentWorkflowService
from backend.modules.ai.schemas import AiAgentDefinitionCreate
from backend.modules.capabilities.models import (
    IntegrationAuditEvent,
    TenantIntegration,
)
from backend.modules.identity.models import User
from backend.modules.integrations.service import IntegrationRegistry
from backend.modules.mcp import service as module
from backend.modules.mcp import tools
from backend.modules.mcp.errors import McpErrorKind, McpFailure
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.schemas import ConnectRequest, CredentialUpdateRequest
from backend.modules.mcp.service import McpService
from backend.modules.platform.models import AppSetting
from backend.tests.fakes.mcp_server import CATALOG, SERVER
from backend.tests.fixtures.mcp import seed_mcp
from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.integration,
    pytest.mark.usefixtures("enable_mcp"),
]


@pytest_asyncio.fixture
async def connection(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    return db


async def test_selected_connection_requires_current_owner_health_and_consent(connection):
    service = McpService(connection)
    for owner, cid, status in (
        ("other", "connection", 404),
        ("owner", "unknown", 404),
        ("owner", "connection", 409),
    ):
        with pytest.raises(HTTPException) as error:
            await service.preflight(owner, cid)
        assert error.value.status_code == status

    identifier = module.tool_id("connection", CATALOG[0])
    await service.consent("owner", "connection", [identifier], 0)
    await service.preflight("owner", "connection")

    await connection.execute(update(McpConnection).values(status="unhealthy"))
    await connection.commit()
    with pytest.raises(HTTPException) as error:
        await service.preflight("owner", "connection")
    assert error.value.status_code == 409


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


async def test_newest_health_attempt_wins_without_changing_consent(connection, monkeypatch):
    started = asyncio.Event()
    finish = asyncio.Event()

    async def discover(*_args, **_kwargs):
        if not started.is_set():
            started.set()
            await finish.wait()
            raise ValueError("Older request failed")
        return CATALOG

    monkeypatch.setattr(module.client, "discover", discover)
    older = asyncio.create_task(McpService(connection).test("owner", "connection"))
    await asyncio.wait_for(started.wait(), 5)
    try:
        async with AsyncSession(connection.bind) as newer:
            result = await McpService(newer).test("owner", "connection")
            assert result.generation == 0
    finally:
        finish.set()
        with pytest.raises(HTTPException):
            await older
    row = await McpService(connection).repo.refresh("owner", "connection")
    assert row.status == "connected"
    assert row.error_code is None
    assert row.generation == 0


async def test_two_initial_connects_serialize_existing_definition(connection, monkeypatch):
    db = connection
    await db.execute(delete(McpConnection))
    await db.execute(delete(TenantIntegration))
    await db.commit()

    async def discover(*_args, **_kwargs):
        await asyncio.sleep(0)
        return CATALOG

    monkeypatch.setattr(module.client, "discover", discover)

    async def connect():
        async with AsyncSession(db.bind) as session:
            try:
                return await McpService(session).connect(
                    "owner",
                    ConnectRequest(server_name="test", bearer_token="token"),  # noqa: S106
                )
            except HTTPException as exc:
                return exc.status_code

    results = await asyncio.gather(connect(), connect())
    assert sum(isinstance(result, module.ConnectionView) for result in results) == 1
    assert results.count(409) == 1
    assert await db.scalar(select(func.count()).select_from(TenantIntegration)) == 1
    assert await db.scalar(select(func.count()).select_from(McpConnection)) == 1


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

    async def invoke(_server, headers, _expected, _arguments, *, before_dispatch, **_kwargs):
        assert not db.in_transaction()
        assert headers == {"Authorization": "Bearer replacement-token"}
        await before_dispatch()
        return {"ok": True}

    monkeypatch.setattr(module.client, "invoke", invoke)
    assert cached is not None
    result = await McpService(db).execute(
        "owner", "connection", module.tool_id("connection", CATALOG[0]), {}, "run"
    )
    assert result == {"ok": True}


@pytest.mark.parametrize(
    "change",
    [
        "revoke",
        "rotate",
        "configuration",
        "processing_policy",
        "consent_removed",
        "module_disabled",
    ],
)
async def test_final_guard_blocks_changed_authorization_before_remote_call(
    connection, monkeypatch, change
):
    db = connection
    identifier = module.tool_id("connection", CATALOG[0])
    await db.execute(update(McpConnection).values(approved=[identifier]))
    await db.commit()
    remote_calls = []

    async def invoke(_server, _headers, _expected, _arguments, *, before_dispatch, **_kwargs):
        assert not db.in_transaction()
        before_session = _kwargs.get("before_session")
        if before_session is not None:
            await before_session()
        if change == "processing_policy":
            monkeypatch.setattr(module.settings, "PROCESSING_POLICY", "local_only")
        elif change == "configuration":
            monkeypatch.setattr(
                module,
                "servers",
                lambda: {"test": SERVER.model_copy(update={"read_only_tools": frozenset()})},
            )
        elif change == "consent_removed":
            async with AsyncSession(db.bind) as other:
                await other.execute(
                    update(McpConnection).values(
                        approved=[], generation=McpConnection.generation + 1
                    )
                )
                await other.commit()
        elif change == "module_disabled":
            async with AsyncSession(db.bind) as other:
                other.add(AppSetting(key="platform.module_override.ai", value="false"))
                await other.commit()
        else:
            async with AsyncSession(db.bind) as other:
                if change == "revoke":
                    await McpService(other).disconnect("owner", "connection")
                else:
                    monkeypatch.setattr(
                        module.client,
                        "discover",
                        lambda *_args, **_kwargs: asyncio.sleep(0, result=CATALOG),
                    )
                    await McpService(other).rotate_credentials(
                        "owner",
                        "connection",
                        CredentialUpdateRequest(bearer_token="replacement-token"),  # noqa: S106
                    )
        await before_dispatch()
        remote_calls.append(True)
        return {"ok": True}

    monkeypatch.setattr(module.client, "invoke", invoke)
    with pytest.raises(HTTPException) as error:
        await McpService(db).execute("owner", "connection", identifier, {}, "run")
    assert error.value.status_code in {403, 404, 409}
    assert remote_calls == []


async def test_local_revocation_cancels_queued_dispatch(connection, monkeypatch):
    db = connection
    identifier = module.tool_id("connection", CATALOG[0])
    await db.execute(update(McpConnection).values(approved=[identifier]))
    await db.commit()
    queued = asyncio.Event()
    remote_calls = []

    async def invoke(_server, _headers, _expected, _arguments, *, before_dispatch, **_kwargs):
        queued.set()
        await asyncio.Event().wait()
        await before_dispatch()
        remote_calls.append(True)
        return {"ok": True}

    monkeypatch.setattr(module.client, "invoke", invoke)
    running = asyncio.create_task(
        McpService(db).execute("owner", "connection", identifier, {}, "run")
    )
    await asyncio.wait_for(queued.wait(), 5)
    async with AsyncSession(db.bind) as other:
        await McpService(other).disconnect("owner", "connection")
    with pytest.raises(asyncio.CancelledError):
        await running
    assert remote_calls == []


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


@pytest.mark.parametrize(
    "outcome", ["success", "failure", "cancel_after_dispatch", "cancel_before_dispatch"]
)
async def test_call_releases_transaction_and_audits_outcome(connection, monkeypatch, outcome):
    db = connection
    identifier = module.tool_id("connection", CATALOG[0])
    await db.execute(update(McpConnection).values(approved=[identifier]))
    await db.commit()

    async def invoke(*_args, before_dispatch, on_dispatch, **_kwargs):
        assert not db.in_transaction()
        if outcome == "cancel_before_dispatch":
            # Cancellation while still queued: no send may have started.
            raise asyncio.CancelledError
        await before_dispatch()
        await on_dispatch()
        if outcome.startswith("cancel"):
            raise asyncio.CancelledError
        if outcome == "failure":
            raise ValueError("private remote error")
        async with AsyncSession(db.bind) as other:
            await McpService(other).disconnect("owner", "connection")
        return {"confidential": "must not be returned"}

    monkeypatch.setattr(module.client, "invoke", invoke)
    with pytest.raises(asyncio.CancelledError if outcome.startswith("cancel") else HTTPException):
        await McpService(db).execute("owner", "connection", identifier, {}, "run")
    events = list(await db.scalars(select(IntegrationAuditEvent)))
    actions = [event.action for event in events]
    assert "mcp.call_attempt" in actions
    expected = {
        "failure": "mcp.call_dispatch_unknown",
        "cancel_after_dispatch": "mcp.call_dispatch_unknown",
        "cancel_before_dispatch": "mcp.call_cancelled",
        "success": "mcp.call_result_withheld",
    }
    assert expected[outcome] in actions
    forbidden = {
        "cancel_after_dispatch": "mcp.call_cancelled",
        "cancel_before_dispatch": "mcp.call_dispatch_unknown",
    }.get(outcome)
    if forbidden:
        assert forbidden not in actions
    assert "mcp.call_succeeded" not in actions
    assert all("private" not in str(event.metadata_json) for event in events)
    if outcome == "cancel_after_dispatch":
        # An in-flight cancellation after dispatch is an unknown receipt, never
        # proof of undo; the dispatched marker must be visible in the audit.
        unknown = next(event for event in events if event.action == "mcp.call_dispatch_unknown")
        assert unknown.metadata_json["dispatched"] is True
        assert unknown.metadata_json["stage"] == "dispatch_started"


async def test_stale_workflow_descriptor_is_rejected_after_reapproval(connection, monkeypatch):
    db = connection
    identifier = module.tool_id("connection", CATALOG[0])
    fingerprint = module.tool_revision_hash(CATALOG[0], SERVER.endpoint_hash)
    changed = [{**CATALOG[0], "description": "new behavior"}]
    monkeypatch.setattr(
        module.client, "discover", lambda *_args, **_kwargs: asyncio.sleep(0, result=changed)
    )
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
    with pytest.raises(HTTPException) as stale:
        await AgentWorkflowService(db).create_definition(
            user,
            AiAgentDefinitionCreate(
                key="mcp-test",
                name="MCP Test",
                model_name="test",
                tool_ids=[identifier],
                reviewed_mcp_fingerprints={identifier: "stale"},
            ),
        )
    assert stale.value.status_code == 409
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
    assert fingerprints == {identifier: module.tool_revision_hash(CATALOG[0], SERVER.endpoint_hash)}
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
    monkeypatch.setattr(
        module.client, "discover", lambda *_args, **_kwargs: asyncio.sleep(0, result=changed)
    )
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


async def test_required_mcp_tool_is_reserved_before_relevance_cap(connection, monkeypatch):
    db = connection
    server = SERVER.model_copy(update={"read_only_tools": frozenset({"search", "zzz"})})
    catalog = [CATALOG[0], {**CATALOG[0], "name": "zzz"}]
    required = module.tool_id("connection", catalog[1])
    await db.execute(
        update(McpConnection).values(
            catalog=catalog,
            endpoint_hash=server.endpoint_hash,
            approved=[module.tool_id("connection", item) for item in catalog],
        )
    )
    await db.commit()
    monkeypatch.setattr(module, "servers", lambda: {"test": server})
    monkeypatch.setattr(tools, "SessionLocal", lambda: AsyncSession(db.bind))
    registry = TypedToolRegistry()
    selected = await tools.register_mcp_tools(
        registry, "owner", prompt="search", tool_limit=1, required_ids={required}
    )
    assert selected == [required]


async def test_failing_attempt_audit_prevents_remote_dispatch(connection, monkeypatch):
    """A non-durable attempt must never be followed by a network dispatch."""
    db = connection
    identifier = module.tool_id("connection", CATALOG[0])
    await db.execute(update(McpConnection).values(approved=[identifier]))
    await db.commit()
    remote_calls = []

    async def invoke(*_args, **_kwargs):
        remote_calls.append(True)
        return {"ok": True}

    monkeypatch.setattr(module.client, "invoke", invoke)

    async def failing_audit(*_args, **_kwargs):
        raise SQLAlchemyError("database unavailable during audit persistence")

    monkeypatch.setattr(IntegrationRegistry, "audit", failing_audit)
    with pytest.raises(HTTPException) as error:
        await McpService(db).execute("owner", "connection", identifier, {}, "run")
    assert error.value.status_code == 503
    assert remote_calls == []


async def test_failed_terminal_audit_withholds_result(connection, monkeypatch):
    """A success audit that cannot be committed durably withholds the result."""
    db = connection
    identifier = module.tool_id("connection", CATALOG[0])
    await db.execute(update(McpConnection).values(approved=[identifier]))
    await db.commit()

    async def invoke(*_args, before_dispatch, **_kwargs):
        await before_dispatch()
        return {"confidential": "must not be returned"}

    monkeypatch.setattr(module.client, "invoke", invoke)

    real_audit = IntegrationRegistry.audit

    async def failing_success_audit(self, *args, **kwargs):
        if args[3] == "mcp.call_succeeded" or kwargs.get("action") == "mcp.call_succeeded":
            raise SQLAlchemyError("database unavailable during terminal audit")
        return await real_audit(self, *args, **kwargs)

    monkeypatch.setattr(IntegrationRegistry, "audit", failing_success_audit)
    with pytest.raises(McpFailure) as error:
        await McpService(db).execute("owner", "connection", identifier, {}, "run")
    assert error.value.reason in {McpErrorKind.UNAVAILABLE}
    events = list(await db.scalars(select(IntegrationAuditEvent)))
    actions = [event.action for event in events]
    assert "mcp.call_attempt" in actions
    assert "mcp.call_result_withheld" in actions
    assert "mcp.call_succeeded" not in actions
    assert all("confidential" not in str(event.metadata_json) for event in events)


async def test_terminal_fence_serializes_success_audit_with_revocation(connection, monkeypatch):
    """Revocation cannot interleave between the final check and the success audit.

    The result authorization and the success audit commit under the connection
    row lock in one short transaction, so a concurrent disconnect either
    happens before (result withheld) or after (authorized success) the fence.
    """
    db = connection
    identifier = module.tool_id("connection", CATALOG[0])
    await db.execute(update(McpConnection).values(approved=[identifier]))
    await db.commit()

    async def invoke(*_args, before_dispatch, **_kwargs):
        await before_dispatch()
        return {"ok": True}

    monkeypatch.setattr(module.client, "invoke", invoke)

    real_audit = IntegrationRegistry.audit
    disconnect_done = asyncio.Event()
    revoker_holder: list[asyncio.Task] = []

    async def fence_audit(self, *args, **kwargs):
        action = args[3] if len(args) > 3 else kwargs.get("action")
        if action != "mcp.call_succeeded":
            return await real_audit(self, *args, **kwargs)
        # A concurrent revocation arrives while the fence holds the row lock.
        # The disconnect must block until the fence commits; it cannot
        # interleave between the final authorization and the success audit.
        revoker_holder.append(asyncio.create_task(_disconnect_later(db, disconnect_done)))
        await asyncio.sleep(0.5)
        assert not disconnect_done.is_set(), "disconnect must wait for the fence"
        return await real_audit(self, *args, **kwargs)

    monkeypatch.setattr(IntegrationRegistry, "audit", fence_audit)
    result = await McpService(db).execute("owner", "connection", identifier, {}, "run")
    assert result == {"ok": True}
    await asyncio.wait_for(revoker_holder[0], 10)
    assert disconnect_done.is_set()
    events = list(await db.scalars(select(IntegrationAuditEvent)))
    assert "mcp.call_succeeded" in [event.action for event in events]
    current = await McpService(db).repo.refresh("owner", "connection")
    assert current.status == "revoked"
    assert current.approved == []


async def _disconnect_later(db, done: asyncio.Event):
    async with AsyncSession(db.bind) as other:
        await McpService(other).disconnect("owner", "connection")
    done.set()


@pytest.mark.parametrize("operation", ["discover", "test"])
@pytest.mark.parametrize("interference", ["revoked", "rotated", "module_disabled"])
async def test_health_operation_revalidates_after_admission_wait(
    connection, monkeypatch, operation, interference
):
    """Policy or account state changed while queued must block the remote call."""
    db = connection
    network_calls = []

    async def discover(_server, _headers, *, before_session=None, **_kwargs):
        assert not db.in_transaction()
        if interference == "revoked":
            async with AsyncSession(db.bind) as other:
                await McpService(other).disconnect("owner", "connection")
        elif interference == "rotated":
            monkeypatch.setattr(
                module.client,
                "discover",
                lambda *_args, **_kwargs: asyncio.sleep(0, result=CATALOG),
            )
            async with AsyncSession(db.bind) as other:
                await McpService(other).rotate_credentials(
                    "owner",
                    "connection",
                    CredentialUpdateRequest(bearer_token="replacement-token"),  # noqa: S106
                )
        else:
            async with AsyncSession(db.bind) as other:
                other.add(AppSetting(key="platform.module_override.ai", value="false"))
                await other.commit()
        await before_session()
        network_calls.append(True)
        return CATALOG

    monkeypatch.setattr(module.client, "discover", discover)
    with pytest.raises(HTTPException) as error:
        await getattr(McpService(db), operation)("owner", "connection")
    assert error.value.status_code in {403, 404, 409}
    assert network_calls == []
