from __future__ import annotations

import json
import re

from typing import TYPE_CHECKING, Any


from core.provider_clients.base import BaseProvider
from core.provider_clients.registry import register_helper_consumer, register_provider
from core.provider_clients.sse import event_stream_text, is_event_stream, iter_sse


if TYPE_CHECKING:
    from core.providers import (
        ProviderEmptyResponse,
        ProviderReply,
        anthropic_message,
        anthropic_reasoning,
        ensure_secure_model_endpoint,
        get_api_key,
        get_base_url,
        normalize_usage,
        provider_post,
        usage_with_finish_reason,
    )  # noqa: F401


def configure_helpers(source):
    globals().update(
        {
            name: source[name]
            for name in [
                "ProviderEmptyResponse",
                "ProviderReply",
                "anthropic_message",
                "anthropic_reasoning",
                "ensure_secure_model_endpoint",
                "get_api_key",
                "get_base_url",
                "normalize_usage",
                "provider_post",
                "usage_with_finish_reason",
            ]
        }
    )


register_helper_consumer(configure_helpers)


def _materialized_input(raw: str, stop_reason: str) -> dict[str, Any]:
    """Parse streamed tool input, refusing to invent arguments for a cut-off call."""
    text = raw.strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        raise ProviderEmptyResponse(
            f"Anthropic tool call arguments were truncated or invalid (finishReason={stop_reason or 'none'})",
            stop_reason,
        ) from None
    if not isinstance(parsed, dict):
        raise ProviderEmptyResponse(
            f"Anthropic tool call arguments were not a JSON object (finishReason={stop_reason or 'none'})",
            stop_reason,
        )
    return parsed


def _data_from_events(body: str) -> dict[str, Any]:
    """Rebuild a messages response from the events of a streamed answer."""
    blocks: dict[int, dict[str, Any]] = {}
    partial_json: dict[int, list[str]] = {}
    usage: dict[str, Any] = {}
    stop_reason = ""
    for event, data in iter_sse(body):
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        kind = payload.get("type") or event
        index = payload.get("index")
        if kind == "message_start":
            message = payload.get("message")
            # Input tokens are only reported here; output tokens follow later.
            if isinstance(message, dict) and isinstance(message.get("usage"), dict):
                usage.update(message["usage"])
        elif kind == "content_block_start" and isinstance(index, int):
            block = payload.get("content_block")
            if isinstance(block, dict):
                blocks[index] = dict(block)
                if block.get("type") == "tool_use":
                    partial_json[index] = []
        elif kind == "content_block_delta" and isinstance(index, int):
            block = blocks.get(index)
            delta = payload.get("delta")
            if block is None or not isinstance(delta, dict):
                continue
            delta_type = delta.get("type")
            if delta_type == "text_delta" and isinstance(delta.get("text"), str):
                block["text"] = str(block.get("text") or "") + delta["text"]
            elif delta_type == "thinking_delta" and isinstance(
                delta.get("thinking"), str
            ):
                block["thinking"] = str(block.get("thinking") or "") + delta["thinking"]
            elif delta_type == "signature_delta" and isinstance(
                delta.get("signature"), str
            ):
                # The signature is required to replay the thinking block on a
                # tool continuation, so it rides along with the text.
                block["signature"] = delta["signature"]
            elif delta_type == "input_json_delta" and isinstance(
                delta.get("partial_json"), str
            ):
                partial_json.setdefault(index, []).append(delta["partial_json"])
        elif kind == "content_block_stop" and isinstance(index, int):
            # Tool input is materialized after the loop, once the stop reason
            # is known and even if this stop event never arrives.
            pass
        elif kind == "message_delta":
            delta = payload.get("delta")
            if isinstance(delta, dict) and delta.get("stop_reason"):
                stop_reason = str(delta["stop_reason"])
            if isinstance(payload.get("usage"), dict):
                usage.update(payload["usage"])
        elif kind == "error":
            error = payload.get("error")
            detail = error.get("message") if isinstance(error, dict) else None
            raise RuntimeError(f"Anthropic stream error: {detail or 'unknown'}")
    for block_index in sorted(blocks):
        block = blocks[block_index]
        if block.get("type") == "tool_use":
            block["input"] = _materialized_input(
                "".join(partial_json.get(block_index, [])), stop_reason
            )
    return {
        "content": [blocks[index] for index in sorted(blocks)],
        "usage": usage,
        "stop_reason": stop_reason,
    }


def _anthropic_payload(response: Any) -> dict[str, Any]:
    """Return the messages response, assembled from SSE or as plain JSON."""
    if not is_event_stream(response):
        return response.json()
    return _data_from_events(event_stream_text(response))


def anthropic_model_version(model: str) -> tuple[int, int] | None:
    """Return the Claude version encoded in a model id, or None."""
    match = re.search(
        r"claude-(?:[a-z]+-)?(\d+)(?:-(\d{1,2})(?!\d))?",
        str(model or "").strip().lower(),
    )
    if not match:
        return None
    return int(match.group(1)), int(match.group(2) or 0)


def anthropic_adaptive_thinking_supported(model: str) -> bool:
    """Return whether the model takes adaptive thinking (Claude 4.7 and later)."""
    version = anthropic_model_version(model)
    return version is not None and version >= (4, 7)


