from __future__ import annotations

import json

from typing import TYPE_CHECKING, Any


from core.provider_clients.base import BaseProvider
from core.provider_clients.registry import register_helper_consumer, register_provider
from core.provider_clients.sse import event_stream_text, is_event_stream, iter_sse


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


class _ToolCallSlots(dict[int, dict[str, Any]]):
    """Tool-call slots that remember which explicit indexes proved unreliable."""

    def __init__(self) -> None:
        super().__init__()
        self.collided_indices: set[int] = set()


def _stream_error(error: Any) -> RuntimeError:
    """Build the error for an in-band provider failure."""
    message = ""
    code = ""
    if isinstance(error, dict):
        message = str(error.get("message") or error.get("detail") or "")
        code_value = error.get("code", error.get("status", ""))
        code = str(code_value or "")
    elif error is not None:
        message = str(error)
    detail = message.strip()[:200] or "unknown"
    prefix = f"OpenAI stream error (code={code}): " if code else "OpenAI stream error: "
    return RuntimeError(f"{prefix}{detail}"[:300])


def _merge_tool_call(tool_calls: dict[int, dict[str, Any]], raw: Any) -> None:
    """Fold one streamed tool_calls delta into the call it belongs to.

    A well-formed index is trusted until the same index carries a different
    call id (or a second name): after that collision the index is unreliable,
    so bare argument fragments follow the most recently touched call instead.
    """
    if not isinstance(raw, dict):
        return
    function_raw = raw.get("function")
    delta_name = ""
    if isinstance(function_raw, dict):
        name_value = function_raw.get("name")
        if isinstance(name_value, str):
            delta_name = name_value
    id_value = raw.get("id")
    delta_id = id_value if isinstance(id_value, str) and id_value else ""
    index_value = raw.get("index")
    explicit = index_value if type(index_value) is int and index_value >= 0 else None
    collided = getattr(tool_calls, "collided_indices", None)

    def call_name(call: Any) -> str:
        if not isinstance(call, dict):
            return ""
        function = call.get("function")
        if isinstance(function, dict):
            name = function.get("name")
            if isinstance(name, str):
                return name
        return ""

    def call_id(call: Any) -> str:
        if isinstance(call, dict):
            value = call.get("id")
            if isinstance(value, str):
                return value
        return ""

    def new_slot() -> int:
        return max(tool_calls, default=-1) + 1

    def last_slot() -> tuple[int, dict[str, Any]] | None:
        if not tool_calls:
            return None
        slot_index = next(reversed(tool_calls))
        return slot_index, tool_calls[slot_index]

    chosen: int
    if delta_id:
        found: int | None = None
        for slot_index, slot in tool_calls.items():
            if call_id(slot) == delta_id:
                found = slot_index
                break
        if found is not None:
            chosen = found
        elif explicit is not None:
            existing = tool_calls.get(explicit)
            if existing is None:
                chosen = explicit
            elif not call_id(existing) and not (
                call_name(existing) and delta_name and call_name(existing) != delta_name
            ):
                chosen = explicit
            else:
                chosen = new_slot()
                if collided is not None:
                    collided.add(explicit)
        else:
            last = last_slot()
            if last is not None and not call_id(last[1]):
                chosen = last[0]
            else:
                chosen = new_slot()
    elif delta_name:
        if explicit is not None:
            existing = tool_calls.get(explicit)
            if existing is None:
                chosen = explicit
            elif call_name(existing):
                chosen = new_slot()
                if collided is not None:
                    collided.add(explicit)
            else:
                chosen = explicit
        else:
            last = last_slot()
            if last is None:
                chosen = 0
            elif call_name(last[1]):
                chosen = new_slot()
            else:
                chosen = last[0]
    elif explicit is not None and explicit not in tool_calls:
        chosen = explicit
    elif (
        explicit is not None
        and explicit in tool_calls
        and not (collided is not None and explicit in collided)
    ):
        chosen = explicit
    elif tool_calls:
        last = last_slot()
        chosen = last[0] if last is not None else 0
    else:
        chosen = explicit if explicit is not None else 0

    # Reinserting moves the slot to the end, marking it most recently touched.
    call = tool_calls.pop(chosen, None)
    if not isinstance(call, dict):
        call = {"id": "", "function": {"name": "", "arguments": ""}}
    if not isinstance(call.get("function"), dict):
        call["function"] = {"name": "", "arguments": ""}
    call["function"].setdefault("name", "")
    call["function"].setdefault("arguments", "")
    tool_calls[chosen] = call
    if delta_id:
        call["id"] = delta_id
    if not isinstance(function_raw, dict):
        return
    # The name arrives whole in the first delta of a call, so it is set once.
    if delta_name and not call["function"]["name"]:
        call["function"]["name"] = delta_name
    arguments = function_raw.get("arguments")
    if isinstance(arguments, str):
        if not isinstance(call["function"].get("arguments"), str):
            call["function"]["arguments"] = ""
        call["function"]["arguments"] += arguments


