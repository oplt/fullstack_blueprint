"""OpenAI compatible provider adapters."""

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
    validate_embedding_response,
)
from backend.modules.ai.reliability import provider_stream_guard

_RAG_STRUCTURED_CONTRACT_MARKER = "NON-OVERRIDABLE OUTPUT CONTRACT"
_RAG_STRUCTURED_RESPONSE_SCHEMA = {
    "name": "rag_structured_answer",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "claims": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "text": {"type": "string", "minLength": 1},
                        "chunk_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    },
                    "required": ["text", "chunk_ids"],
                },
            },
            "no_evidence": {"type": "boolean"},
            "insufficient_evidence_reason": {"type": ["string", "null"]},
        },
        "required": ["claims", "no_evidence", "insufficient_evidence_reason"],
    },
}


def _openai_response_format(request: AiProviderRequest) -> dict[str, object]:
    if request.response_format != "json":
        return {"type": "text"}
    if _RAG_STRUCTURED_CONTRACT_MARKER in request.system_prompt:
        return {"type": "json_schema", "json_schema": _RAG_STRUCTURED_RESPONSE_SCHEMA}
    return {"type": "json_object"}


def _openai_messages(request: AiProviderRequest) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for message in request.messages:
        content: Any = message.content
        if isinstance(content, list):
            content = []
            for part in cast(list[AiTextPart | AiImagePart | AiAudioPart], message.content):
                if isinstance(part, AiTextPart):
                    content.append({"type": "text", "text": part.text})
                elif isinstance(part, AiImagePart):
                    image_url = part.url or f"data:{part.media_type};base64,{part.data_base64}"
                    content.append({"type": "image_url", "image_url": {"url": image_url}})
                elif isinstance(part, AiAudioPart):
                    content.append(
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "data": part.data_base64,
                                "format": part.media_type.split("/", 1)[-1],
                            },
                        }
                    )
        item: dict[str, Any] = {"role": message.role.value, "content": content}
        if message.name:
            item["name"] = message.name
        if message.tool_call_id:
            item["tool_call_id"] = message.tool_call_id
        if message.tool_calls:
            item["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.arguments),
                    },
                }
                for call in message.tool_calls
            ]
        messages.append(item)
    return messages


def _openai_responses_input(request: AiProviderRequest) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for message in request.messages:
        if message.role == AiMessageRole.TOOL:
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": message.tool_call_id or "",
                    "output": message.content
                    if isinstance(message.content, str)
                    else json.dumps(message.content),
                }
            )
            continue
        if message.role == AiMessageRole.ASSISTANT and message.tool_calls:
            if message.content:
                items.append(
                    {
                        "role": "assistant",
                        "content": _openai_responses_content(message.content),
                    }
                )
            items.extend(
                {
                    "type": "function_call",
                    "call_id": call.id,
                    "name": call.name,
                    "arguments": json.dumps(call.arguments),
                }
                for call in message.tool_calls
            )
            continue
        items.append(
            {
                "role": message.role.value,
                "content": _openai_responses_content(message.content),
            }
        )
    return items


def _raise_for_stream_error(response: Any, provider_key: str) -> None:
    if response.status_code >= HTTPStatus.BAD_REQUEST:
        kind, retryable = classify_http_status(response.status_code)
        raise AiProviderError(
            "openai streaming request failed",
            kind=kind,
            provider_key=provider_key,
            status_code=response.status_code,
            retryable=retryable,
        )


def _openai_responses_content(content: Any) -> Any:
    if not isinstance(content, list):
        return content
    parts: list[dict[str, Any]] = []
    for part in cast(list[AiTextPart | AiImagePart | AiAudioPart], content):
        if isinstance(part, AiTextPart):
            parts.append({"type": "input_text", "text": part.text})
        elif isinstance(part, AiImagePart):
            parts.append(
                {
                    "type": "input_image",
                    "image_url": part.url or f"data:{part.media_type};base64,{part.data_base64}",
                }
            )
        elif isinstance(part, AiAudioPart):
            parts.append(
                {
                    "type": "input_audio",
                    "data": part.data_base64,
                    "format": part.media_type.split("/", 1)[-1],
                }
            )
    return parts


