import base64
import hashlib
import json

import pytest
from cryptography.fernet import Fernet

from backend.modules.integrations.service import IntegrationSecretCipher


def test_new_ciphertext_is_versioned_and_previous_keys_remain_readable():
    previous = IntegrationSecretCipher("old-test-key")
    current = IntegrationSecretCipher("new-test-key", previous_secrets=["old-test-key"])
    value = previous.encrypt({"token": "private"})
    envelope = json.loads(value)
    assert envelope["encryption_version"] == 1
    assert "key_id" in envelope
    assert current.decrypt(value) == {"token": "private"}


def test_legacy_ciphertext_is_preserved_and_readable():
    key = "legacy-test-key"
    fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))
    legacy = fernet.encrypt(b'{"token":"private"}').decode()
    cipher = IntegrationSecretCipher("new-test-key", previous_secrets=[key])
    assert cipher.decrypt(legacy) == {"token": "private"}
    assert "private" not in legacy


def test_unknown_envelope_key_is_not_silently_reinterpreted():
    cipher = IntegrationSecretCipher("test-key")
    envelope = json.loads(cipher.encrypt({"token": "private"}))
    envelope["key_id"] = "unknown"
    with pytest.raises(ValueError, match="credentials"):
        cipher.decrypt(json.dumps(envelope))