def _data_from_events(body: str) -> dict[str, Any]:
    """Rebuild a chat completion from the deltas of a streamed answer."""
    content: list[str] = []
    reasoning: dict[str, list[str]] = {}
    tool_calls: dict[int, dict[str, Any]] = _ToolCallSlots()
    finish_reason = ""
    usage: dict[str, Any] | None = None
    for _event, data in iter_sse(body):
        if data.strip() == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError:
            continue
        if not isinstance(chunk, dict):
            continue
        if chunk.get("error"):
            raise _stream_error(chunk["error"])
        if isinstance(chunk.get("usage"), dict):
            usage = chunk["usage"]
        choices = chunk.get("choices")
        if not isinstance(choices, list):
            continue
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            if choice.get("error"):
                raise _stream_error(choice["error"])
            delta = choice.get("delta")
            if not isinstance(delta, dict):
                delta = {}
            if delta.get("error"):
                raise _stream_error(delta["error"])
            text = delta.get("content")
            if isinstance(text, str):
                content.append(text)
            for key in ("reasoning_content", "reasoning", "thinking"):
                value = delta.get(key)
                if isinstance(value, str):
                    reasoning.setdefault(key, []).append(value)
            calls = delta.get("tool_calls")
            if isinstance(calls, list):
                for call in calls:
                    _merge_tool_call(tool_calls, call)
            if choice.get("finish_reason"):
                finish_reason = str(choice["finish_reason"])
    message: dict[str, Any] = {"content": "".join(content)}
    for key, parts in reasoning.items():
        message[key] = "".join(parts)
    if tool_calls:
        message["tool_calls"] = [tool_calls[index] for index in sorted(tool_calls)]
    return {
        "choices": [{"message": message, "finish_reason": finish_reason}],
        "usage": usage,
    }


def _openai_payload(response: Any) -> dict[str, Any]:
    """Return the completion, assembled from SSE or as plain JSON."""
    if not is_event_stream(response):
        # A router that ignored stream (or a non-streaming retry) answers with
        # the usual JSON body.
        return response.json()
    return _data_from_events(event_stream_text(response))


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
    # Stream the answer so a stopped turn closes the connection while the
    # model is still generating, instead of paying for the whole reply.
    payload["stream"] = True
    # Native OpenAI reports token counts in a stream only when asked, and the
    # compatible routers that follow the spec accept the same option.
    payload["stream_options"] = {"include_usage": True}
    response = provider_post(
        f"{base_url}/chat/completions",
        headers=headers,
        json=payload,
        timeout=90,
    )
    if response.status_code in {400, 422}:
        # An endpoint that predates streaming (or stream_options) rejects the
        # request; ask for the plain JSON answer instead of failing the turn.
        payload.pop("stream_options", None)
        payload.pop("stream", None)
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
    data = _openai_payload(response)
    if isinstance(data, dict) and data.get("error"):
        raise _stream_error(data["error"])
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
            if not name:
                continue
            arguments_raw = fn.get("arguments", "{}")
            if arguments_raw is None or (
                isinstance(arguments_raw, str) and not arguments_raw.strip()
            ):
                arguments = {}
            elif isinstance(arguments_raw, dict):
                arguments = arguments_raw
            elif isinstance(arguments_raw, str):
                try:
                    parsed_arguments = json.loads(arguments_raw)
                except json.JSONDecodeError:
                    raise ProviderEmptyResponse(
                        f"OpenAI tool call arguments were truncated or invalid for {name} (finishReason={finish_reason or 'none'})",
                        finish_reason,
                    ) from None
                if not isinstance(parsed_arguments, dict):
                    raise ProviderEmptyResponse(
                        f"OpenAI tool call arguments were not a JSON object for {name} (finishReason={finish_reason or 'none'})",
                        finish_reason,
                    )
                arguments = parsed_arguments
            else:
                raise ProviderEmptyResponse(
                    f"OpenAI tool call arguments were not a JSON object for {name} (finishReason={finish_reason or 'none'})",
                    finish_reason,
                )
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
