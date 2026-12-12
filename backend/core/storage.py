import asyncio
import logging
from functools import cached_property
from typing import IO, Any

from backend.core.config import settings

logger = logging.getLogger(__name__)


class StorageNotConfiguredError(RuntimeError):
    pass


class ObjectStorageError(RuntimeError):
    pass


def _storage_error_code(exc: BaseException) -> str:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        error = response.get("Error")
        code = error.get("Code") if isinstance(error, dict) else None
        if code:
            sanitized = "".join(
                character
                for character in str(code).lower()
                if character.isalnum() or character == "-"
            )[:40]
            if sanitized:
                return sanitized
    return "unavailable"


AVATAR_CACHE_CONTROL = "public, max-age=31536000, immutable"
PRIVATE_UPLOAD_CACHE_CONTROL = "private, max-age=3600"


class ObjectStorage:
    @property
    def is_configured(self) -> bool:
        return bool(settings.STORAGE_BUCKET)

    @cached_property
    def _client(self) -> Any:
        try:
            import boto3  # noqa: PLC0415 - optional storage extra
            from botocore.client import Config  # noqa: PLC0415 - optional storage extra
        except ImportError as exc:
            raise ObjectStorageError(
                "Object storage dependencies are not installed. "
                "Run `uv sync --extra storage` in `backend/`."
            ) from exc

        session = boto3.Session()
        return session.client(
            "s3",
            region_name=settings.STORAGE_REGION,
            endpoint_url=settings.STORAGE_ENDPOINT_URL or None,
            aws_access_key_id=settings.STORAGE_ACCESS_KEY or None,
            aws_secret_access_key=settings.STORAGE_SECRET_KEY or None,
            use_ssl=settings.STORAGE_USE_SSL,
            config=Config(
                signature_version="s3v4",
                connect_timeout=2,
                read_timeout=2,
                retries={"max_attempts": 1, "mode": "standard"},
                s3={"addressing_style": "path" if settings.STORAGE_FORCE_PATH_STYLE else "auto"},
            ),
        )

    async def ensure_bucket(self) -> None:
        if not self.is_configured:
            return

        def _ensure_bucket() -> None:
            from botocore.exceptions import ClientError  # noqa: PLC0415 - optional storage extra

            try:
                self._client.head_bucket(Bucket=settings.STORAGE_BUCKET)
                return
            except ClientError as exc:
                code = str(exc.response.get("Error", {}).get("Code", ""))
                if code not in {"404", "NoSuchBucket", "NotFound"}:
                    raise ObjectStorageError(f"Storage bucket verification failed: {code}") from exc
                if not settings.STORAGE_AUTO_CREATE_BUCKET:
                    raise ObjectStorageError("Configured storage bucket does not exist") from exc
            create_kwargs: dict[str, Any] = {"Bucket": settings.STORAGE_BUCKET}
            if settings.STORAGE_REGION != "us-east-1":
                create_kwargs["CreateBucketConfiguration"] = {
                    "LocationConstraint": settings.STORAGE_REGION
                }
            self._client.create_bucket(**create_kwargs)

        await asyncio.to_thread(_ensure_bucket)

    async def check_connection(self) -> bool:
        return await self.check_connection_status() == "ready"

    async def check_connection_status(self) -> str:
        """Return a safe operational status without exposing provider details."""

        if not self.is_configured:
            return "not-configured"
        try:
            await asyncio.to_thread(self._client.head_bucket, Bucket=settings.STORAGE_BUCKET)
            return "ready"
        except Exception as exc:
            code = _storage_error_code(exc)
            reason = {
                "accessdenied": "forbidden",
                "forbidden": "forbidden",
                "403": "forbidden",
                "401": "authentication-failed",
                "invalidaccesskeyid": "authentication-failed",
                "signaturedoesnotmatch": "authentication-failed",
                "nosuchbucket": "bucket-missing",
                "404": "bucket-missing",
                "notfound": "bucket-missing",
            }.get(code, "unavailable")
            logger.warning(
                "Object storage health check failed reason=%s error_type=%s provider_code=%s",
                reason,
                type(exc).__name__,
                code,
            )
            return reason

    async def upload_bytes(
        self,
        *,
        object_key: str,
        body: bytes,
        content_type: str,
        cache_control: str = AVATAR_CACHE_CONTROL,
    ) -> str:
        if not self.is_configured:
            raise StorageNotConfiguredError(
                "Object storage is not configured. Set STORAGE_BUCKET and storage credentials."
            )

        def _upload() -> None:
            put_kwargs: dict[str, Any] = {
                "Bucket": settings.STORAGE_BUCKET,
                "Key": object_key,
                "Body": body,
                "ContentType": content_type,
            }
            if cache_control:
                put_kwargs["CacheControl"] = cache_control
            self._client.put_object(**put_kwargs)

        try:
            await asyncio.to_thread(_upload)
        except Exception as exc:
            raise ObjectStorageError("Failed to upload object to storage") from exc

        return self.public_url_for(object_key)

    async def upload_fileobj(
        self,
        *,
        object_key: str,
        fileobj: IO[bytes],
        content_type: str,
        cache_control: str = AVATAR_CACHE_CONTROL,
    ) -> str:
        """Stream ``fileobj`` to object storage (multipart when boto3 deems it useful)."""
        if not self.is_configured:
            raise StorageNotConfiguredError(
                "Object storage is not configured. Set STORAGE_BUCKET and storage credentials."
            )

        def _upload() -> None:
            extra_args: dict[str, Any] = {"ContentType": content_type}
            if cache_control:
                extra_args["CacheControl"] = cache_control
            self._client.upload_fileobj(
                fileobj,
                settings.STORAGE_BUCKET,
                object_key,
                ExtraArgs=extra_args,
            )

        try:
            await asyncio.to_thread(_upload)
        except Exception as exc:
            raise ObjectStorageError("Failed to upload object to storage") from exc

        return self.public_url_for(object_key)

    async def download_bytes(self, object_key: str) -> bytes:
        if not self.is_configured:
            raise StorageNotConfiguredError(
                "Object storage is not configured. Set STORAGE_BUCKET and storage credentials."
            )

        def _download() -> bytes:
            response = self._client.get_object(Bucket=settings.STORAGE_BUCKET, Key=object_key)
            return response["Body"].read()

        try:
            return await asyncio.to_thread(_download)
        except Exception as exc:
            raise ObjectStorageError(f"Failed to download object {object_key}") from exc

    async def presigned_download_url(self, object_key: str, *, expires_in: int = 300) -> str:
        if not self.is_configured:
            raise StorageNotConfiguredError(
                "Object storage is not configured. Set STORAGE_BUCKET and storage credentials."
            )

        def _presign() -> str:
            return self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": settings.STORAGE_BUCKET, "Key": object_key},
                ExpiresIn=expires_in,
            )

        try:
            return await asyncio.to_thread(_presign)
        except Exception as exc:
            raise ObjectStorageError("Failed to authorize object download") from exc

    async def presigned_upload_url(
        self, object_key: str, *, content_type: str, expires_in: int = 300
    ) -> str:
        if not self.is_configured:
            raise StorageNotConfiguredError(
                "Object storage is not configured. Set STORAGE_BUCKET and storage credentials."
            )

        def _presign() -> str:
            return self._client.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": settings.STORAGE_BUCKET,
                    "Key": object_key,
                    "ContentType": content_type,
                },
                ExpiresIn=expires_in,
            )

        try:
            return await asyncio.to_thread(_presign)
        except Exception as exc:
            raise ObjectStorageError("Failed to authorize object upload") from exc

    def download_bytes_sync(self, object_key: str, *, bucket: str | None = None) -> bytes:
        if not self.is_configured and not bucket:
            raise StorageNotConfiguredError(
                "Object storage is not configured. Set STORAGE_BUCKET and storage credentials."
            )
        response = self._client.get_object(Bucket=bucket or settings.STORAGE_BUCKET, Key=object_key)
        return response["Body"].read()

    def upload_bytes_sync(
        self,
        *,
        object_key: str,
        body: bytes,
        content_type: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
    ) -> None:
        if not self.is_configured:
            raise StorageNotConfiguredError(
                "Object storage is not configured. Set STORAGE_BUCKET and storage credentials."
            )
        put_kwargs: dict[str, Any] = {
            "Bucket": settings.STORAGE_BUCKET,
            "Key": object_key,
            "Body": body,
            "ContentType": content_type,
        }
        if metadata:
            put_kwargs["Metadata"] = metadata
        self._client.put_object(**put_kwargs)

    async def download_to_file(self, object_key: str, path: str) -> None:
        if not self.is_configured:
            raise StorageNotConfiguredError(
                "Object storage is not configured. Set STORAGE_BUCKET and storage credentials."
            )

        def _download() -> None:
            with open(path, "wb") as handle:
                self._client.download_fileobj(settings.STORAGE_BUCKET, object_key, handle)

        try:
            await asyncio.to_thread(_download)
        except Exception as exc:
            raise ObjectStorageError("Object download failed") from exc

    async def upload_from_file(
        self,
        *,
        object_key: str,
        path: str,
        content_type: str,
        cache_control: str = PRIVATE_UPLOAD_CACHE_CONTROL,
    ) -> str:
        if not self.is_configured:
            raise StorageNotConfiguredError(
                "Object storage is not configured. Set STORAGE_BUCKET and storage credentials."
            )

        def _upload() -> None:
            with open(path, "rb") as handle:
                self._client.upload_fileobj(
                    handle,
                    settings.STORAGE_BUCKET,
                    object_key,
                    ExtraArgs={"ContentType": content_type, "CacheControl": cache_control},
                )

        try:
            await asyncio.to_thread(_upload)
        except Exception as exc:
            raise ObjectStorageError("Object upload failed") from exc
        return object_key

    def list_object_keys_sync(self, prefix: str) -> list[str]:
        if not self.is_configured:
            raise StorageNotConfiguredError(
                "Object storage is not configured. Set STORAGE_BUCKET and storage credentials."
            )
        paginator = self._client.get_paginator("list_objects_v2")
        keys: list[str] = []
        for page in paginator.paginate(Bucket=settings.STORAGE_BUCKET, Prefix=prefix):
            for item in page.get("Contents", []):
                key = item.get("Key")
                if key:
                    keys.append(str(key))
        return keys

    def delete_object_sync(self, object_key: str, *, bucket: str | None = None) -> None:
        if not self.is_configured and not bucket:
            return
        self._client.delete_object(Bucket=bucket or settings.STORAGE_BUCKET, Key=object_key)

    async def delete_object_or_raise(self, object_key: str) -> None:
        if not object_key:
            raise StorageNotConfiguredError("Object key is required")
        if not self.is_configured:
            raise StorageNotConfiguredError("Object storage is not configured")

        def _delete() -> None:
            self._client.delete_object(Bucket=settings.STORAGE_BUCKET, Key=object_key)

        try:
            await asyncio.to_thread(_delete)
        except Exception as exc:
            raise ObjectStorageError("Object deletion failed") from exc

    async def delete_object(self, object_key: str | None) -> None:
        if not self.is_configured or not object_key:
            return

        def _delete() -> None:
            self._client.delete_object(Bucket=settings.STORAGE_BUCKET, Key=object_key)

        try:
            await asyncio.to_thread(_delete)
        except Exception as exc:
            logger.warning("storage_delete_failed error_type=%s", type(exc).__name__)

    def public_url_for(self, object_key: str) -> str:
        if settings.STORAGE_PUBLIC_BASE_URL:
            return f"{settings.STORAGE_PUBLIC_BASE_URL.rstrip('/')}/{object_key}"

        if settings.STORAGE_ENDPOINT_URL:
            base = settings.STORAGE_ENDPOINT_URL.rstrip("/")
            return f"{base}/{settings.STORAGE_BUCKET}/{object_key}"

        if settings.STORAGE_REGION == "us-east-1":
            return f"https://{settings.STORAGE_BUCKET}.s3.amazonaws.com/{object_key}"

        return (
            f"https://{settings.STORAGE_BUCKET}.s3.{settings.STORAGE_REGION}.amazonaws.com/"
            f"{object_key}"
        )


object_storage = ObjectStorage()
