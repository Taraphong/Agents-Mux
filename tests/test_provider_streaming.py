"""Providers are asked to stream, and the pieces rebuild the answer.

Stop closes the connection while the model is still generating, so every
provider call has to reassemble text, tool calls, thinking blocks and usage
from server-sent events instead of reading one JSON body.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
import requests

import core.providers as providers_module
from core.provider_clients import anthropic as anthropic_client
from core.provider_clients import gemini as gemini_client
from core.provider_clients import openai as openai_client
from core.providers import (
    PROVIDER_CANCEL,
    ProviderCancelled,
    ProviderEmptyResponse,
    call_openai,
)


def _response(body: Any, content_type: str = "text/event-stream") -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response.headers["Content-Type"] = content_type
    response._content = (
        body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode()
    )
    return response


def _sse(*events: str) -> str:
    return "".join(f"{event}\n\n" for event in events)


def test_openai_stream_rebuilds_text_tools_reasoning_and_usage() -> None:
    body = _sse(
        'data: {"choices":[{"delta":{"role":"assistant","content":"Hel"}}]}',
        'data: {"choices":[{"delta":{"content":"lo","reasoning_content":"think"}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1",'
        '"function":{"name":"read_file","arguments":"{\\"path\\":"}}]}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
        '"function":{"arguments":"\\"notes.md\\"}"}}]}}]}',
        'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}',
        'data: {"choices":[],"usage":{"prompt_tokens":11,"completion_tokens":7,'
        '"total_tokens":18}}',
        "data: [DONE]",
    )

    data = openai_client._openai_payload(_response(body))
    message = data["choices"][0]["message"]

    assert message["content"] == "Hello"
    assert message["reasoning_content"] == "think"
    call = message["tool_calls"][0]
    assert call["id"] == "call_1"
    assert call["function"]["name"] == "read_file"
    assert json.loads(call["function"]["arguments"]) == {"path": "notes.md"}
    assert data["choices"][0]["finish_reason"] == "tool_calls"
    assert data["usage"]["total_tokens"] == 18


def test_openai_leaves_a_plain_json_answer_alone() -> None:
    answer = {
        "choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
        "usage": {"total_tokens": 2},
    }

    data = openai_client._openai_payload(_response(answer, "application/json"))

    assert data == answer


def test_anthropic_stream_rebuilds_thinking_blocks_and_tool_input() -> None:
    body = _sse(
        "event: message_start",
        'data: {"type":"message_start","message":{"usage":'
        '{"input_tokens":10,"output_tokens":1}}}',
        "event: content_block_start",
        'data: {"type":"content_block_start","index":0,'
        '"content_block":{"type":"thinking","thinking":""}}',
        "event: content_block_delta",
        'data: {"type":"content_block_delta","index":0,'
        '"delta":{"type":"thinking_delta","thinking":"plan"}}',
        "event: content_block_delta",
        'data: {"type":"content_block_delta","index":0,'
        '"delta":{"type":"signature_delta","signature":"sig-1"}}',
        "event: content_block_stop",
        'data: {"type":"content_block_stop","index":0}',
        "event: content_block_start",
        'data: {"type":"content_block_start","index":1,'
        '"content_block":{"type":"text","text":""}}',
        "event: content_block_delta",
        'data: {"type":"content_block_delta","index":1,'
        '"delta":{"type":"text_delta","text":"Hi"}}',
        "event: content_block_start",
        'data: {"type":"content_block_start","index":2,'
        '"content_block":{"type":"tool_use","id":"toolu_1",'
        '"name":"read_file","input":{}}}',
        "event: content_block_delta",
        'data: {"type":"content_block_delta","index":2,'
        '"delta":{"type":"input_json_delta","partial_json":"{\\"path\\": \\"a"}}',
        "event: content_block_delta",
        'data: {"type":"content_block_delta","index":2,'
        '"delta":{"type":"input_json_delta","partial_json":".md\\"}"}}',
        "event: content_block_stop",
        'data: {"type":"content_block_stop","index":2}',
        "event: message_delta",
        'data: {"type":"message_delta","delta":{"stop_reason":"tool_use"},'
        '"usage":{"output_tokens":9}}',
    )

    data = anthropic_client._anthropic_payload(_response(body))
    thinking, text, tool_use = data["content"]

    assert thinking == {"type": "thinking", "thinking": "plan", "signature": "sig-1"}
    assert text == {"type": "text", "text": "Hi"}
    assert tool_use["type"] == "tool_use"
    assert tool_use["id"] == "toolu_1"
    assert tool_use["name"] == "read_file"
    assert tool_use["input"] == {"path": "a.md"}
    assert data["usage"] == {"input_tokens": 10, "output_tokens": 9}
    assert data["stop_reason"] == "tool_use"


def test_gemini_stream_merges_parts_thoughts_and_function_calls() -> None:
    body = _sse(
        'data: {"candidates":[{"content":{"parts":[{"text":"Hel"}]}}]}',
        'data: {"candidates":[{"content":{"parts":[{"text":"plan","thought":true}]}}]}',
        'data: {"candidates":[{"content":{"parts":[{"text":"lo"}]}}]}',
        'data: {"candidates":[{"content":{"parts":[{"functionCall":'
        '{"name":"read_file","args":{"path":"a.md"}},"thoughtSignature":"xyz"}]},'
        '"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":5,'
        '"candidatesTokenCount":4,"totalTokenCount":9}}',
    )

    data = gemini_client._gemini_payload(_response(body))
    candidate = data["candidates"][0]
    parts = candidate["content"]["parts"]

    assert parts[0] == {"text": "plan", "thought": True}
    assert parts[1] == {"text": "Hello"}
    assert parts[2]["functionCall"] == {
        "name": "read_file",
        "args": {"path": "a.md"},
    }
    assert parts[2]["thoughtSignature"] == "xyz"
    assert candidate["finishReason"] == "STOP"
    assert data["usageMetadata"]["totalTokenCount"] == 9


def test_gemini_json_chunk_array_is_merged_as_well() -> None:
    chunks = [
        {"candidates": [{"content": {"parts": [{"text": "Hi"}]}}]},
        {
            "candidates": [{"content": {"parts": [{"text": " there"}]}}],
            "usageMetadata": {"totalTokenCount": 3},
        },
    ]

    data = gemini_client._gemini_payload(
        _response(chunks, "application/json; charset=utf-8")
    )

    assert data["candidates"][0]["content"]["parts"] == [{"text": "Hi there"}]
    assert data["usageMetadata"]["totalTokenCount"] == 3


def _event(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}"


def test_openai_no_index_tool_fragments_assemble_into_one_call() -> None:
    body = _sse(
        _event(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "function": {
                                        "name": "read_file",
                                        "arguments": '{"path":',
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        _event(
            {
                "choices": [
                    {"delta": {"tool_calls": [{"function": {"arguments": '"a.md"'}}]}}
                ]
            }
        ),
        _event(
            {"choices": [{"delta": {"tool_calls": [{"function": {"arguments": "}"}}]}}]}
        ),
        _event({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
        "data: [DONE]",
    )

    data = openai_client._openai_payload(_response(body))
    calls = data["choices"][0]["message"]["tool_calls"]

    assert len(calls) == 1
    assert calls[0]["id"] == "call_1"
    assert calls[0]["function"]["name"] == "read_file"
    assert json.loads(calls[0]["function"]["arguments"]) == {"path": "a.md"}


def test_openai_no_index_late_id_attaches_to_existing_named_call() -> None:
    body = _sse(
        _event(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "read_file",
                                        "arguments": '{"path":',
                                    }
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        _event(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"id": "call_1", "function": {"arguments": '"a.md"}'}}
                            ]
                        }
                    }
                ]
            }
        ),
        _event({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
        "data: [DONE]",
    )

    data = openai_client._openai_payload(_response(body))
    calls = data["choices"][0]["message"]["tool_calls"]

    assert len(calls) == 1
    assert calls[0]["id"] == "call_1"
    assert calls[0]["function"]["name"] == "read_file"
    assert json.loads(calls[0]["function"]["arguments"]) == {"path": "a.md"}


def test_openai_constant_index_with_distinct_ids_yields_two_calls() -> None:
    body = _sse(
        _event(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_1",
                                    "function": {
                                        "name": "foo",
                                        "arguments": '{"a":',
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        _event(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_2",
                                    "function": {
                                        "name": "bar",
                                        "arguments": '{"b":',
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        _event(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "function": {"arguments": "2}"}}
                            ]
                        }
                    }
                ]
            }
        ),
        _event(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_1",
                                    "function": {"arguments": "1}"},
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        "data: [DONE]",
    )

    data = openai_client._openai_payload(_response(body))
    calls = data["choices"][0]["message"]["tool_calls"]

    assert [call["id"] for call in calls] == ["call_1", "call_2"]
    assert [call["function"]["name"] for call in calls] == ["foo", "bar"]
    assert json.loads(calls[0]["function"]["arguments"]) == {"a": 1}
    assert json.loads(calls[1]["function"]["arguments"]) == {"b": 2}


def test_openai_bool_tool_index_is_treated_as_missing() -> None:
    body = _sse(
        _event(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": True,
                                    "id": "call_1",
                                    "function": {
                                        "name": "read_file",
                                        "arguments": '{"path":',
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        _event(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": True, "function": {"arguments": '"a.md"}'}}
                            ]
                        }
                    }
                ]
            }
        ),
        "data: [DONE]",
    )

    data = openai_client._openai_payload(_response(body))
    calls = data["choices"][0]["message"]["tool_calls"]

    assert len(calls) == 1
    assert json.loads(calls[0]["function"]["arguments"]) == {"path": "a.md"}


def test_openai_stream_error_raises_instead_of_returning_partial_text() -> None:
    body = _sse(
        _event({"choices": [{"delta": {"content": "Hel"}}]}),
        _event({"error": {"message": "upstream exploded", "code": 502}}),
        "data: [DONE]",
    )

    with pytest.raises(RuntimeError) as excinfo:
        openai_client._openai_payload(_response(body))

    assert "upstream exploded" in str(excinfo.value)
    assert "502" in str(excinfo.value)


def test_openai_choice_error_raises_instead_of_returning_partial_text() -> None:
    body = _sse(
        _event({"choices": [{"delta": {"content": "Hel"}}]}),
        _event(
            {
                "choices": [
                    {
                        "error": {"message": "choice failed", "code": 503},
                        "delta": {},
                    }
                ]
            }
        ),
        "data: [DONE]",
    )

    with pytest.raises(RuntimeError) as excinfo:
        openai_client._openai_payload(_response(body))

    assert "choice failed" in str(excinfo.value)
    assert "503" in str(excinfo.value)


def test_openai_delta_error_raises_instead_of_returning_partial_text() -> None:
    body = _sse(
        _event({"choices": [{"delta": {"content": "Hel"}}]}),
        _event({"choices": [{"delta": {"error": {"message": "delta failed"}}}]}),
        "data: [DONE]",
    )

    with pytest.raises(RuntimeError, match="delta failed"):
        openai_client._openai_payload(_response(body))


def test_openai_late_id_at_same_index_stays_one_call() -> None:
    body = _sse(
        _event(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "function": {
                                        "name": "read_file",
                                        "arguments": '{"path":',
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        _event(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_1",
                                    "function": {
                                        "name": "read_file",
                                        "arguments": '"a.md"}',
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        ),
        "data: [DONE]",
    )

    data = openai_client._openai_payload(_response(body))
    calls = data["choices"][0]["message"]["tool_calls"]

    assert len(calls) == 1
    assert calls[0]["id"] == "call_1"
    assert json.loads(calls[0]["function"]["arguments"]) == {"path": "a.md"}


def test_gemini_stream_top_level_error_raises() -> None:
    body = _sse(
        _event({"candidates": [{"content": {"parts": [{"text": "Hel"}]}}]}),
        _event(
            {
                "error": {
                    "code": 500,
                    "message": "gemini broke",
                    "status": "INTERNAL",
                }
            }
        ),
    )

    with pytest.raises(RuntimeError) as excinfo:
        gemini_client._gemini_payload(_response(body))

    assert "gemini broke" in str(excinfo.value)
    assert "500" in str(excinfo.value)


def test_anthropic_pending_tool_use_materializes_at_end_of_stream() -> None:
    body = _sse(
        _event(
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "read_file",
                    "input": {},
                },
            }
        ),
        _event(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {
                    "type": "input_json_delta",
                    "partial_json": '{"path":"a.md"}',
                },
            }
        ),
        _event(
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use"},
                "usage": {"output_tokens": 3},
            }
        ),
    )

    data = anthropic_client._anthropic_payload(_response(body))

    assert data["content"][0]["input"] == {"path": "a.md"}
    assert data["stop_reason"] == "tool_use"


def test_anthropic_truncated_tool_input_raises_instead_of_empty_args() -> None:
    body = _sse(
        _event(
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "read_file",
                    "input": {},
                },
            }
        ),
        _event(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {
                    "type": "input_json_delta",
                    "partial_json": '{"path":"a',
                },
            }
        ),
        _event({"type": "content_block_stop", "index": 0}),
        _event(
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use"},
            }
        ),
    )

    with pytest.raises(ProviderEmptyResponse) as excinfo:
        anthropic_client._anthropic_payload(_response(body))

    assert excinfo.value.finish_reason == "tool_use"


def test_gemini_call_sends_key_in_header_not_url(monkeypatch) -> None:
    seen: dict[str, Any] = {}

    def fake_post(url: str, **kwargs: Any) -> requests.Response:
        seen["url"] = url
        seen.update(kwargs)
        return _response(
            _sse(
                _event(
                    {
                        "candidates": [
                            {
                                "content": {"parts": [{"text": "Hello"}]},
                                "finishReason": "STOP",
                            }
                        ]
                    }
                )
            )
        )

    monkeypatch.setattr(gemini_client, "provider_post", fake_post)
    monkeypatch.setattr(gemini_client, "get_api_key", lambda *_a, **_k: "secret-key")
    monkeypatch.setattr(
        gemini_client,
        "get_base_url",
        lambda *_a, **_k: "https://example.invalid/v1beta",
    )

    reply = gemini_client._call_gemini_impl(
        [{"role": "user", "content": "hi"}],
        {
            "model": "gemini-2.5-flash",
            "temperature": 0.5,
            "top_p": 1.0,
            "max_tokens": 10,
            "thinking_level": "off",
        },
    )

    assert reply.text == "Hello"
    assert seen["params"] == {"alt": "sse"}
    assert seen["headers"] == {"x-goog-api-key": "secret-key"}
    assert "secret-key" not in seen["url"]


def test_status_cache_is_bounded(monkeypatch) -> None:
    class FakeResponse:
        status_code = 200
        ok = True

        def json(self) -> dict[str, Any]:
            return {"models": []}

    monkeypatch.setattr(
        providers_module.requests, "get", lambda *_a, **_k: FakeResponse()
    )
    monkeypatch.setattr(providers_module, "get_api_key", lambda *_a, **_k: "g" * 25)
    monkeypatch.setattr(
        providers_module,
        "get_base_url",
        lambda *_a, **_k: "https://example.invalid/v1beta",
    )
    providers_module.STATUS_CACHE.clear()
    try:
        now = time.time()
        for number in range(600):
            providers_module.STATUS_CACHE[f"gemini|{number}"] = (now, "g" * 25, {})

        result = providers_module.provider_key_check(
            "gemini", {"provider": "gemini", "model": "gemini-2.5-flash"}
        )

        assert result["ready"] is True
        assert len(providers_module.STATUS_CACHE) <= 512
        assert "gemini|0" not in providers_module.STATUS_CACHE
    finally:
        providers_module.STATUS_CACHE.clear()


class _ChatHandler(BaseHTTPRequestHandler):
    """Answer with a short SSE stream, or keep one open when the path is slow."""

    seen: list[dict[str, Any]] = []

    def do_POST(self) -> None:  # noqa: N802 - the base class names it this way
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = {}
        _ChatHandler.seen.append(body)
        if "/strict" in self.path:
            self._strict(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n')
        self.wfile.flush()
        if "/slow" in self.path:
            # Still generating when the client stops.
            time.sleep(10)
            return
        self.wfile.write(
            b'data: {"choices":[{"delta":{"content":"lo"},'
            b'"finish_reason":"stop"}]}\n\n'
            b'data: {"choices":[],"usage":{"prompt_tokens":3,'
            b'"completion_tokens":2,"total_tokens":5}}\n\n'
            b"data: [DONE]\n\n"
        )
        self.wfile.flush()

    def _strict(self, body: dict[str, Any]) -> None:
        """Reject the streamed request once, then answer the plain JSON one."""
        if body.get("stream"):
            self._send(400, b'{"error": {"message": "stream is not supported"}}')
            return
        self._send(
            200,
            json.dumps(
                {
                    "choices": [
                        {"message": {"content": "plain"}, "finish_reason": "stop"}
                    ],
                    "usage": {
                        "prompt_tokens": 1,
                        "completion_tokens": 1,
                        "total_tokens": 2,
                    },
                }
            ).encode(),
        )

    def _send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        return


@pytest.fixture()
def chat_server() -> Iterator[str]:
    _ChatHandler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ChatHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _openai_settings(base_url: str) -> dict[str, Any]:
    return {
        "provider": "openai",
        "model": "test-model",
        "base_url": base_url,
        "max_tokens": 64,
        "temperature": 0.5,
        "top_p": 1.0,
        "thinking_level": "off",
    }


def test_call_openai_asks_for_a_stream_and_reports_usage(
    chat_server: str, monkeypatch
) -> None:
    monkeypatch.setattr(openai_client, "get_api_key", lambda *_args, **_kwargs: "")
    reply = call_openai(
        [{"role": "user", "content": "hi"}],
        _openai_settings(f"{chat_server}/v1"),
    )

    assert reply.text == "Hello"
    assert reply.usage is not None
    assert reply.usage["total_tokens"] == 5
    sent = _ChatHandler.seen[0]
    assert sent["stream"] is True
    assert sent["stream_options"] == {"include_usage": True}


def test_call_openai_falls_back_when_the_endpoint_rejects_streaming(
    chat_server: str, monkeypatch
) -> None:
    monkeypatch.setattr(openai_client, "get_api_key", lambda *_args, **_kwargs: "")
    reply = call_openai(
        [{"role": "user", "content": "hi"}],
        _openai_settings(f"{chat_server}/v1/strict"),
    )

    assert reply.text == "plain"
    first, second = _ChatHandler.seen
    assert first["stream"] is True
    # The retry must not carry the streaming keys the endpoint refused.
    assert "stream" not in second
    assert "stream_options" not in second


def test_call_openai_stops_mid_stream(chat_server: str, monkeypatch) -> None:
    monkeypatch.setattr(openai_client, "get_api_key", lambda *_args, **_kwargs: "")
    cancelled = {"value": False}
    token = PROVIDER_CANCEL.set(lambda: cancelled["value"])
    threading.Timer(0.3, lambda: cancelled.__setitem__("value", True)).start()
    started = time.monotonic()
    try:
        with pytest.raises(ProviderCancelled):
            call_openai(
                [{"role": "user", "content": "slow"}],
                _openai_settings(f"{chat_server}/v1/slow"),
            )
    finally:
        PROVIDER_CANCEL.reset(token)

    # The connection is cut instead of waiting the handler's 10 seconds out.
    assert time.monotonic() - started < 3