def anthropic_thinking_supported(model: str) -> bool:
    """Return whether an Anthropic model accepts manual extended thinking.

    Claude 4.7 and later reject ``thinking.type: "enabled"`` with a 400 error
    and use adaptive thinking instead, so they are excluded here.
    """
    version = anthropic_model_version(model)
    return version is not None and (3, 7) <= version < (4, 7)


def _call_anthropic_impl(
    messages: list[dict[str, Any]],
    settings: dict[str, Any],
    tools: list[dict[str, Any]] | None = None,
) -> ProviderReply:
    """Send one messages request to Anthropic with the configured settings."""
    key = get_api_key("anthropic", settings)
    if not key:
        raise RuntimeError("No Anthropic API key is configured")
    system = next((m["content"] for m in messages if m["role"] == "system"), "")
    payload: dict[str, Any] = {
        "model": settings["model"],
        "system": system,
        "messages": [
            anthropic_message(item) for item in messages if item.get("role") != "system"
        ],
        "max_tokens": settings["max_tokens"],
        "temperature": settings["temperature"],
    }
    if tools:
        payload["tools"] = [
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "input_schema": t.get(
                    "parameters", {"type": "object", "properties": {}}
                ),
            }
            for t in tools
        ]
        # auto allows tool use while still permitting a final text answer; the
        # old "required" is not a valid Anthropic type and is rejected with 400.
        payload["tool_choice"] = {"type": "auto"}
    thinking_level = settings.get("thinking_level", "off")
    if thinking_level in {"low", "medium", "high"}:
        if anthropic_adaptive_thinking_supported(settings["model"]):
            # Claude 4.7 and later reject a manual budget with a 400 error; they
            # take adaptive thinking with the depth steered by effort instead.
            payload["thinking"] = {"type": "adaptive"}
            payload["output_config"] = {"effort": thinking_level}
            payload.pop("temperature", None)
        elif anthropic_thinking_supported(settings["model"]):
            budget = {"low": 1024, "medium": 4096, "high": 8192}[thinking_level]
            # Extended thinking requires max_tokens > budget_tokens and rejects a
            # custom temperature, so leave temperature unset and grow the cap.
            payload["max_tokens"] = max(int(settings["max_tokens"]), budget + 1024)
            payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
            payload.pop("temperature", None)
    anthropic_url = f"{get_base_url('anthropic', settings)}/messages"
    ensure_secure_model_endpoint(anthropic_url)
    # Stream the answer so a stopped turn closes the connection while the model
    # is still generating, instead of paying for the whole reply.
    payload["stream"] = True
    response = provider_post(
        anthropic_url,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        json=payload,
        timeout=90,
    )
    if 300 <= response.status_code < 400:
        raise RuntimeError(
            "The endpoint answered with a redirect; the API key is not forwarded across it"
        )
    response.raise_for_status()
    data = _anthropic_payload(response)
    usage = data.get("usage", {})
    # With thinking enabled the first content block is a thinking block, so
    # keep every text block (not content[0]) and join them: one answer can be
    # split across several blocks.
    content_blocks = data.get("content", [])
    text = "".join(
        str(block.get("text") or "")
        for block in content_blocks
        if isinstance(block, dict) and block.get("type") == "text"
    )
    # Native function calls: Anthropic returns them as tool_use content blocks.
    tool_calls: list[dict[str, Any]] | None = None
    raw_tool_uses = [
        block
        for block in content_blocks
        if isinstance(block, dict) and block.get("type") == "tool_use"
    ]
    if raw_tool_uses:
        tool_calls = []
        stop_reason_value = str(data.get("stop_reason") or "")
        for block in raw_tool_uses:
            name = block.get("name")
            input_data = block.get("input", {})
            if isinstance(name, str) and name:
                if isinstance(input_data, dict):
                    arguments = input_data
                elif input_data is None or (
                    isinstance(input_data, str) and not input_data.strip()
                ):
                    arguments = {}
                elif isinstance(input_data, str):
                    arguments = _materialized_input(input_data, stop_reason_value)
                else:
                    raise ProviderEmptyResponse(
                        f"Anthropic tool call arguments were not a JSON object for {name} (finishReason={stop_reason_value or 'none'})",
                        stop_reason_value,
                    )
                tool_calls.append(
                    {
                        "id": block.get("id", ""),
                        "name": name,
                        "arguments": arguments,
                    }
                )
    if not text and not tool_calls:
        # An end_turn response with no text block is valid for the API but
        # useless here: returning an empty string would surface a blank reply.
        stop_reason = str(data.get("stop_reason") or "unknown")
        raise ProviderEmptyResponse(
            f"Anthropic response contained no text block (stop_reason={stop_reason})",
            stop_reason,
        )
    return ProviderReply(
        text=text,
        usage=usage_with_finish_reason(
            normalize_usage(usage, "input_tokens", "output_tokens", None),
            data.get("stop_reason"),
        ),
        reasoning=anthropic_reasoning(content_blocks),
        tool_calls=tool_calls,
        # Replay the original signed thinking blocks (plain and redacted) on a
        # tool continuation; anthropic_message() sends them before the tool_use
        # blocks. Only the text is shown to the user via ``reasoning``.
        thinking_blocks=[
            block
            for block in content_blocks
            if isinstance(block, dict)
            and block.get("type") in {"thinking", "redacted_thinking"}
        ]
        if tool_calls
        else None,
    )


@register_provider("anthropic")
class AnthropicProvider(BaseProvider):
    def complete(self) -> ProviderReply:
        return _call_anthropic_impl(self.messages, self.settings, self.tools)
