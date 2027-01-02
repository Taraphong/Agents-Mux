"""Edge-case tests for the OpenAI-compatible provider client."""

import json
from typing import Any

import pytest
import requests

from core.provider_clients import openai as openai_client
from core.providers import ProviderEmptyResponse


def _response(
    payload: Any, status: int = 200, content_type: str = "application/json"
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.headers["Content-Type"] = content_type
    response._content = (
        payload.encode("utf-8")
        if isinstance(payload, str)
        else json.dumps(payload).encode("utf-8")
    )
    return response


def _settings(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "provider": "openai",
        "model": "test-model",
        "base_url": "https://api.example.com/v1",
        "max_tokens": 64,
        "temperature": 0.5,
        "top_p": 1.0,
        "thinking_level": "off",
    }
    data.update(overrides)
    return data


def _call(monkeypatch: Any, response: Any, settings: Any = None, tools=None):
    monkeypatch.setattr(openai_client, "get_api_key", lambda *args, **kwargs: "sk-test")
    monkeypatch.setattr(
        openai_client,
        "get_base_url",
        lambda *args, **kwargs: "https://api.example.com/v1",
    )
    monkeypatch.setattr(
        openai_client, "provider_post", lambda *args, **kwargs: response
    )
    return openai_client._call_openai_impl(
        [{"role": "user", "content": "hi"}],
        settings or _settings(),
        tools,
    )


def test_stream_error_formats_text_dict_and_missing_error():
    assert str(openai_client._stream_error("boom")) == "OpenAI stream error: boom"
    error = openai_client._stream_error({"detail": "slow down", "status": 429})
    assert "code=429" in str(error)
    assert "slow down" in str(error)
    assert str(openai_client._stream_error(None)) == "OpenAI stream error: unknown"


def test_merge_tool_call_ignores_non_dict_and_normalizes_bad_slots():
    calls: dict[int, Any] = {}
    openai_client._merge_tool_call(calls, "bad")
    assert calls == {}

    calls = {0: "not-a-dict"}
    openai_client._merge_tool_call(calls, {"id": "call_1", "function": "bad"})
    assert calls[0]["id"] == "call_1"
    assert calls[0]["function"] == {"name": "", "arguments": ""}


def test_merge_tool_call_handles_arguments_and_missing_index():
    slots = openai_client._ToolCallSlots()
    slots[0] = {"id": "", "function": {"name": "f", "arguments": 123}}
    openai_client._merge_tool_call(slots, {"index": 0, "function": {"arguments": "{}"}})
    assert slots[0]["function"]["arguments"] == "{}"

    ignored: dict[int, Any] = {}
    openai_client._merge_tool_call(
        ignored, {"index": 0, "function": {"arguments": ["not", "a", "string"]}}
    )
    assert ignored[0]["function"]["arguments"] == ""

    fresh: dict[int, Any] = {}
    openai_client._merge_tool_call(fresh, {"index": 3, "function": {"arguments": "{}"}})
    assert 3 in fresh

    no_index: dict[int, Any] = {}
    openai_client._merge_tool_call(no_index, {"function": {"arguments": "{}"}})
    assert 0 in no_index


def test_merge_tool_call_handles_id_and_name_collisions():
    slots = openai_client._ToolCallSlots()
    openai_client._merge_tool_call(
        slots,
        {"index": 0, "id": "call_1", "function": {"name": "foo", "arguments": '{"a":'}},
    )
    openai_client._merge_tool_call(
        slots, {"index": 0, "id": "call_2", "function": {"arguments": "1}"}}
    )
    assert 0 in slots.collided_indices
    assert [slots[index]["id"] for index in sorted(slots)] == ["call_1", "call_2"]

    named = openai_client._ToolCallSlots()
    openai_client._merge_tool_call(named, {"index": 0, "function": {"name": "foo"}})
    openai_client._merge_tool_call(named, {"index": 0, "function": {"name": "bar"}})
    assert 0 in named.collided_indices and len(named) == 2

    unnamed: dict[int, Any] = {}
    openai_client._merge_tool_call(
        unnamed, {"index": 0, "function": {"arguments": "{}"}}
    )
    openai_client._merge_tool_call(unnamed, {"index": 0, "function": {"name": "bar"}})
    assert list(unnamed) == [0]
    assert unnamed[0]["function"]["name"] == "bar"

    auto: dict[int, Any] = {}
    openai_client._merge_tool_call(auto, {"id": "call_1", "function": {"name": "foo"}})
    openai_client._merge_tool_call(
        auto, {"function": {"name": "bar", "arguments": "{}"}}
    )
    assert len(auto) == 2

    auto2: dict[int, Any] = {}
    openai_client._merge_tool_call(auto2, {"function": {"arguments": "{}"}})
    openai_client._merge_tool_call(auto2, {"function": {"name": "bar"}})
    assert list(auto2) == [0]
    assert auto2[0]["function"]["name"] == "bar"


def test_openai_payload_skips_malformed_stream_events():
    body = (
        "data: not json\n\n"
        "data: [1, 2]\n\n"
        'data: {"choices": "bad"}\n\n'
        'data: {"choices": ["not-a-dict", {"delta": "bad", "finish_reason": "stop"}]}\n\n'
        'data: {"usage": {"total_tokens": 1}}\n\n'
        "data: [DONE]\n\n"
    )
    data = openai_client._openai_payload(
        _response(body, content_type="text/event-stream")
    )
    assert data["choices"][0]["message"]["content"] == ""
    assert data["choices"][0]["finish_reason"] == "stop"
    assert data["usage"] == {"total_tokens": 1}


def test_openai_requires_base_url_and_api_key(monkeypatch):
    monkeypatch.setattr(openai_client, "get_api_key", lambda *args, **kwargs: "sk-test")
    monkeypatch.setattr(openai_client, "get_base_url", lambda *args, **kwargs: "")
    with pytest.raises(RuntimeError):
        openai_client._call_openai_impl(
            [{"role": "user", "content": "hi"}], _settings()
        )

    monkeypatch.setattr(
        openai_client,
        "get_base_url",
        lambda *args, **kwargs: "https://api.example.com/v1",
    )
    monkeypatch.setattr(openai_client, "get_api_key", lambda *args, **kwargs: "")
    with pytest.raises(RuntimeError, match="No API key is configured"):
        openai_client._call_openai_impl(
            [{"role": "user", "content": "hi"}], _settings()
        )


def test_openai_sends_tools_and_reasoning_settings(monkeypatch):
    captured: dict[str, Any] = {}

    def fake_post(url: str, **kwargs: Any) -> requests.Response:
        captured["url"] = url
        captured.update(kwargs)
        return _response(
            {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {},
            }
        )

    monkeypatch.setattr(openai_client, "get_api_key", lambda *args, **kwargs: "sk-test")
    monkeypatch.setattr(
        openai_client,
        "get_base_url",
        lambda *args, **kwargs: "https://api.example.com/v1",
    )
    monkeypatch.setattr(openai_client, "is_openai_reasoning_model", lambda *args: True)
    monkeypatch.setattr(openai_client, "rejects_sampling_params", lambda *args: False)
    monkeypatch.setattr(openai_client, "provider_post", fake_post)
    tools = [
        {
            "name": "run_command",
            "description": "run a command",
            "parameters": {"type": "object"},
        }
    ]

    reply = openai_client._call_openai_impl(
        [{"role": "user", "content": "hi"}],
        _settings(thinking_level="high"),
        tools,
    )

    assert reply.text == "ok"
    payload = captured["json"]
    assert payload["tools"] == [{"type": "function", "function": tools[0]}]
    assert payload["tool_choice"] == "auto"
    assert payload["max_completion_tokens"] == 64
    assert "max_tokens" not in payload
    assert payload["temperature"] == 0.5
    assert payload["top_p"] == 1.0
    assert payload["reasoning_effort"] == "high"
    assert captured["headers"] == {"Authorization": "Bearer sk-test"}


def test_openai_omits_sampling_fields_when_rejected(monkeypatch):
    captured: dict[str, Any] = {}

    def fake_post(url: str, **kwargs: Any) -> requests.Response:
        captured.update(kwargs)
        return _response(
            {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {},
            }
        )

    monkeypatch.setattr(openai_client, "get_api_key", lambda *args, **kwargs: "sk-test")
    monkeypatch.setattr(
        openai_client,
        "get_base_url",
        lambda *args, **kwargs: "https://api.example.com/v1",
    )
    monkeypatch.setattr(openai_client, "rejects_sampling_params", lambda *args: True)
    monkeypatch.setattr(openai_client, "provider_post", fake_post)

    openai_client._call_openai_impl(
        [{"role": "user", "content": "hi"}], _settings(model="o3-mini")
    )

    payload = captured["json"]
    assert "temperature" not in payload
    assert "top_p" not in payload


def test_openai_rejects_redirect_response(monkeypatch):
    with pytest.raises(RuntimeError, match="redirect"):
        _call(monkeypatch, _response({}, status=302))


def test_openai_reports_json_error_body(monkeypatch):
    response = _response({"error": {"message": "quota exceeded", "code": "429"}})
    with pytest.raises(RuntimeError, match="quota exceeded"):
        _call(monkeypatch, response)


def test_openai_skips_bad_tool_calls_and_accepts_dict_arguments(monkeypatch):
    payload = {
        "choices": [
            {
                "message": {
                    "content": "ok",
                    "tool_calls": [
                        "not a dict",
                        {"id": "x"},
                        {"id": "y", "function": {"name": ""}},
                        {
                            "id": "z",
                            "function": {"name": "read", "arguments": {"path": "a"}},
                        },
                        {"id": "w", "function": {"name": "run", "arguments": None}},
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {},
    }
    reply = _call(monkeypatch, _response(payload))
    assert reply.tool_calls == [
        {"id": "z", "name": "read", "arguments": {"path": "a"}},
        {"id": "w", "name": "run", "arguments": {}},
    ]


def test_openai_rejects_non_object_tool_arguments(monkeypatch):
    payload = {
        "choices": [
            {
                "message": {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "a",
                            "function": {"name": "read", "arguments": [1]},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {},
    }
    with pytest.raises(ProviderEmptyResponse):
        _call(monkeypatch, _response(payload))


def test_openai_rejects_empty_choices_and_empty_message(monkeypatch):
    for payload in (
        {"choices": [], "usage": {}},
        {
            "choices": [
                {"message": {"content": "", "tool_calls": []}, "finish_reason": "stop"}
            ],
            "usage": {},
        },
    ):
        with pytest.raises(ProviderEmptyResponse):
            _call(monkeypatch, _response(payload))
