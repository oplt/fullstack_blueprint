import secrets

from backend.modules.identity.models import User
from backend.modules.messaging.installations import (
    ResolvedInstallation,
    _credentials_payload,
    credential_cipher,
)
from backend.modules.messaging.models import MessagingInstallation, MessagingLink, now
from backend.modules.messaging.providers import ProviderCredentials


async def seed_account(db, suffix="1", provider="telegram"):
    credentials = ProviderCredentials(
        telegram_token=f"10000{suffix}:" + "x" * 32,
        telegram_webhook_secret="secret-" + suffix * 12,
        whatsapp_token=secrets.token_urlsafe(24),
        whatsapp_app_secret=secrets.token_urlsafe(24),
        whatsapp_phone_id="10000" + suffix,
        whatsapp_verify_token=secrets.token_urlsafe(24),
        whatsapp_graph_version="v25.0",
    )
    user = User(id="user" + suffix, email=f"user{suffix}@example.test", password_hash="disabled")  # noqa: S106
    db.add(user)
    installation = MessagingInstallation(
        id="installation" + suffix,
        provider=provider,
        status="active",
        generation=1,
        account_scope="10000" + suffix,
        remote_account_id="10000" + suffix,
        encrypted_credentials=credential_cipher().encrypt(_credentials_payload(credentials)),
    )
    db.add(installation)
    await db.flush()
    link = MessagingLink(
        id="link" + suffix,
        user_id=user.id,
        provider=provider,
        installation_id=installation.id,
        installation_scope=installation.account_scope,
        address="3247000000" + suffix,
        status="active",
        generation=1,
        binding_epoch=0,
        last_inbound_at=now(),
    )
    db.add(link)
    await db.commit()
    return link, ResolvedInstallation(provider, installation, credentials, "", "")
