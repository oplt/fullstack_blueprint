from pathlib import Path

import pytest
from backend.modules.admin.analytics import sanitize_properties
from backend.modules.integrations.service import IntegrationSecretCipher, OutboundUrlPolicy
from backend.modules.integrations.storage import LocalStorageProvider
from backend.modules.integrations.webhook_jobs import sign_webhook_payload, verify_webhook_signature


def test_analytics_removes_sensitive_and_complex_values() -> None:
    assert sanitize_properties(
        {
            "plan": "pro",
            "count": 2,
            "prompt": "do not persist",
            "document_content": "do not persist",
            "nested": {"secret": "x"},
        }
    ) == {"plan": "pro", "count": 2}


def test_integration_secrets_are_reversible_but_not_plaintext() -> None:
    cipher = IntegrationSecretCipher("test-secret")
    encrypted = cipher.encrypt({"access_token": "never-log-this"})
    assert "never-log-this" not in encrypted
    assert cipher.decrypt(encrypted) == {"access_token": "never-log-this"}


@pytest.mark.asyncio
async def test_outbound_policy_rejects_private_ip() -> None:
    with pytest.raises(Exception, match="private"):
        await OutboundUrlPolicy.validate("https://127.0.0.1")


@pytest.mark.asyncio
async def test_local_storage_rejects_path_escape(tmp_path: Path) -> None:
    provider = LocalStorageProvider(str(tmp_path))
    with pytest.raises(ValueError):
        provider._path("../../outside")


def test_webhook_signature_is_versioned_and_replay_limited() -> None:
    body = '{"event":"created"}'
    signature = sign_webhook_payload("secret", {"event": "created"}, timestamp=100)
    assert verify_webhook_signature("secret", body, signature, 100, now=100)
    assert not verify_webhook_signature("secret", body, signature, 100, now=401)
