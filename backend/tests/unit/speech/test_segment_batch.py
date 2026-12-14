from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.speech import router
from fastapi import HTTPException, UploadFile


def files(count: int) -> list[UploadFile]:
    return [
        UploadFile(BytesIO(f"part-{index}".encode()), filename=f"{index}.webm")
        for index in range(count)
    ]


@pytest.mark.asyncio
async def test_batch_keeps_fragment_sequences_and_bytes(monkeypatch):
    upload = AsyncMock(
        side_effect=lambda **kwargs: SimpleNamespace(
            id=f"asset-{kwargs['sequence']}",
            sequence=kwargs["sequence"],
            track_id="track-0",
            size_bytes=len(kwargs["data"]),
        )
    )
    monkeypatch.setattr(router, "_service", lambda _db: SimpleNamespace(upload_segment=upload))

    result = await router.upload_segment_batch(
        "recording", files(3), 7, None, SimpleNamespace(id="user"), None
    )

    assert [item.sequence for item in result] == [7, 8, 9]
    assert [call.kwargs["data"] for call in upload.await_args_list] == [
        b"part-0",
        b"part-1",
        b"part-2",
    ]
    assert all(call.kwargs["user_id"] == "user" for call in upload.await_args_list)


@pytest.mark.asyncio
async def test_batch_rejects_too_many_fragments_before_upload(monkeypatch):
    upload = AsyncMock()
    monkeypatch.setattr(router, "_service", lambda _db: SimpleNamespace(upload_segment=upload))

    with pytest.raises(HTTPException) as error:
        await router.upload_segment_batch(
            "recording", files(6), 0, None, SimpleNamespace(id="user"), None
        )

    assert error.value.status_code == 422
    upload.assert_not_awaited()


@pytest.mark.asyncio
async def test_batch_rejects_oversize_payload_before_partial_upload(monkeypatch):
    upload = AsyncMock()
    monkeypatch.setattr(router, "_service", lambda _db: SimpleNamespace(upload_segment=upload))
    monkeypatch.setattr(router.settings, "STT_MAX_SEGMENT_BYTES", 10)

    with pytest.raises(HTTPException) as error:
        await router.upload_segment_batch(
            "recording", files(2), 0, None, SimpleNamespace(id="user"), None
        )

    assert error.value.status_code == 413
    upload.assert_not_awaited()
