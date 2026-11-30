import pytest_asyncio
from backend.core.config import settings
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import async_sessionmaker


@pytest_asyncio.fixture
async def messaging_db(migrated_db, monkeypatch):
    _, db = migrated_db
    db.sync_session.expire_on_commit = False
    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "MESSAGING_WHATSAPP_ENABLED", True)
    monkeypatch.setattr(settings, "PROCESSING_POLICY", "cloud_allowed")
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", False)
    monkeypatch.setattr(settings, "MESSAGING_CREDENTIAL_KEY", SecretStr("x" * 48))
    yield db, async_sessionmaker(db.bind, expire_on_commit=False)
