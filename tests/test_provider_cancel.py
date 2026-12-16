"""Provider requests stop when their turn is cancelled.

A stopped turn must not leave the provider working on an answer nobody will
read: the body is read in chunks and the connection is shut down as soon as the
turn's cancel check flips. A provider that answers with an error must still have
its body readable, because the route shows that body as the failure reason.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any

import pytest

from core.providers import PROVIDER_CANCEL, ProviderCancelled, provider_post


class _ProviderHandler(BaseHTTPRequestHandler):
    """Answer fast, send an error, or send a partial body and stay open."""

    def do_POST(self) -> None:  # noqa: N802 - the base class names it this way
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.endswith("/error"):
            self._send(500, b'{"error": {"message": "boom"}}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if self.path.endswith("/slow"):
            # A streamed response: the first bytes arrive, the rest never do
            # until the client is gone, like a model still generating.
            self.wfile.write(b'{"answer": "')
            self.wfile.flush()
            time.sleep(10)
            return
        self.wfile.write(b'{"answer": "ready"}')
        self.wfile.flush()

    def _send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def log_message(self, *_args: object) -> None:
        return


@pytest.fixture()
def provider_server() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ProviderHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _chat_settings() -> dict[str, Any]:
    return {
        "provider": "openai",
        "model": "test-model",
        "base_url": "",
        "system_prompt": "",
        "machine_access": True,
        "command_mode": "auto",
        "agent_tool_timeout": 30,
    }


def _patch_chat_route(monkeypatch, provider_type: type[Any]) -> None:
    """Patch the route but keep the real retry/cancellation logic in place."""
    import core.providers

    from routes import index as index_routes

    monkeypatch.setattr(index_routes, "rate_limit_response", lambda *_a, **_k: None)
    monkeypatch.setattr(index_routes, "load_settings", _chat_settings)
    monkeypatch.setattr(index_routes, "build_system_prompt", lambda *_a, **_k: "system")
    monkeypatch.setattr(index_routes, "log_event", lambda *_a, **_k: None)
    monkeypatch.setattr(
        core.providers, "get_provider_class", lambda *_a, **_k: provider_type
    )


def test_stop_closes_a_provider_request_in_flight(provider_server) -> None:
    cancelled = {"value": False}
    token = PROVIDER_CANCEL.set(lambda: cancelled["value"])
    threading.Timer(0.3, lambda: cancelled.__setitem__("value", True)).start()
    started = time.monotonic()
    try:
        with pytest.raises(ProviderCancelled):
            provider_post(f"{provider_server}/slow", json={"model": "x"})
    finally:
        PROVIDER_CANCEL.reset(token)

    # The socket is shut down instead of waiting the server's 10 seconds out.
    assert time.monotonic() - started < 3


def test_a_finished_request_still_returns_its_body(provider_server) -> None:
    response = provider_post(f"{provider_server}/chat/completions", json={"model": "x"})

    assert response.status_code == 200
    assert response.json() == {"answer": "ready"}


def test_a_cancelled_turn_does_not_send_the_request(provider_server) -> None:
    token = PROVIDER_CANCEL.set(lambda: True)
    try:
        with pytest.raises(ProviderCancelled):
            provider_post(f"{provider_server}/chat/completions", json={"model": "x"})
    finally:
        PROVIDER_CANCEL.reset(token)


def test_an_abort_survives_a_response_without_the_private_socket() -> None:
    """A changed urllib3 handle must degrade, not raise in the watchdog."""
    from core import providers as provider_module

    class Raw:
        pass

    class Response:
        raw = Raw()
        closed = False

        def close(self) -> None:
            self.closed = True

    response = Response()
    provider_module._abort_response(response)

    assert response.closed is True


class _FakeSocket:
    """Enough of a socket for the abort helper to shut down."""

    def __init__(self) -> None:
        self.shut = False

    def shutdown(self, _how: int) -> None:
        self.shut = True


class _FakeRaw:
    """A provider body that hands over what it has, like urllib3's read1."""

    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = list(chunks)
        self.calls: list[int] = []
        self.sock = _FakeSocket()
        self._fp = SimpleNamespace(
            fp=SimpleNamespace(raw=SimpleNamespace(_sock=self.sock))
        )

    def read1(self, amt: int, decode_content: bool = True) -> bytes:
        self.calls.append(amt)
        return self.chunks.pop(0) if self.chunks else b""


