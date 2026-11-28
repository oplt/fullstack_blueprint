import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.cache import redis_client
from backend.core.config import settings
from backend.core.security import (
    generate_refresh_token,
    hash_password_async,
    hash_refresh_token,
    verify_password_async,
)
from backend.modules.identity.models import User
from backend.modules.identity.repository import IdentityRepository
from backend.modules.platform.platform_read_port import (
    PlatformReadPort,
    PlatformServiceReadPort,
)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def _queue_email(
    *,
    to: str,
    subject: str,
    html_body: str,
    text_body: str | None = None,
) -> None:
    # Keep job dispatch behind the bounded background-job boundary.
    from backend.modules.notifications.jobs import queue_email  # noqa: PLC0415 - avoids import cycle

    await queue_email(to=to, subject=subject, html_body=html_body, text_body=text_body)


class IdentityService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = IdentityRepository(db)
        self.platform: PlatformReadPort = PlatformServiceReadPort(db)

    async def _get_platform_app_name(self) -> str:
        return await self.platform.get_app_name()

    # ------------------------------------------------------------------ sign up / sign in

    async def sign_up(
        self,
        email: str,
        password: str,
        full_name: str | None,
        admin_invite_code: str | None = None,
    ) -> User | None:
        existing = await self.repo.get_user_by_email(email)
        if existing:
            return None

        invite_code = (admin_invite_code or "").strip()
        configured_invite_code = settings.ADMIN_SIGNUP_INVITE_CODE.strip()
        is_admin = False
        if invite_code:
            if not configured_invite_code or not secrets.compare_digest(
                invite_code, configured_invite_code
            ):
                raise HTTPException(status_code=403, detail="Invalid admin invite code")
            is_admin = True

        user = await self.repo.create_user(
            email=email,
            password_hash=await hash_password_async(password),
            full_name=full_name,
            is_admin=is_admin,
            is_verified=not settings.REQUIRE_EMAIL_VERIFICATION,
        )
        await self.db.commit()
        await self.db.refresh(user)

        if settings.REQUIRE_EMAIL_VERIFICATION:
            await self._send_verification_email(user)

        return user

    async def sign_in(self, email: str, password: str, mfa_code: str | None = None) -> dict:
        user = await self.repo.get_user_by_email(email)
        if not user or not await verify_password_async(password, user.password_hash):
            raise HTTPException(status_code=401, detail="Invalid credentials")

        if not user.is_active:
            raise HTTPException(status_code=403, detail="Account disabled")
        if settings.REQUIRE_EMAIL_VERIFICATION and not user.is_verified:
            raise HTTPException(status_code=403, detail="Verify your email before signing in")
        if user.mfa_enabled:
            try:
                from pyotp.totp import TOTP  # noqa: PLC0415 - MFA optional dependency
            except ImportError as exc:
                raise HTTPException(status_code=501, detail="MFA not available") from exc
            if (
                not mfa_code
                or not user.mfa_secret
                or not TOTP(user.mfa_secret).verify(mfa_code, valid_window=1)
            ):
                raise HTTPException(
                    status_code=401,
                    detail="Invalid multi-factor authentication code",
                )

        raw_refresh = generate_refresh_token()
        expires_at = datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
        session = await self.repo.create_refresh_session(
            user_id=user.id,
            token_hash=hash_refresh_token(raw_refresh),
            expires_at=expires_at,
        )
        await self.db.commit()

        return {
            "refresh_token": raw_refresh,
            "session_id": session.id,
            "user": user,
        }

    async def refresh(self, raw_refresh_token: str) -> dict:
        refresh_hash = hash_refresh_token(raw_refresh_token)
        session = await self.repo.get_refresh_session_by_hash(refresh_hash)

        if not session or session.is_revoked:
            raise HTTPException(status_code=401, detail="Invalid refresh token")
        if session.expires_at < datetime.now(UTC):
            raise HTTPException(status_code=401, detail="Refresh token expired")

        user = await self.repo.get_user_by_id(session.user_id)
        if not user or not user.is_active:
            raise HTTPException(status_code=401, detail="User not found or disabled")
        if settings.REQUIRE_EMAIL_VERIFICATION and not user.is_verified:
            raise HTTPException(status_code=403, detail="Verify your email before signing in")

        await self.repo.revoke_refresh_session(session)

        new_raw = generate_refresh_token()
        new_expires = datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
        session = await self.repo.create_refresh_session(
            user.id,
            hash_refresh_token(new_raw),
            new_expires,
        )
        await self.db.commit()

        return {
            "refresh_token": new_raw,
            "session_id": session.id,
            "user": user,
        }

    async def logout(self, raw_refresh_token: str) -> None:
        refresh_hash = hash_refresh_token(raw_refresh_token)
        session = await self.repo.get_refresh_session_by_hash(refresh_hash)
        if session:
            await self.repo.revoke_refresh_session(session)
            await self.db.commit()

    # ------------------------------------------------------------------ email verification

    async def _store_verification_token(self, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        key = f"verify:{_hash_token(token)}"
        await redis_client.setex(key, settings.VERIFICATION_TOKEN_TTL, user_id)
        return token

    async def verify_email(self, token: str) -> None:
        key = f"verify:{_hash_token(token)}"
        user_id = await redis_client.getdel(key)
        if not user_id:
            raise HTTPException(status_code=400, detail="Invalid or expired verification token")
        if isinstance(user_id, bytes):
            user_id = user_id.decode()

        user = await self.repo.get_user_by_id(user_id)
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        user.is_verified = True
        await self.db.commit()

    async def resend_verification(self, email: str) -> None:
        if not settings.REQUIRE_EMAIL_VERIFICATION:
            return
        user = await self.repo.get_user_by_email(email)
        if not user or user.is_verified:
            return
        await self._send_verification_email(user)

    async def _send_verification_email(self, user: User) -> None:
        token = await self._store_verification_token(user.id)
        verification_link = f"{settings.FRONTEND_URL}/verify-email#token={token}"
        app_name = await self._get_platform_app_name()
        subject, html_body, text_body = await self.platform.render_email_template(
            key="auth.verify_email",
            context={
                "app_name": app_name,
                "recipient_email": user.email,
                "action_url": verification_link,
            },
            fallback_subject="Verify your email address",
            fallback_html=(
                "<p>Thanks for signing up. Verify your email address:</p>"
                f'<p><a href="{verification_link}">{verification_link}</a></p>'
            ),
            fallback_text=f"Verify your email address: {verification_link}",
        )
        await _queue_email(
            to=user.email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
        )

    # ------------------------------------------------------------------ password reset

    async def forgot_password(self, email: str) -> None:
        user = await self.repo.get_user_by_email(email)
        if not user:
            return  # silent — don't leak whether address exists

        token = secrets.token_urlsafe(32)
        key = f"pwd_reset:{_hash_token(token)}"
        await redis_client.setex(key, settings.PASSWORD_RESET_TOKEN_TTL, user.id)

        reset_link = f"{settings.FRONTEND_URL}/reset-password#token={token}"
        app_name = await self._get_platform_app_name()
        subject, html_body, text_body = await self.platform.render_email_template(
            key="auth.reset_password",
            context={
                "app_name": app_name,
                "recipient_email": user.email,
                "action_url": reset_link,
            },
            fallback_subject="Reset your password",
            fallback_html=(
                "<p>We received a request to reset your password. Click the link below:</p>"
                f'<p><a href="{reset_link}">{reset_link}</a></p>'
                "<p>This link expires in 1 hour."
                " If you did not request this, ignore this email.</p>"
            ),
            fallback_text=(
                "We received a request to reset your password.\n"
                f"Reset link: {reset_link}\n"
                "This link expires in 1 hour. If you did not request this, ignore this email."
            ),
        )
        await _queue_email(
            to=user.email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
        )

    async def reset_password(self, token: str, new_password: str) -> None:
        key = f"pwd_reset:{_hash_token(token)}"
        user_id = await redis_client.getdel(key)
        if not user_id:
            raise HTTPException(status_code=400, detail="Invalid or expired reset token")
        if isinstance(user_id, bytes):
            user_id = user_id.decode()

        user = await self.repo.get_user_by_id(user_id)
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        user.password_hash = await hash_password_async(new_password)
        await self.repo.revoke_all_refresh_sessions_for_user(user.id)
        await self.db.commit()

    # ------------------------------------------------------------------ MFA (TOTP)

    async def mfa_enable(self, user: User) -> dict:
        try:
            import pyotp  # noqa: PLC0415 - MFA optional dependency
            from pyotp.totp import TOTP  # noqa: PLC0415 - MFA optional dependency
        except ImportError:
            raise HTTPException(
                status_code=501, detail="MFA not available (pyotp not installed)"
            ) from None

        secret = pyotp.random_base32()
        # Store temporarily until the user verifies with the first TOTP code
        key = f"mfa_pending:{user.id}"
        await redis_client.setex(key, 600, secret)  # 10 min to complete setup

        totp = TOTP(secret)
        uri = totp.provisioning_uri(
            name=user.email, issuer_name=await self._get_platform_app_name()
        )
        return {"secret": secret, "provisioning_uri": uri}

    async def mfa_verify_enable(self, user: User, code: str) -> None:
        try:
            from pyotp.totp import TOTP  # noqa: PLC0415 - MFA optional dependency
        except ImportError:
            raise HTTPException(status_code=501, detail="MFA not available") from None

        key = f"mfa_pending:{user.id}"
        secret = await redis_client.get(key)
        if not secret:
            raise HTTPException(status_code=400, detail="MFA setup session expired. Start again.")
        if isinstance(secret, bytes):
            secret = secret.decode()

        if not TOTP(secret).verify(code, valid_window=1):
            raise HTTPException(status_code=400, detail="Invalid TOTP code")

        user.mfa_secret = secret
        user.mfa_enabled = True
        await self.db.commit()
        await redis_client.delete(key)

    async def mfa_disable(self, user: User, code: str) -> None:
        try:
            from pyotp.totp import TOTP  # noqa: PLC0415 - MFA optional dependency
        except ImportError:
            raise HTTPException(status_code=501, detail="MFA not available") from None

        if not user.mfa_enabled or not user.mfa_secret:
            raise HTTPException(status_code=400, detail="MFA is not enabled")

        if not TOTP(user.mfa_secret).verify(code, valid_window=1):
            raise HTTPException(status_code=400, detail="Invalid TOTP code")

        user.mfa_enabled = False
        user.mfa_secret = None
        await self.db.commit()
