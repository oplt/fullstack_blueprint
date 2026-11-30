import hashlib
import hmac
import json
import secrets
from dataclasses import replace

import httpx
import pytest
from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.modules.messaging.installations import (
    _credentials_payload,
    create_installation,
    credential_cipher,
)
from backend.modules.messaging.models import now
from backend.modules.messaging.providers import ProviderCredentials
from backend.modules.messaging.router import router
from backend.modules.messaging.webhooks import provision
from backend.tests.factories.messaging import seed_account
from fastapi import FastAPI, HTTPException

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_provision_registers_only_trusted_callback_and_inspects_it(messaging_db, monkeypatch):
    db, _ = messaging_db
    await seed_account(db)
    monkeypatch.setattr(settings, "MESSAGING_PUBLIC_BASE_URL", "https://api.example.com")
    secret = secrets.token_urlsafe(24)
    credentials = ProviderCredentials(
        telegram_token="222222:" + "x" * 32, telegram_webhook_secret=secret
    )
    callback = None

    def respond(request):
        nonlocal callback
        if request.url.path.endswith("getMe"):
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {"id": 222222, "is_bot": True, "username": "verified_bot"},
                },
            )
        if request.url.path.endswith("setWebhook"):
            body = json.loads(request.content)
            callback = body["url"]
            assert body["secret_token"] == secret
            assert callback.startswith(
                "https://api.example.com/api/v1/messaging/webhooks/telegram/"
            )
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json={"ok": True, "result": {"url": callback}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        row = await create_installation(
            db,
            provider="telegram",
            credentials=credentials,
            label="bot",
            owner_user_id="user1",
            client=client,
        )
        result = await provision(db, row, configure=True, client=client)
    assert result.status == "configured"
    assert secret not in result.model_dump_json()


async def test_missing_manual_secret_is_rejected(messaging_db):
    db, _ = messaging_db
    with pytest.raises(HTTPException) as error:
        await create_installation(
            db,
            provider="telegram",
            credentials=ProviderCredentials(telegram_token="222222:" + "x" * 32),
            label="bot",
            owner_user_id="owner",
        )
    assert error.value.status_code == 422


async def test_signed_multi_number_callback_dispatches_every_partition(messaging_db):

    db, _ = messaging_db
    first, bot1 = await seed_account(db, provider="whatsapp")
    second, bot2 = await seed_account(db, "2", provider="whatsapp")
    credentials = replace(
        bot2.credentials, whatsapp_app_secret=bot1.credentials.whatsapp_app_secret
    )
    bot2.installation.encrypted_credentials = credential_cipher().encrypt(
        _credentials_payload(credentials)
    )
    await db.commit()
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": bot.scope},
                            "messages": [
                                {
                                    "from": link.address,
                                    "id": "same-id",
                                    "type": "text",
                                    "text": {"body": "hello"},
                                    "timestamp": str(int(now().timestamp())),
                                }
                            ],
                        },
                    }
                    for link, bot in ((first, bot1), (second, bot2))
                ]
            }
        ],
    }
    raw = json.dumps(payload).encode()
    signature = (
        "sha256="
        + hmac.new(bot1.credentials.whatsapp_app_secret.encode(), raw, hashlib.sha256).hexdigest()
    )
    app = FastAPI()
    app.include_router(router)

    async def database():
        yield db

    app.dependency_overrides[get_db] = database
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="https://test"
    ) as client:
        response = await client.post(
            "/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": signature}
        )
        assert response.status_code == 200
        assert response.json()["accepted"] == 2
        explicit = await client.post(
            f"/webhooks/whatsapp/{bot1.installation_id}",
            content=raw,
            headers={"X-Hub-Signature-256": signature},
        )
        assert explicit.status_code == 403