class OpenAIProvider(HttpAiProvider):
    key = "openai"
    capabilities = frozenset(
        {
            AiCapability.TEXT,
            AiCapability.STRUCTURED_OUTPUT,
            AiCapability.STREAMING,
            AiCapability.TOOL_CALLING,
            AiCapability.EMBEDDINGS,
            AiCapability.MULTIMODAL,
            AiCapability.REASONING,
        }
    )

    api_mode = "responses"
    embedding_model = settings.OPENAI_EMBEDDING_MODEL

    def __init__(self) -> None:
        super().__init__(
            base_url=settings.OPENAI_BASE_URL, api_key=settings.OPENAI_API_KEY, key=self.key
        )
        self.api_mode = settings.AI_OPENAI_API_MODE.strip().lower()

    async def generate_contract(self, request: AiProviderRequest) -> AiProviderResponse:
        if self.api_mode == "chat_completions":
            payload: dict[str, Any] = {
                "model": request.model,
                "temperature": request.temperature,
                "response_format": _openai_response_format(request),
                "messages": _openai_messages(request),
            }
            if request.max_output_tokens:
                payload["max_tokens"] = request.max_output_tokens
            if request.tools:
                payload["tools"] = [
                    {"type": "function", "function": tool.model_dump()} for tool in request.tools
                ]
            data = await self._post_json("/chat/completions", request, payload)
            message = data.get("choices", [{}])[0].get("message", {})
            output_text = message.get("content") or ""
            tool_calls = _enforce_tool_call_limit(
                [
                    AiToolCall(
                        id=item.get("id", ""),
                        name=item.get("function", {}).get("name", ""),
                        arguments=json.loads(item.get("function", {}).get("arguments", "{}")),
                    )
                    for item in message.get("tool_calls", [])
                ],
                provider_key=self.key,
            )
            usage = data.get("usage", {})
            finish_reason = data.get("choices", [{}])[0].get("finish_reason")
            if not output_text and not tool_calls:
                raise AiProviderError(
                    "Provider returned no final answer content",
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
                    input_tokens=int(usage.get("prompt_tokens", 0)),
                    output_tokens=int(usage.get("completion_tokens", 0)),
                ),
                provider_request_id=data.get("id"),
                finish_reason=finish_reason,
            )

        input_items = _openai_responses_input(request)
        payload = {
            "model": request.model,
            "instructions": request.system_prompt,
            "input": input_items,
            "temperature": request.temperature,
        }
        if request.max_output_tokens:
            payload["max_output_tokens"] = request.max_output_tokens
        if request.response_format == "json":
            payload["text"] = {"format": _openai_response_format(request)}
        if request.tools:
            payload["tools"] = [{"type": "function", **tool.model_dump()} for tool in request.tools]
        data = await self._post_json("/responses", request, payload)
        output_text = str(data.get("output_text") or "")
        if not output_text:
            output_text = "".join(
                str(content.get("text", ""))
                for item in data.get("output", [])
                for content in item.get("content", [])
                if content.get("type") in {"output_text", "text"}
            )
        tool_calls = _enforce_tool_call_limit(
            [
                AiToolCall(
                    id=item.get("call_id") or item.get("id", ""),
                    name=item.get("name", ""),
                    arguments=json.loads(item.get("arguments", "{}")),
                )
                for item in data.get("output", [])
                if item.get("type") == "function_call"
            ],
            provider_key=self.key,
        )
        usage = data.get("usage", {})
        if not output_text and not tool_calls:
            raise AiProviderError(
                "Provider returned no final answer content",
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
                cached_input_tokens=int(
                    usage.get("input_tokens_details", {}).get("cached_tokens", 0)
                ),
            ),
            provider_request_id=data.get("id"),
        )

    async def discover_models(self) -> list[str]:
        response = await self._client().get("/models", headers=self._headers())
        if response.status_code >= HTTPStatus.BAD_REQUEST:
            kind, retryable = classify_http_status(response.status_code)
            raise AiProviderError(
                "Model discovery failed",
                kind=kind,
                provider_key=self.key,
                status_code=response.status_code,
                retryable=retryable,
            )
        payload = response.json()
        return sorted(str(item.get("id")) for item in payload.get("data", []) if item.get("id"))

    async def embed_texts(self, texts: list[str], model: str | None = None) -> list[list[float]]:
        selected_model = (model or self.embedding_model).strip()
        if not selected_model:
            raise AiProviderError(
                f"{self.key} embedding model is not configured",
                kind=AiErrorKind.CONFIGURATION,
                provider_key=self.key,
            )
        request = AiProviderRequest(
            model=selected_model, messages=[], metadata={"stage": "embedding"}
        )
        data = await self._post_json(
            "/embeddings", request, {"model": request.model, "input": texts}
        )
        return validate_embedding_response(
            data,
            expected_count=len(texts),
            provider_key=self.key,
        )

    @staticmethod
    def _response_output_text(payload: dict[str, Any]) -> str:
        text = str(payload.get("output_text") or "")
        if text:
            return text
        return "".join(
            str(content.get("text", ""))
            for item in payload.get("output", [])
            for content in item.get("content", [])
            if content.get("type") in {"output_text", "text"}
        )

    @staticmethod
    def _stream_error(data: dict[str, Any], *, provider_key: str) -> AiProviderError:
        error = data.get("error")
        if isinstance(error, dict):
            detail = error.get("message") or error.get("type") or "provider error"
        else:
            detail = str(error or data.get("message") or "provider error")
        return AiProviderError(
            f"Provider stream failed: {detail}",
            kind=AiErrorKind.PROVIDER,
            provider_key=provider_key,
            retryable=False,
        )

    async def stream_contract(  # noqa: C901, PLR0912, PLR0915 - explicit SSE state machine
        self, request: AiProviderRequest
    ) -> AsyncIterator[AiStreamEvent]:
        if not self.api_key:
            raise AiProviderError(
                "openai API key is not configured",
                kind=AiErrorKind.CONFIGURATION,
                provider_key=self.key,
            )
        run_id = request.metadata.get("run_id", request.provider_request_id)
        yield AiRunStartedEvent(
            run_id=run_id, sequence=0, provider_key=self.key, model=request.model
        )
        chat_mode = self.api_mode == "chat_completions"
        path = "/chat/completions" if chat_mode else "/responses"
        if chat_mode:
            payload: dict[str, Any] = {
                "model": request.model,
                "messages": _openai_messages(request),
                "temperature": request.temperature,
                "max_tokens": request.max_output_tokens or settings.AI_MAX_OUTPUT_TOKENS,
                "stream": True,
            }
            if request.response_format == "json":
                payload["response_format"] = _openai_response_format(request)
            if request.tools:
                payload["tools"] = [
                    {"type": "function", "function": tool.model_dump()} for tool in request.tools
                ]
            reasoning_mode = settings.AI_COMPATIBLE_REASONING_MODE.strip().lower()
            if reasoning_mode in {"low", "medium", "high"}:
                payload["reasoning_effort"] = reasoning_mode
        else:
            payload = {
                "model": request.model,
                "instructions": request.system_prompt,
                "input": _openai_responses_input(request),
                "temperature": request.temperature,
                "max_output_tokens": request.max_output_tokens or settings.AI_MAX_OUTPUT_TOKENS,
                "stream": True,
            }

        sequence = 1
        output_parts: list[str] = []
        reasoning_parts: list[str] = []
        input_tokens = 0
        output_tokens = 0
        cached_input_tokens = 0
        finish_reason: str | None = None
        provider_request_id = request.provider_request_id
        terminal_received = False
        done_marker = False
        valid_chunks = 0
        tool_call_seen = False

        async with (
            provider_stream_guard(provider_key=self.key, model=request.model) as mark_first_token,
            self._client().stream("POST", path, headers=self._headers(), json=payload) as response,
        ):
            _raise_for_stream_error(response, self.key)
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if not raw:
                    continue
                if raw == "[DONE]":
                    done_marker = True
                    break
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise AiProviderError(
                        "Provider stream returned malformed JSON",
                        kind=AiErrorKind.PROVIDER,
                        provider_key=self.key,
                        retryable=False,
                    ) from exc
                if not isinstance(data, dict):
                    raise AiProviderError(
                        "Provider stream returned a non-object event",
                        kind=AiErrorKind.PROVIDER,
                        provider_key=self.key,
                        retryable=False,
                    )
                event_type = str(data.get("type") or "")
                if event_type == "error" or data.get("error"):
                    raise self._stream_error(data, provider_key=self.key)
                if chat_mode:
                    valid_chunks += 1
                    choices = data.get("choices") or []
                    if choices:
                        choice = choices[0] or {}
                        delta_obj = choice.get("delta") or {}
                        reasoning = delta_obj.get("reasoning_content") or delta_obj.get("reasoning")
                        if reasoning:
                            reasoning_parts.append(str(reasoning))
                        delta = delta_obj.get("content")
                        if delta:
                            output_parts.append(str(delta))
                            mark_first_token()
                            yield AiTextDeltaEvent(
                                run_id=run_id, sequence=sequence, delta=str(delta)
                            )
                            sequence += 1
                        if delta_obj.get("tool_calls"):
                            tool_call_seen = True
                        if choice.get("finish_reason"):
                            finish_reason = str(choice["finish_reason"])
                    usage = data.get("usage") or {}
                    if usage:
                        input_tokens = int(usage.get("prompt_tokens", input_tokens) or 0)
                        output_tokens = int(usage.get("completion_tokens", output_tokens) or 0)
                        cached_input_tokens = int(
                            (usage.get("prompt_tokens_details") or {}).get(
                                "cached_tokens", cached_input_tokens
                            )
                            or 0
                        )
                    else:
                        input_tokens = int(data.get("prompt_eval_count", input_tokens) or 0)
                        output_tokens = int(data.get("eval_count", output_tokens) or 0)
                    provider_request_id = data.get("id") or provider_request_id
                    continue

                if event_type in {"response.output_text.delta", "response.text.delta"}:
                    delta = data.get("delta")
                    if delta:
                        valid_chunks += 1
                        output_parts.append(str(delta))
                        mark_first_token()
                        yield AiTextDeltaEvent(run_id=run_id, sequence=sequence, delta=str(delta))
                        sequence += 1
                    continue
                if event_type in {
                    "response.reasoning_summary_text.delta",
                    "response.reasoning_text.delta",
                }:
                    delta = data.get("delta")
                    if delta:
                        reasoning_parts.append(str(delta))
                    continue
                if event_type in {"response.failed", "response.incomplete"}:
                    raise self._stream_error(data.get("response", data), provider_key=self.key)
                if event_type in {"response.completed", "response.done"}:
                    response_payload = data.get("response", data)
                    usage = response_payload.get("usage") or {}
                    input_tokens = int(usage.get("input_tokens", 0) or 0)
                    output_tokens = int(usage.get("output_tokens", 0) or 0)
                    cached_input_tokens = int(
                        (usage.get("input_tokens_details") or {}).get("cached_tokens", 0) or 0
                    )
                    provider_request_id = response_payload.get("id") or provider_request_id
                    completed_text = self._response_output_text(response_payload)
                    if completed_text:
                        output_parts = [completed_text]
                    finish_reason = (
                        response_payload.get("status")
                        or response_payload.get("finish_reason")
                        or finish_reason
                    )
                    terminal_received = True
                    break
                if event_type in {"response.output_text.done", "response.output_item.done"}:
                    valid_chunks += 1
                    continue

        if chat_mode and (
            finish_reason in {"stop", "length", "content_filter", "tool_calls", "function_call"}
            or (done_marker and valid_chunks)
        ):
            terminal_received = True
        if not terminal_received:
            raise AiProviderError(
                "Provider stream ended before a valid terminal event",
                kind=AiErrorKind.PROVIDER,
                provider_key=self.key,
                retryable=False,
            )
        output_text = "".join(output_parts)
        if not output_text and not tool_call_seen and finish_reason != "tool_calls":
            reason = "reasoning-only response" if reasoning_parts else "empty response"
            raise AiProviderError(
                f"Provider returned a {reason} without final content",
                kind=AiErrorKind.PROVIDER,
                provider_key=self.key,
                retryable=False,
            )
        output_json = (
            _parse_json_output(output_text, request.response_format) if output_text else None
        )
        yield AiRunCompletedEvent(
            run_id=run_id,
            sequence=sequence,
            response=AiProviderResponse(
                provider_key=self.key,
                model=request.model,
                output_text=output_text,
                output_json=output_json,
                usage=AiUsage(
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cached_input_tokens=cached_input_tokens,
                ),
                provider_request_id=provider_request_id,
                finish_reason=finish_reason,
                raw_metadata={
                    "truncated": finish_reason == "length",
                    "reasoning_emitted": bool(reasoning_parts),
                },
            ),
        )