class _FakeResponse:
    def __init__(self, raw: _FakeRaw) -> None:
        self.raw = raw
        self.headers = {"Content-Type": "text/event-stream"}
        self._content = b""
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_events_arrive_without_waiting_for_a_full_buffer(monkeypatch) -> None:
    """An event is readable as soon as it arrives, not once 64 KB has."""
    from core import providers as provider_module

    raw = _FakeRaw([b'data: {"delta": "Hel"}\n\n', b'data: {"delta": "lo"}\n\n'])
    response = _FakeResponse(raw)
    monkeypatch.setattr(
        provider_module.requests, "post", lambda *_args, **_kwargs: response
    )
    token = PROVIDER_CANCEL.set(lambda: False)
    try:
        result = provider_post("https://provider.test/v1/chat/completions")
    finally:
        PROVIDER_CANCEL.reset(token)

    assert result._content == b'data: {"delta": "Hel"}\n\ndata: {"delta": "lo"}\n\n'
    assert raw.calls == [provider_module.PROVIDER_READ_BYTES] * 3
    assert raw.sock.shut is False


def test_a_cancel_ends_the_read_at_the_next_event(monkeypatch) -> None:
    from core import providers as provider_module

    raw = _FakeRaw([b"data: 1\n\n", b"data: 2\n\n"])
    response = _FakeResponse(raw)
    monkeypatch.setattr(
        provider_module.requests, "post", lambda *_args, **_kwargs: response
    )
    seen = {"checks": 0}

    def cancel() -> bool:
        seen["checks"] += 1
        return seen["checks"] > 1

    token = PROVIDER_CANCEL.set(cancel)
    try:
        with pytest.raises(ProviderCancelled):
            provider_post("https://provider.test/v1/chat/completions")
    finally:
        PROVIDER_CANCEL.reset(token)

    # One event was read, then the turn's cancel check ended the loop.
    assert raw.calls == [provider_module.PROVIDER_READ_BYTES]
    assert raw.sock.shut is True


def test_a_turn_cancelled_while_waiting_for_the_provider_answers_409(
    engine, monkeypatch, provider_server
) -> None:
    """The real path: cancel arrives while the provider call is blocked."""
    import app as app_module

    from routes import index as index_routes

    calls = {"count": 0}

    class SlowProvider:
        def __init__(self, _messages, _settings, _tools=None) -> None:
            pass

        def complete(self) -> Any:
            calls["count"] += 1
            response = provider_post(f"{provider_server}/slow", json={"model": "x"})
            return response.json()

    _patch_chat_route(monkeypatch, SlowProvider)
    timer = threading.Timer(
        0.4, index_routes._cancel_agent_turn, args=("turn-waiting",)
    )
    timer.start()
    started = time.monotonic()
    try:
        with app_module.app.test_request_context(
            "/api/chat",
            method="POST",
            json={
                "messages": [{"role": "user", "content": "slow answer"}],
                "turn_id": "turn-waiting",
                "lang": "en",
            },
        ):
            response = index_routes.chat()
    finally:
        timer.cancel()
        index_routes.ACTIVE_AGENT_TURNS.pop("turn-waiting", None)

    body = response.get_json()

    assert response.status_code == 409
    assert body["cancelled"] is True
    assert body["turn_id"] == "turn-waiting"
    # One attempt only: a stopped turn must not retry and spend tokens again.
    assert calls["count"] == 1
    # The request was cut instead of waiting for the slow provider to finish.
    assert time.monotonic() - started < 3


def test_a_provider_error_hides_its_body_from_the_response(
    engine, monkeypatch, provider_server
) -> None:
    import app as app_module

    from routes import index as index_routes

    class ErrorProvider:
        def __init__(self, _messages, _settings, _tools=None) -> None:
            pass

        def complete(self) -> Any:
            response = provider_post(f"{provider_server}/error", json={"model": "x"})
            # The body was consumed by the helper, so the error still carries it.
            response.raise_for_status()
            return response.json()

    _patch_chat_route(monkeypatch, ErrorProvider)
    with app_module.app.test_request_context(
        "/api/chat",
        method="POST",
        json={
            "messages": [{"role": "user", "content": "fail"}],
            "turn_id": "turn-error",
            "lang": "en",
        },
    ):
        response = index_routes.chat()

    body = response.get_json()

    assert response.status_code == 502
    assert (
        body["error"]
        == "The provider returned an error; check the API key and the model"
    )
    assert "boom" not in response.get_data(as_text=True)
