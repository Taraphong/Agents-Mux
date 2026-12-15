from __future__ import annotations

import json
import time

from typing import TYPE_CHECKING, Any


from core.provider_clients.base import BaseProvider
from core.provider_clients.registry import register_helper_consumer, register_provider
from core.provider_clients.sse import event_stream_text, is_event_stream, iter_sse


if TYPE_CHECKING:
    from core.providers import (
        ProviderEmptyResponse,
        ProviderReply,
        ensure_secure_model_endpoint,
        gemini_parts,
        gemini_text_parts,
        gemini_thought_text,
        get_api_key,
        get_base_url,
        normalize_usage,
        provider_post,
        reasoning_token_count,
        usage_with_finish_reason,
        with_reasoning_tokens,
    )  # noqa: F401


def configure_helpers(source):
    globals().update(
        {
            name: source[name]
            for name in [
                "ProviderEmptyResponse",
                "ProviderReply",
                "ensure_secure_model_endpoint",
                "gemini_parts",
                "gemini_text_parts",
                "gemini_thought_text",
                "get_api_key",
                "get_base_url",
                "normalize_usage",
                "provider_post",
                "reasoning_token_count",
                "usage_with_finish_reason",
                "with_reasoning_tokens",
            ]
        }
    )


register_helper_consumer(configure_helpers)


def _stream_error(error: Any) -> RuntimeError:
    """Build the error for an in-band provider failure."""
    message = ""
    code = ""
    status = ""
    if isinstance(error, dict):
        message = str(error.get("message") or error.get("detail") or "")
        code = str(error.get("code") or "")
        status = str(error.get("status") or "")
    elif error is not None:
        message = str(error)
    detail = message.strip()[:200] or "unknown"
    labels: list[str] = []
    if code:
        labels.append(f"code={code}")
    if status and status != code:
        labels.append(f"status={status}")
    prefix = (
        f"Gemini stream error ({', '.join(labels)}): "
        if labels
        else "Gemini stream error: "
    )
    return RuntimeError(f"{prefix}{detail}"[:300])


def _merge_gemini_chunks(chunks: list[dict[str, Any]]) -> dict[str, Any]:
    """Fold the streamed candidates back into one generateContent response."""
    parts: list[dict[str, Any]] = []
    text: list[str] = []
    thought: list[str] = []
    finish_reason = ""
    usage: dict[str, Any] | None = None
    for chunk in chunks:
        if chunk.get("error"):
            raise _stream_error(chunk["error"])
        if isinstance(chunk.get("usageMetadata"), dict):
            usage = chunk["usageMetadata"]
        candidates = chunk.get("candidates")
        if not isinstance(candidates, list):
            continue
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            if candidate.get("error"):
                raise _stream_error(candidate["error"])
            content = candidate.get("content")
            if isinstance(content, dict):
                for part in content.get("parts") or []:
                    if not isinstance(part, dict):
                        continue
                    if part.get("functionCall"):
                        # Keep the part as sent: Gemini 3 attaches a
                        # thoughtSignature that a tool continuation replays.
                        parts.append(part)
                    elif isinstance(part.get("text"), str):
                        (thought if part.get("thought") else text).append(part["text"])
                    else:
                        parts.append(part)
            if candidate.get("finishReason"):
                finish_reason = str(candidate["finishReason"])
    content_parts: list[dict[str, Any]] = []
    if thought:
        content_parts.append({"text": "".join(thought), "thought": True})
    if text:
        content_parts.append({"text": "".join(text)})
    content_parts.extend(parts)
    merged: dict[str, Any] = {"content": {"parts": content_parts}}
    if finish_reason:
        merged["finishReason"] = finish_reason
    return {"candidates": [merged], "usageMetadata": usage}


def _gemini_payload(response: Any) -> dict[str, Any]:
    """Return the generateContent response, assembled from SSE or JSON."""
    if is_event_stream(response):
        chunks: list[dict[str, Any]] = []
        for _event, data in iter_sse(event_stream_text(response)):
            if not data.strip():
                continue
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            if isinstance(chunk, dict):
                chunks.append(chunk)
        return _merge_gemini_chunks(chunks)
    data = response.json()
    # Without alt=sse the same endpoint answers with an array of the chunks.
    chunks = data if isinstance(data, list) else [data]
    return _merge_gemini_chunks([item for item in chunks if isinstance(item, dict)])


