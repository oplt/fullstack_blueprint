"""Mem0 2.2.1 SDK adapters. All writes are additive and non-inferring."""

import asyncio
import inspect
import logging
from typing import Any

import httpx

from backend.core.processing_policy import endpoint_is_local
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.provider_config import oss_mem0_config
from backend.modules.memory.provider_contract import (
    MemoryProviderUnavailableError,
    ProviderCapabilities,
    _parse_memory_item,
    search_results,
    write_result,
)

# The pinned SDK logs full memory content at DEBUG. Application telemetry and
# normalized provider errors own diagnostics; never forward SDK payload logs.
_sdk_logger = logging.getLogger("mem0")
_sdk_logger.addHandler(logging.NullHandler())
_sdk_logger.propagate = False


def _hosted_client(config, http, ping):
    from mem0 import AsyncMemoryClient  # noqa: PLC0415 - optional SDK

    class ValidatedClient(AsyncMemoryClient):
        def _validate_api_key(self):
            # The pinned SDK otherwise performs an unbounded synchronous requests.get
            # in its async client's constructor. Our async ping already validated it.
            self.org_id, self.project_id = ping.get("org_id"), ping.get("project_id")
            return ping.get("user_email")

    return ValidatedClient(
        api_key=config.mem0_api_key, host=config.mem0_base_url or None, client=http
    )


class HostedMem0Adapter:
    def __init__(self, client, http, config):
        self._client, self._http = client, http
        self.capabilities = ProviderCapabilities(
            True, config.mem0_mode == "hosted" and not config.mem0_base_url
        )

    @classmethod
    async def create(cls, config: MemoryConfig):
        base = config.mem0_base_url or "https://api.mem0.ai"
        http = httpx.AsyncClient(
            base_url=base,
            headers={"Authorization": f"Token {config.mem0_api_key}"},
            timeout=config.provider_timeout_seconds,
            follow_redirects=False,
            trust_env=not endpoint_is_local(base),
        )
        try:
            response = await http.get("/v1/ping/")
            response.raise_for_status()
            ping = response.json()
            if not isinstance(ping, dict):
                raise MemoryProviderUnavailableError("invalid_response")
            for field, expected in (
                ("org_id", config.mem0_org_id),
                ("project_id", config.mem0_project_id),
            ):
                if expected and ping.get(field) != expected:
                    raise MemoryProviderUnavailableError("configuration")
            client = await asyncio.to_thread(_hosted_client, config, http, ping)
            return cls(client, http, config)
        except BaseException:
            await http.aclose()
            raise

    @property
    def available(self) -> bool:
        return not self._http.is_closed

    async def add(self, *, content: str, filters: dict, metadata: dict) -> dict:
        result = await self._client.add(
            [{"role": "user", "content": content}],
            **{
                key: filters[key]
                for key in ("user_id", "agent_id", "run_id", "app_id")
                if key in filters
            },
            metadata={**metadata, **filters},
            infer=False,
        )
        return write_result(result)

    async def search(self, *, query: str, filters: dict, top_k: int):
        result = await self._client.search(query, filters=filters, top_k=top_k)
        return search_results(result, bounded_relevance=self.capabilities.bounded_relevance)

    async def get(self, memory_id: str):
        result = await self._client.get(memory_id)
        item = _parse_memory_item(result) if isinstance(result, dict) else None
        if item is None or item.id != memory_id:
            raise MemoryProviderUnavailableError("invalid_response")
        return item

    async def get_all(self, *, filters: dict, top_k: int):
        items, page = [], 1
        while len(items) < top_k:
            result = await self._client.get_all(
                filters=filters, page=page, page_size=min(100, top_k - len(items))
            )
            records = search_results(result)
            items.extend(records[: top_k - len(items)])
            if not result.get("next"):
                break
            if not records:
                raise MemoryProviderUnavailableError("invalid_response")
            page += 1
        return items

    async def delete(self, memory_id: str) -> None:
        await self._client.delete(memory_id)

    async def aclose(self) -> None:
        await self._http.aclose()


class OssMem0Adapter:
    capabilities = ProviderCapabilities(False, True)

    def __init__(self, config: MemoryConfig):
        from mem0 import AsyncMemory  # noqa: PLC0415 - optional SDK

        self._client = AsyncMemory.from_config(oss_mem0_config(config))

    @property
    def available(self) -> bool:
        return True

    async def add(self, *, content: str, filters: dict, metadata: dict) -> dict:
        result = await self._client.add(
            [{"role": "user", "content": content}],
            **{key: filters[key] for key in ("user_id", "agent_id", "run_id") if key in filters},
            metadata={**metadata, **filters},
            infer=False,
        )
        return write_result(result)

    async def search(self, *, query: str, filters: dict, top_k: int):
        return search_results(
            await self._client.search(query, filters=filters, top_k=top_k), bounded_relevance=True
        )

    async def get(self, memory_id: str):
        result = await self._client.get(memory_id)
        if result is None:
            return None
        item = _parse_memory_item(result) if isinstance(result, dict) else None
        if item is None or item.id != memory_id:
            raise MemoryProviderUnavailableError("invalid_response")
        return item

    async def get_all(self, *, filters: dict, top_k: int):
        return search_results(await self._client.get_all(filters=filters, top_k=top_k))[:top_k]

    async def delete(self, memory_id: str) -> None:
        # The pinned OSS SDK signals a missing ID with ValueError. Resolve absence
        # first, rather than treating an arbitrary ValueError as successful deletion.
        if await self._client.get(memory_id) is not None:
            await self._client.delete(memory_id)

    async def aclose(self) -> None:
        resources: list[Any] = [self._client]
        for name in ("vector_store", "embedding_model", "llm", "_telemetry_vector_store"):
            resource = getattr(self._client, name, None)
            client = getattr(resource, "client", resource)
            if not hasattr(client, "close") and not hasattr(client, "aclose"):
                client = getattr(client, "_client", None)
            resources.append(client)
        seen, errors = set(), []
        for resource in resources:
            if resource is None or id(resource) in seen:
                continue
            seen.add(id(resource))
            close = getattr(resource, "aclose", None) or getattr(resource, "close", None)
            if close:
                try:
                    if inspect.iscoroutinefunction(close):
                        await close()
                    else:
                        await asyncio.to_thread(close)
                except Exception as error:
                    errors.append(type(error).__name__)
        if errors:
            raise MemoryProviderUnavailableError("close_failed")
