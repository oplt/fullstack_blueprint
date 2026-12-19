"""Anthropic provider adapter."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from http import HTTPStatus
from typing import Any, cast

from backend.core.config import settings
from backend.modules.ai.contracts import (
    AiAudioPart,
    AiCapability,
    AiImagePart,
    AiMessageRole,
    AiProviderRequest,
    AiProviderResponse,
    AiRunCompletedEvent,
    AiRunStartedEvent,
    AiStreamEvent,
    AiTextDeltaEvent,
    AiTextPart,
    AiToolCall,
    AiUsage,
)
from backend.modules.ai.errors import AiErrorKind, AiProviderError, classify_http_status
from backend.modules.ai.providers.common import (
    HttpAiProvider,
    _enforce_tool_call_limit,
    _parse_json_output,
)
from backend.modules.ai.providers.local import LocalHeuristicProvider
from backend.modules.ai.reliability import provider_stream_guard


def _anthropic_content(content: Any) -> Any:
    if not isinstance(content, list):
        return content
    parts: list[dict[str, Any]] = []
    for part in cast(list[AiTextPart | AiImagePart | AiAudioPart], content):
        if isinstance(part, AiTextPart):
            parts.append({"type": "text", "text": part.text})
        elif isinstance(part, AiImagePart) and part.data_base64:
            parts.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": part.media_type,
                        "data": part.data_base64,
                    },
                }
            )
        elif isinstance(part, AiImagePart) and part.url:
            parts.append({"type": "text", "text": f"Image URL: {part.url}"})
        else:
            raise AiProviderError(
                "Anthropic adapter does not support this media part",
                kind=AiErrorKind.INVALID_REQUEST,
                provider_key="anthropic",
            )
    return parts


def _anthropic_messages(messages) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for message in messages:
        if message.role == AiMessageRole.SYSTEM:
            continue
        if message.role == AiMessageRole.TOOL:
            block = {
                "type": "tool_result",
                "tool_use_id": message.tool_call_id or "",
                "content": message.content
                if isinstance(message.content, str)
                else json.dumps(message.content),
            }
            if converted and converted[-1]["role"] == "user":
                previous = converted[-1]["content"]
                converted[-1]["content"] = [
                    *(
                        [{"type": "text", "text": previous}]
                        if isinstance(previous, str)
                        else previous
                    ),
                    block,
                ]
            else:
                converted.append({"role": "user", "content": [block]})
            continue
        content = _anthropic_content(message.content)
        if message.role == AiMessageRole.ASSISTANT and message.tool_calls:
            blocks = (
                content
                if isinstance(content, list)
                else ([{"type": "text", "text": content}] if content else [])
            )
            blocks.extend(
                {
                    "type": "tool_use",
                    "id": call.id,
                    "name": call.name,
                    "input": call.arguments,
                }
                for call in message.tool_calls
            )
            content = blocks
        role = message.role.value
        if converted and converted[-1]["role"] == role:
            previous = converted[-1]["content"]
            previous_blocks = (
                previous if isinstance(previous, list) else [{"type": "text", "text": previous}]
            )
            new_blocks = (
                content if isinstance(content, list) else [{"type": "text", "text": content}]
            )
            converted[-1]["content"] = [*previous_blocks, *new_blocks]
        else:
            converted.append({"role": role, "content": content})
    return converted


class AnthropicProvider(HttpAiProvider):
    key = "anthropic"
    capabilities = frozenset(
        {
            AiCapability.TEXT,
            AiCapability.STRUCTURED_OUTPUT,
            AiCapability.STREAMING,
            AiCapability.TOOL_CALLING,
            AiCapability.MULTIMODAL,
            AiCapability.REASONING,
        }
    )

    def __init__(self) -> None:
        super().__init__(
            base_url=settings.ANTHROPIC_BASE_URL, api_key=settings.ANTHROPIC_API_KEY, key=self.key
        )

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}

    async def generate_contract(self, request: AiProviderRequest) -> AiProviderResponse:
        payload: dict[str, Any] = {
            "model": request.model,
            "system": request.system_prompt,
            "temperature": request.temperature,
            "max_tokens": request.max_output_tokens or settings.AI_MAX_OUTPUT_TOKENS,
            "messages": _anthropic_messages(request.messages),
        }
        if request.tools:
            payload["tools"] = [
                {
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": tool.parameters,
                }
                for tool in request.tools
            ]
        data = await self._post_json("/messages", request, payload)
        output_text = "\n".join(
            block.get("text", "")
            for block in data.get("content", [])
            if block.get("type") == "text"
        )
        usage = data.get("usage", {})
        tool_calls = _enforce_tool_call_limit(
            [
                AiToolCall(
                    id=block.get("id", ""),
                    name=block.get("name", ""),
                    arguments=block.get("input", {}),
                )
                for block in data.get("content", [])
                if block.get("type") == "tool_use"
            ],
            provider_key=self.key,
        )
        if not output_text and not tool_calls:
            raise AiProviderError(
                "anthropic returned no final answer content",
                kind=AiErrorKind.PROVIDER,
                provider_key=self.key,
                retryable=False,
            )
        return AiProviderResponse(
            provider_key=self.key,
            model=request.model,
            output_text=output_text,
            output_json=_parse_json_output(output_text, request.response_format),
            tool_calls=tool_calls,
            usage=AiUsage(
                input_tokens=int(usage.get("input_tokens", 0)),
                output_tokens=int(usage.get("output_tokens", 0)),
            ),
            provider_request_id=data.get("id"),
            finish_reason=data.get("stop_reason"),
        )

    async def discover_models(self) -> list[str]:
        return [settings.ANTHROPIC_DEFAULT_MODEL]

    async def embed_texts(
        self,
        texts: list[str],
        model: str | None = None,  # noqa: ARG002 - protocol; model unused here
    ) -> list[list[float]]:
        if settings.AI_EMBEDDING_PROVIDER == "local":
            return await LocalHeuristicProvider().embed_texts(texts)
        raise AiProviderError(
            "Anthropic embeddings are not configured",
            kind=AiErrorKind.CONFIGURATION,
            provider_key=self.key,
        )

    async def stream_contract(  # noqa: C901, PLR0912, PLR0915 - explicit SSE state machine
        self, request: AiProviderRequest
    ) -> AsyncIterator[AiStreamEvent]:
        if not self.api_key:
            raise AiProviderError(
                "anthropic API key is not configured",
                kind=AiErrorKind.CONFIGURATION,
                provider_key=self.key,
            )
        run_id = request.metadata.get("run_id", request.provider_request_id)
        yield AiRunStartedEvent(
            run_id=run_id, sequence=0, provider_key=self.key, model=request.model
        )
        payload = {
            "model": request.model,
            "system": request.system_prompt,
            "max_tokens": request.max_output_tokens or settings.AI_MAX_OUTPUT_TOKENS,
            "messages": _anthropic_messages(request.messages),
            "stream": True,
        }
        sequence = 1
        output_parts: list[str] = []
        input_tokens = 0
        output_tokens = 0
        finish_reason: str | None = None
        provider_request_id: str | None = None
        terminal_received = False
        async with (
            provider_stream_guard(provider_key=self.key, model=request.model) as mark_first_token,
            self._client().stream(
                "POST", "/messages", headers=self._headers(), json=payload
            ) as response,
        ):
            if response.status_code >= HTTPStatus.BAD_REQUEST:
                kind, retryable = classify_http_status(response.status_code)
                raise AiProviderError(
                    "anthropic streaming request failed",
                    kind=kind,
                    provider_key=self.key,
                    status_code=response.status_code,
                    retryable=retryable,
                )
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if not raw:
                    continue
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise AiProviderError(
                        "anthropic stream returned malformed JSON",
                        kind=AiErrorKind.PROVIDER,
                        provider_key=self.key,
                        retryable=False,
                    ) from exc
                event_type = str(data.get("type") or "")
                if event_type == "error":
                    error = data.get("error") or {}
                    raise AiProviderError(
                        f"anthropic stream failed: {error.get('message', 'provider error')}",
                        kind=AiErrorKind.PROVIDER,
                        provider_key=self.key,
                        retryable=False,
                    )
                if event_type == "message_start":
                    message = data.get("message") or {}
                    usage = message.get("usage") or {}
                    input_tokens = int(usage.get("input_tokens", 0) or 0)
                    provider_request_id = message.get("id") or provider_request_id
                elif event_type == "content_block_delta":
                    delta = data.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        text = str(delta["text"])
                        output_parts.append(text)
                        mark_first_token()
                        yield AiTextDeltaEvent(run_id=run_id, sequence=sequence, delta=text)
                        sequence += 1
                elif event_type == "message_delta":
                    delta = data.get("delta") or {}
                    finish_reason = delta.get("stop_reason") or finish_reason
                    usage = data.get("usage") or {}
                    output_tokens = int(usage.get("output_tokens", output_tokens) or 0)
                elif event_type == "message_stop":
                    terminal_received = True
                    break
        if not terminal_received:
            raise AiProviderError(
                "anthropic stream ended before message_stop",
                kind=AiErrorKind.PROVIDER,
                provider_key=self.key,
                retryable=False,
            )
        output_text = "".join(output_parts)
        if not output_text:
            raise AiProviderError(
                "anthropic stream returned no final content",
                kind=AiErrorKind.PROVIDER,
                provider_key=self.key,
                retryable=False,
            )
        yield AiRunCompletedEvent(
            run_id=run_id,
            sequence=sequence,
            response=AiProviderResponse(
                provider_key=self.key,
                model=request.model,
                output_text=output_text,
                usage=AiUsage(input_tokens=input_tokens, output_tokens=output_tokens),
                provider_request_id=provider_request_id,
                finish_reason=finish_reason,
            ),
        )
