from __future__ import annotations

import re

from typing import TYPE_CHECKING, Any


from core.provider_clients.base import BaseProvider
from core.provider_clients.registry import register_helper_consumer, register_provider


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
    data = response.json()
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
        for block in raw_tool_uses:
            name = block.get("name")
            input_data = block.get("input", {})
            if isinstance(name, str) and name:
                tool_calls.append(
                    {
                        "id": block.get("id", ""),
                        "name": name,
                        "arguments": input_data if isinstance(input_data, dict) else {},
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
