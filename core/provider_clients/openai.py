from __future__ import annotations

import json

from typing import TYPE_CHECKING, Any


from core.provider_clients.base import BaseProvider
from core.provider_clients.registry import register_helper_consumer, register_provider


if TYPE_CHECKING:
    from core.providers import (
        ProviderEmptyResponse,
        ProviderReply,
        endpoint_is_loopback,
        ensure_secure_model_endpoint,
        get_api_key,
        get_base_url,
        is_openai_reasoning_model,
        normalize_provider,
        normalize_usage,
        openai_message,
        openai_reasoning,
        provider_post,
        reasoning_token_count,
        rejects_sampling_params,
        status_message,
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
                "endpoint_is_loopback",
                "ensure_secure_model_endpoint",
                "get_api_key",
                "get_base_url",
                "is_openai_reasoning_model",
                "normalize_provider",
                "normalize_usage",
                "openai_message",
                "openai_reasoning",
                "provider_post",
                "reasoning_token_count",
                "rejects_sampling_params",
                "status_message",
                "usage_with_finish_reason",
                "with_reasoning_tokens",
            ]
        }
    )


register_helper_consumer(configure_helpers)


def _call_openai_impl(
    messages: list[dict[str, Any]],
    settings: dict[str, Any],
    tools: list[dict[str, Any]] | None = None,
) -> ProviderReply:
    """Send one chat completion request to an OpenAI-compatible endpoint."""
    key = get_api_key(settings["provider"], settings)
    base_url = get_base_url(settings["provider"], settings)
    if not base_url:
        raise RuntimeError(status_message("en", "custom_base_url_missing"))
    ensure_secure_model_endpoint(f"{base_url}/chat/completions")
    # A local model server (llama.cpp's llama-server, Ollama) usually needs no
    # key. Only a loopback endpoint may run without one: a remote endpoint that
    # silently accepted an empty key would fail anyway, and this keeps the rest
    # of the app honest about needing credentials.
    if not key and not endpoint_is_loopback(base_url):
        raise RuntimeError("No API key is configured")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    model = str(settings["model"])
    reasoning_model = is_openai_reasoning_model(settings["provider"], model)
    payload: dict[str, Any] = {
        "model": model,
        "messages": [openai_message(item) for item in messages],
    }
    if tools:
        # The shared tool definitions are flat {name, description, parameters};
        # Chat Completions expects each wrapped as a type:"function" entry.
        payload["tools"] = [{"type": "function", "function": tool} for tool in tools]
        # auto lets the model call a tool or return a final answer; required
        # would force a tool call every turn and never finish.
        payload["tool_choice"] = "auto"
    if reasoning_model and normalize_provider(settings["provider"]) == "openai":
        # Only the native OpenAI endpoint renamed the output cap to
        # max_completion_tokens; OpenAI-compatible routers still expect
        # max_tokens.
        payload["max_completion_tokens"] = settings["max_tokens"]
    else:
        payload["max_tokens"] = settings["max_tokens"]
    # Sampling support is a different question from reasoning-effort support:
    # Groq's gpt-oss models take reasoning_effort and still accept the
    # configured temperature/top_p, while native OpenAI reasoning models reject
    # both fields.
    if not rejects_sampling_params(settings["provider"], model):
        payload["temperature"] = settings["temperature"]
        payload["top_p"] = settings["top_p"]
    if reasoning_model and settings.get("thinking_level") in {"low", "medium", "high"}:
        payload["reasoning_effort"] = settings["thinking_level"]
    response = provider_post(
        f"{base_url}/chat/completions",
        headers=headers,
        json=payload,
        timeout=90,
    )
    if 300 <= response.status_code < 400:
        raise RuntimeError(
            "The endpoint answered with a redirect; the API key is not forwarded across it"
        )
    response.raise_for_status()
    data = response.json()
    # An OpenAI-compatible router can answer 200 with an empty or missing
    # choices list; reporting that like the other providers keeps it a graceful
    # ProviderEmptyResponse instead of an IndexError/KeyError 500.
    choices = data.get("choices") if isinstance(data, dict) else None
    choice = (
        choices[0]
        if isinstance(choices, list) and choices and isinstance(choices[0], dict)
        else {}
    )
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    content = message.get("content")
    finish_reason = str(choice.get("finish_reason") or "")
    # Native function calls: OpenAI returns them in message.tool_calls.
    raw_tool_calls = message.get("tool_calls")
    tool_calls: list[dict[str, Any]] | None = None
    if isinstance(raw_tool_calls, list):
        tool_calls = []
        for tc in raw_tool_calls:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function")
            if not isinstance(fn, dict):
                continue
            name = fn.get("name")
            arguments_raw = fn.get("arguments", "{}")
            if isinstance(arguments_raw, str):
                try:
                    arguments = json.loads(arguments_raw)
                except json.JSONDecodeError:
                    arguments = {}
            elif isinstance(arguments_raw, dict):
                arguments = arguments_raw
            else:
                arguments = {}
            # A decoded value that is not a JSON object (for example a bare list
            # like []) must not reach run_local_tool; keep {} as the valid
            # zero-argument object.
            if not isinstance(arguments, dict):
                arguments = {}
            if name:
                tool_calls.append(
                    {"id": tc.get("id", ""), "name": name, "arguments": arguments}
                )
    if not str(content or "").strip() and not tool_calls:
        # A reasoning model can spend its whole output budget before it writes
        # text; a blank bubble would look like the app silently failed.
        raise ProviderEmptyResponse(
            f"OpenAI-compatible response contained no text (finishReason={finish_reason or 'none'})",
            finish_reason,
        )
    raw_usage = data.get("usage")
    return ProviderReply(
        text=content or "",
        usage=usage_with_finish_reason(
            with_reasoning_tokens(
                normalize_usage(
                    raw_usage, "prompt_tokens", "completion_tokens", "total_tokens"
                ),
                reasoning_token_count(
                    raw_usage,
                    ("completion_tokens_details", "reasoning_tokens"),
                    ("reasoning_tokens",),
                ),
            ),
            finish_reason,
        ),
        reasoning=openai_reasoning(message),
        tool_calls=tool_calls,
    )


@register_provider("openai")
class OpenAIProvider(BaseProvider):
    def complete(self) -> ProviderReply:
        return _call_openai_impl(self.messages, self.settings, self.tools)