class OpenAICompatibleProvider(OpenAIProvider):
    key = "openai_compatible"

    async def generate_contract(self, request: AiProviderRequest) -> AiProviderResponse:
        if not (settings.AI_COMPATIBLE_OLLAMA_NATIVE_JSON and request.response_format == "json"):
            return await super().generate_contract(request)
        if not self.base_url.rstrip("/").endswith("/v1"):
            raise AiProviderError(
                "Ollama native JSON requires a /v1 compatible base URL",
                kind=AiErrorKind.CONFIGURATION,
                provider_key=self.key,
            )
        payload: dict[str, Any] = {
            "model": request.model,
            "messages": _openai_messages(request),
            "format": request.structured_schema or "json",
            "think": False,
            "stream": False,
            "options": {"temperature": request.temperature},
        }
        if request.max_output_tokens:
            payload["options"]["num_predict"] = request.max_output_tokens
        native_url = self.base_url.rstrip("/")[:-3] + "/api/chat"
        data = await self._post_json(native_url, request, payload)
        output_text = (data.get("message") or {}).get("content") or ""
        if not output_text:
            raise AiProviderError(
                "Ollama returned no final answer content",
                kind=AiErrorKind.PROVIDER,
                provider_key=self.key,
                retryable=False,
            )
        return AiProviderResponse(
            provider_key=self.key,
            model=request.model,
            output_text=output_text,
            output_json=_parse_json_output(output_text, request.response_format),
            usage=AiUsage(
                input_tokens=int(data.get("prompt_eval_count", 0)),
                output_tokens=int(data.get("eval_count", 0)),
            ),
            finish_reason=data.get("done_reason"),
        )

    def __init__(self) -> None:
        HttpAiProvider.__init__(
            self,
            base_url=settings.AI_COMPATIBLE_BASE_URL,
            api_key=settings.AI_COMPATIBLE_API_KEY,
            key=self.key,
        )
        self.api_mode = settings.AI_COMPATIBLE_API_MODE.strip().lower() or "chat_completions"
        self.embedding_model = settings.AI_COMPATIBLE_EMBEDDING_MODEL.strip()
