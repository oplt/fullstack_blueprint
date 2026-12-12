from unittest.mock import AsyncMock, Mock

import pytest
from backend.core.config import settings
from backend.core.storage import ObjectStorage, ObjectStorageError
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.service import SpeechService
from botocore.exceptions import ClientError


@pytest.mark.asyncio
async def test_invalid_credentials_do_not_create_bucket(monkeypatch) -> None:
    monkeypatch.setattr(settings, "STORAGE_BUCKET", "test-bucket")
    monkeypatch.setattr(settings, "STORAGE_AUTO_CREATE_BUCKET", True)
    storage = ObjectStorage()
    client = Mock()
    client.head_bucket.side_effect = ClientError(
        {"Error": {"Code": "InvalidAccessKeyId", "Message": "Invalid credentials"}},
        "HeadBucket",
    )
    storage.__dict__["_client"] = client

    with pytest.raises(ObjectStorageError, match="InvalidAccessKeyId"):
        await storage.ensure_bucket()

    client.create_bucket.assert_not_called()


@pytest.mark.asyncio
async def test_missing_bucket_created_only_when_enabled(monkeypatch) -> None:
    monkeypatch.setattr(settings, "STORAGE_BUCKET", "test-bucket")
    storage = ObjectStorage()
    client = Mock()
    client.head_bucket.side_effect = ClientError(
        {"Error": {"Code": "404", "Message": "Not found"}}, "HeadBucket"
    )
    storage.__dict__["_client"] = client

    monkeypatch.setattr(settings, "STORAGE_AUTO_CREATE_BUCKET", False)
    with pytest.raises(ObjectStorageError, match="does not exist"):
        await storage.ensure_bucket()
    client.create_bucket.assert_not_called()

    monkeypatch.setattr(settings, "STORAGE_AUTO_CREATE_BUCKET", True)
    await storage.ensure_bucket()
    client.create_bucket.assert_called_once_with(Bucket="test-bucket")


@pytest.mark.asyncio
async def test_connection_status_classifies_access_denied_without_provider_details(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "STORAGE_BUCKET", "test-bucket")
    storage = ObjectStorage()
    client = Mock()
    client.head_bucket.side_effect = ClientError(
        {"Error": {"Code": "403", "Message": "forbidden"}}, "HeadBucket"
    )
    storage.__dict__["_client"] = client

    assert await storage.check_connection_status() == "forbidden"


@pytest.mark.asyncio
async def test_recording_preflight_rejects_unreachable_private_storage(monkeypatch) -> None:
    monkeypatch.setattr(settings, "STORAGE_PUBLIC_READ", False)
    storage = Mock(is_configured=True)
    storage.check_connection_status = AsyncMock(return_value="unavailable")
    service = SpeechService(Mock(), storage=storage)

    with pytest.raises(SpeechError) as error:
        await service.ensure_recording_storage()

    assert error.value.status_code == 503


@pytest.mark.asyncio
async def test_recording_preflight_preserves_safe_storage_reason(monkeypatch) -> None:
    monkeypatch.setattr(settings, "STORAGE_PUBLIC_READ", False)
    storage = Mock(is_configured=True)
    storage.check_connection_status = AsyncMock(return_value="forbidden")
    service = SpeechService(Mock(), storage=storage)

    with pytest.raises(SpeechError, match="credentials cannot access"):
        await service.ensure_recording_storage()