def gemini_schema_parameters(parameters: Any) -> dict[str, Any]:
    """Return a JSON Schema safe for Gemini's restricted ``parameters`` field.

    Gemini's Schema object is an OpenAPI subset that rejects JSON Schema keywords
    such as ``additionalProperties`` (and ``$schema``). Strip them recursively so
    the shared flat definition can be sent without a 400. The richer
    ``parametersJsonSchema`` field is not used because older Gemini models do not
    accept it.
    """
    if not isinstance(parameters, dict):
        return {"type": "object", "properties": {}}
    dropped = {"additionalProperties", "$schema"}
    converted: dict[str, Any] = {}
    for key, value in parameters.items():
        if key in dropped:
            continue
        if isinstance(value, dict):
            converted[key] = gemini_schema_parameters(value)
        elif isinstance(value, list):
            converted[key] = [
                gemini_schema_parameters(item) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            converted[key] = value
    return converted


def _call_gemini_impl(
    messages: list[dict[str, Any]],
    settings: dict[str, Any],
    tools: list[dict[str, Any]] | None = None,
) -> ProviderReply:
    """Send one generateContent request to Gemini with thinking options."""
    key = get_api_key("gemini", settings)
    if not key:
        raise RuntimeError("No Gemini API key is configured")

    contents: list[dict[str, Any]] = []
    for message in messages:
        if message["role"] == "system":
            continue
        role = "model" if message["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": gemini_parts(message)})

    model = settings["model"]
    generation_config = {
        "temperature": settings["temperature"],
        "topP": settings["top_p"],
        "maxOutputTokens": settings["max_tokens"],
    }
    thinking_level = settings.get("thinking_level", "off")
    if thinking_level in {"low", "medium", "high"}:
        # Gemini 2.5 takes a token budget, Gemini 3 takes a named level, and
        # anything older has no thinking support at all. Sending the wrong
        # field makes the API reject the whole request. includeThoughts asks for
        # the thought summaries back, which the chat page shows in its own
        # block; without it Gemini omits them and the block never appears.
        if model.startswith("gemini-2.5"):
            generation_config["thinkingConfig"] = {
                "thinkingBudget": {"low": 1024, "medium": 4096, "high": 8192}[
                    thinking_level
                ],
                "includeThoughts": True,
            }
        elif model.startswith("gemini-3"):
            generation_config["thinkingConfig"] = {
                "thinkingLevel": thinking_level,
                "includeThoughts": True,
            }
    request_url = (
        f"{get_base_url('gemini', settings)}/models/{model}:streamGenerateContent"
    )
    ensure_secure_model_endpoint(request_url)
    request_payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": generation_config,
    }
    if tools:
        request_payload["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": gemini_schema_parameters(
                            t.get("parameters", {"type": "object", "properties": {}})
                        ),
                    }
                    for t in tools
                ]
            }
        ]
        # AUTO lets Gemini call a tool or return a final answer; required would
        # force another tool call on every continuation and never finish.
        request_payload["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
    system_instruction = next(
        (message["content"] for message in messages if message["role"] == "system"), ""
    )
    if system_instruction:
        request_payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    for attempt in range(3):
        response = provider_post(
            request_url,
            params={"alt": "sse"},
            headers={"x-goog-api-key": key},
            json=request_payload,
            timeout=90,
        )
        if 300 <= response.status_code < 400:
            raise RuntimeError(
                "The endpoint answered with a redirect; the API key is not forwarded across it"
            )
        if response.status_code not in {429, 503} or attempt == 2:
            break
        time.sleep(1.5 * (2**attempt))
    response.raise_for_status()
    data = _gemini_payload(response)
    usage = data.get("usageMetadata", {})
    candidates = data.get("candidates") or []
    candidate = candidates[0] if candidates else {}
    content_parts = (candidate.get("content") or {}).get("parts") or []
    # A blocked or truncated candidate can come back without a text part, and a
    # complete reply can arrive split across several parts: join all of them
    # instead of keeping only the first fragment.
    text = gemini_text_parts(content_parts)
    # Native function calls: Gemini returns them as functionCall parts.
    tool_calls: list[dict[str, Any]] | None = None
    raw_func_calls = [
        part
        for part in content_parts
        if isinstance(part, dict) and part.get("functionCall")
    ]
    if raw_func_calls:
        tool_calls = []
        for part in raw_func_calls:
            fc = part.get("functionCall", {})
            if not isinstance(fc, dict):
                continue
            name = fc.get("name")
            args = fc.get("args", {})
            if isinstance(name, str) and name:
                tool_calls.append(
                    {
                        "id": f"call_{name}_{abs(hash(str(fc))) % 1000000}",
                        "name": name,
                        "arguments": args if isinstance(args, dict) else {},
                    }
                )
    if not text and not tool_calls:
        finish_reason = str(candidate.get("finishReason") or "unknown")
        raise ProviderEmptyResponse(
            f"Gemini response contained no text (finishReason={finish_reason})",
            finish_reason,
        )
    return ProviderReply(
        text=text,
        usage=usage_with_finish_reason(
            with_reasoning_tokens(
                normalize_usage(
                    usage, "promptTokenCount", "candidatesTokenCount", "totalTokenCount"
                ),
                reasoning_token_count(usage, ("thoughtsTokenCount",)),
            ),
            candidate.get("finishReason"),
        ),
        reasoning=gemini_thought_text(content_parts),
        tool_calls=tool_calls,
        # Keep the original parts so a tool continuation replays the signed
        # functionCall parts (Gemini 3 thoughtSignature) unchanged.
        signed_parts=content_parts if tool_calls else None,
    )


@register_provider("gemini")
class GeminiProvider(BaseProvider):
    def complete(self) -> ProviderReply:
        return _call_gemini_impl(self.messages, self.settings, self.tools)
