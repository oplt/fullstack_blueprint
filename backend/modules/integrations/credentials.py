"""Versioned integration encryption with explicit, bounded legacy-key compatibility."""

import base64
import hashlib
import json
from collections.abc import Sequence
from typing import Literal

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from backend.core.config import settings

MIN_KEY_LENGTH = 32
MAX_PREVIOUS_KEYS = 8


class EncryptedCredentialEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key_id: str
    encryption_version: Literal[1] = 1
    ciphertext: str


def previous_keys() -> list[str]:
    try:
        values = json.loads(settings.INTEGRATION_CREDENTIAL_PREVIOUS_KEYS_JSON.get_secret_value())
        if not isinstance(values, list) or len(values) > MAX_PREVIOUS_KEYS:
            raise ValueError
        if any(not isinstance(key, str) or len(key) < MIN_KEY_LENGTH for key in values):
            raise ValueError
        return values
    except (ValueError, TypeError):
        raise HTTPException(503, "Integration key configuration is invalid") from None


class IntegrationSecretCipher:
    def __init__(self, secret: str | None = None, *, previous_secrets: Sequence[str] = ()) -> None:
        configured = settings.INTEGRATION_CREDENTIAL_KEY.get_secret_value()
        active = secret or configured or settings.JWT_SECRET
        legacy = (
            []
            if secret
            else [settings.JWT_SECRET, settings.AI_MCP_CREDENTIAL_KEY.get_secret_value()]
        )
        candidates = [active, *previous_secrets, *(previous_keys() if not secret else []), *legacy]
        self._ciphers = {}
        for value in candidates:
            if value:
                raw = hashlib.sha256(value.encode()).digest()
                self._ciphers[raw.hex()[:16]] = Fernet(base64.urlsafe_b64encode(raw))
        self.key_id = hashlib.sha256(active.encode()).hexdigest()[:16]

    def encrypt(self, credentials: dict[str, str]) -> str:
        ciphertext = (
            self._ciphers[self.key_id]
            .encrypt(json.dumps(credentials, sort_keys=True).encode())
            .decode()
        )
        return EncryptedCredentialEnvelope(
            key_id=self.key_id, ciphertext=ciphertext
        ).model_dump_json()

    def uses_active_key(self, ciphertext: str) -> bool:
        return (
            ciphertext.startswith("{")
            and EncryptedCredentialEnvelope.model_validate_json(ciphertext).key_id == self.key_id
        )

    def decrypt(self, ciphertext: str) -> dict[str, str]:
        try:
            if ciphertext.startswith("{"):
                envelope = EncryptedCredentialEnvelope.model_validate_json(ciphertext)
                clear = self._ciphers[envelope.key_id].decrypt(envelope.ciphertext.encode())
            else:
                clear = self._decrypt_legacy(ciphertext)
            value = json.loads(clear)
            if not isinstance(value, dict):
                raise ValueError
            return value
        except (ValueError, KeyError, TypeError, InvalidToken):
            raise ValueError("Integration credentials cannot be decrypted") from None

    def _decrypt_legacy(self, ciphertext: str) -> bytes:
        for cipher in self._ciphers.values():
            try:
                return cipher.decrypt(ciphertext.encode())
            except InvalidToken:
                continue
        raise InvalidToken


def mcp_credential_cipher() -> IntegrationSecretCipher:
    key = (
        settings.INTEGRATION_CREDENTIAL_KEY.get_secret_value()
        or settings.AI_MCP_CREDENTIAL_KEY.get_secret_value()
    )
    if len(key) < MIN_KEY_LENGTH:
        raise HTTPException(503, "MCP credential encryption is not configured")
    legacy = [
        settings.JWT_SECRET,
        settings.AI_MCP_CREDENTIAL_KEY.get_secret_value(),
        *previous_keys(),
    ]
    return IntegrationSecretCipher(key, previous_secrets=legacy)
