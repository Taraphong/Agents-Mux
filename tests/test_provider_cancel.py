"""Provider requests stop when their turn is cancelled.

A stopped turn must not leave the provider working on an answer nobody will
read: the body is read in chunks and the connection is shut down as soon as the
turn's cancel check flips.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from core.providers import PROVIDER_CANCEL, ProviderCancelled, provider_post


class _ProviderHandler(BaseHTTPRequestHandler):
    """Answer fast, or send a partial body and keep the request open."""

    def do_POST(self) -> None:  # noqa: N802 - the base class names it this way
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = b'{"answer": "ready"}'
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
