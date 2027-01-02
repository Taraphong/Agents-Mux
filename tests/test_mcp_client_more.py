"""Edge cases for the stdio and HTTP MCP transport clients."""

import queue
import subprocess
from types import SimpleNamespace

import pytest

from core.mcp import client as client_module
from core.mcp.client import (
    MAX_TOOL_LIST,
    HttpMcpClient,
    StdioMcpClient,
    create_client,
    kill_process_tree,
)
from core.mcp.protocol import McpError


def test_kill_process_tree_falls_back_to_process_kill_and_ignores_wait_errors(
    monkeypatch,
):
    killed = []

    class FakeProcess:
        pid = 123

        def kill(self):
            killed.append(True)

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("cmd", timeout)

    fake = FakeProcess()
    monkeypatch.setattr(
        client_module.os,
        "killpg",
        lambda pid, sig: (_ for _ in ()).throw(ProcessLookupError()),
    )
    kill_process_tree(fake)
    assert killed == [True]

    def broken_kill():
        raise OSError("gone")

    fake.kill = broken_kill  # type: ignore[method-assign]
    kill_process_tree(fake)


def test_kill_process_tree_ignores_wait_os_error(monkeypatch):
    monkeypatch.setattr(client_module.os, "killpg", lambda pid, sig: None)

    class FakeProcess:
        pid = 5

        def wait(self, timeout=None):
            raise OSError("gone")

    kill_process_tree(FakeProcess())


def test_stdio_start_requires_a_command_and_reports_start_failures(monkeypatch):
    with pytest.raises(McpError) as caught:
        StdioMcpClient({"command": ""}).start()
    assert caught.value.category == "config"

    def failing_popen(*args, **kwargs):
        raise OSError("missing binary")

    monkeypatch.setattr(client_module.subprocess, "Popen", failing_popen)
    with pytest.raises(McpError) as caught:
        StdioMcpClient({"command": "nope"}).start()
    assert caught.value.category == "config"
    assert "OSError" in caught.value.message


def test_stdio_enqueue_returns_when_full_and_closed_or_process_gone():
    client = StdioMcpClient({"command": "x"})
    messages: queue.Queue[str | None] = queue.Queue(maxsize=1)
    messages.put_nowait("full")
    client._closed = True
    client._enqueue(messages, "new")
    client._closed = False
    client._process = None
    client._enqueue(messages, "new")


def test_stdio_read_loop_handles_missing_process_and_read_errors():
    client = StdioMcpClient({"command": "x"})
    client._process = None
    client._read_loop()
    assert client._eof.is_set()
    assert client._messages.get_nowait() is None

    class BrokenStdout:
        def readline(self, size=-1):
            raise OSError("read failed")

    client._process = SimpleNamespace(stdout=BrokenStdout())
    client._messages = queue.Queue(maxsize=8)
    client._eof = client_module.threading.Event()
    client._read_loop()
    assert client._eof.is_set()


def test_stdio_write_reports_not_running_and_closed_input():
    client = StdioMcpClient({"command": "x"})
    client._process = None
    with pytest.raises(McpError) as caught:
        client._write({"jsonrpc": "2.0"})
    assert caught.value.category == "protocol"

    class BrokenStdin:
        def write(self, data):
            raise BrokenPipeError()

    client._process = SimpleNamespace(stdin=BrokenStdin())
    with pytest.raises(McpError) as caught:
        client._write({"jsonrpc": "2.0"})
    assert caught.value.category == "protocol"


def test_stdio_wait_for_response_reports_timeout_exit_and_bad_messages():
    client = StdioMcpClient({"command": "x"})
    client.timeout = 0
    with pytest.raises(McpError) as caught:
        client._wait_for_response(1)
    assert caught.value.category == "timeout"

    client.timeout = 5
    client._eof = client_module.threading.Event()
    client._messages = queue.Queue()
    client._process = SimpleNamespace(poll=lambda: 0)
    with pytest.raises(McpError) as caught:
        client._wait_for_response(1)
    assert caught.value.category == "protocol"
    assert "exited unexpectedly" in caught.value.message

    client._messages = queue.Queue()
    client._process = None
    client._eof = client_module.threading.Event()
    client._eof.set()
    with pytest.raises(McpError) as caught:
        client._wait_for_response(1)
    assert "closed the connection" in caught.value.message

    client._eof = client_module.threading.Event()
    client._messages = queue.Queue()
    client._messages.put_nowait("not json")
    client._messages.put_nowait('{"jsonrpc":"2.0","id":2,"result":{}}')
    client._messages.put_nowait(
        '{"jsonrpc":"2.0","id":1,"error":{"code":-1,"message":"bad"}}'
    )
    with pytest.raises(McpError):
        client._wait_for_response(1)

    client._messages = queue.Queue()
    client._messages.put_nowait('{"jsonrpc":"2.0","id":1}')
    with pytest.raises(McpError) as caught:
        client._wait_for_response(1)
    assert "no result" in caught.value.message

    client._messages = queue.Queue()
    client._messages.put_nowait('{"jsonrpc":"2.0","id":1,"result":"ok"}')
    assert client._wait_for_response(1)["result"] == "ok"


def test_stdio_notify_and_request_timeout_restarts_cleanup(monkeypatch):
    client = StdioMcpClient({"command": "x"})
    written = []
    monkeypatch.setattr(client, "start", lambda: None)
    monkeypatch.setattr(client, "_write", lambda payload: written.append(payload))
    client.notify("notifications/initialized", {"a": 1})
    assert written and written[0]["method"] == "notifications/initialized"

    monkeypatch.setattr(
        client,
        "_wait_for_response",
        lambda request_id: (_ for _ in ()).throw(McpError("timeout", "slow")),
    )
    stopped = []
    monkeypatch.setattr(client, "_stop_process", lambda: stopped.append(True))
    with pytest.raises(McpError):
        client.request("tools/list")
    assert stopped == [True]


def test_stdio_list_tools_paginates_caps_and_stops_on_repeated_cursor(monkeypatch):
    client = StdioMcpClient({"command": "x"})
    pages = [
        {
            "tools": [
                {"name": "one", "description": "", "inputSchema": {"type": "object"}}
            ],
            "nextCursor": "c1",
        },
        {
            "tools": [
                {"name": "two", "description": "", "inputSchema": {"type": "object"}}
            ],
            "nextCursor": "c1",
        },
    ]
    monkeypatch.setattr(client, "request", lambda method, params=None: pages.pop(0))
    names = [tool["name"] for tool in client.list_tools()]
    assert names == ["one", "two"]

    many = {
        "tools": [
            {"name": f"t{i}", "description": "", "inputSchema": {"type": "object"}}
            for i in range(MAX_TOOL_LIST)
        ]
    }
    monkeypatch.setattr(client, "request", lambda method, params=None: many)
    assert len(client.list_tools()) == MAX_TOOL_LIST


def test_stdio_stop_and_close_handle_broken_pipe_exited_and_running_processes(
    monkeypatch,
):
    client = StdioMcpClient({"command": "x"})

    class BrokenStdin:
        def close(self):
            raise OSError("closed")

    killed = []
    monkeypatch.setattr(client_module, "kill_process_tree", lambda p: killed.append(p))
    client._process = SimpleNamespace(stdin=BrokenStdin(), poll=lambda: None)
    client.close()
    assert len(killed) == 1

    client._closed = True
    client._process = SimpleNamespace(stdin=None, poll=lambda: None)
    client.close()
    assert len(killed) == 2

    client2 = StdioMcpClient({"command": "x"})
    client2._closed = False
    client2._process = SimpleNamespace(stdin=BrokenStdin(), poll=lambda: 1)
    client2._process.wait = lambda timeout=None: (_ for _ in ()).throw(
        subprocess.TimeoutExpired("cmd", timeout)
    )
    client2._reader = SimpleNamespace(
        is_alive=lambda: True, join=lambda timeout=None: None
    )
    client2.close()
    assert len(killed) == 3


def test_stdio_initialize_timeout_stops_process(monkeypatch):
    client = StdioMcpClient({"command": "x"})
    monkeypatch.setattr(client, "start", lambda: None)
    monkeypatch.setattr(client, "_write", lambda payload: None)
    monkeypatch.setattr(
        client,
        "_wait_for_response",
        lambda request_id: (_ for _ in ()).throw(McpError("timeout", "slow")),
    )
    stopped = []
    monkeypatch.setattr(client, "_stop_process", lambda: stopped.append(True))
    with pytest.raises(McpError):
        client.initialize()
    assert stopped == [True]


class _FakeResponse:
    def __init__(self, status=200, headers=None, chunks=(), body=None):
        self.status_code = status
        self.headers = headers or {}
        self._chunks = chunks
        self._body = body
        self.closed = False

    def iter_content(self, chunk_size=8192):
        yield from self._chunks

    def close(self):
        self.closed = True


def test_http_post_validates_url_and_classifies_request_failures(monkeypatch):
    client = HttpMcpClient({"url": "http://example.test/mcp"})
    with pytest.raises(McpError) as caught:
        client._post({"id": 1}, True)
    assert caught.value.category == "config"

    client = HttpMcpClient({"url": "https://example.test/mcp", "timeout_seconds": 2})
    monkeypatch.setattr(
        client_module.requests,
        "post",
        lambda *a, **k: (_ for _ in ()).throw(client_module.requests.Timeout()),
    )
    with pytest.raises(McpError) as caught:
        client._post({"id": 1}, True)
    assert caught.value.category == "timeout"

    monkeypatch.setattr(
        client_module.requests,
        "post",
        lambda *a, **k: (_ for _ in ()).throw(client_module.requests.ConnectionError()),
    )
    with pytest.raises(McpError) as caught:
        client._post({"id": 1}, True)
    assert caught.value.category == "protocol"


def test_http_post_parses_json_and_rejects_non_message_json(monkeypatch):
    response = _FakeResponse(
        headers={"Content-Type": "application/json"},
        chunks=[b'{"jsonrpc":"2.0","id":1,"result":{}}'],
    )
    monkeypatch.setattr(
        client_module.requests, "post", lambda *args, **kwargs: response
    )
    client = HttpMcpClient({"url": "https://example.test/mcp"})
    message = client._post({"id": 1}, True)
    assert message["result"] == {}
    assert response.closed

    response = _FakeResponse(
        headers={"Content-Type": "application/json"},
        chunks=[b"[1, 2]"],
    )
    monkeypatch.setattr(
        client_module.requests, "post", lambda *args, **kwargs: response
    )
    with pytest.raises(McpError) as caught:
        client._post({"id": 1}, True)
    assert "invalid JSON-RPC" in caught.value.message


def test_http_bounded_body_skips_empty_chunks_and_result_checks():
    response = _FakeResponse(chunks=[b"", b"{}", b""])
    assert HttpMcpClient._bounded_body(response) == b"{}"

    with pytest.raises(McpError) as caught:
        HttpMcpClient._result({"jsonrpc": "2.0", "id": 2, "result": {}}, 1)
    assert "id does not match" in caught.value.message
    with pytest.raises(McpError) as caught:
        HttpMcpClient._result({"jsonrpc": "2.0", "id": 1}, 1)
    assert "no result" in caught.value.message
    with pytest.raises(McpError):
        HttpMcpClient._result(
            {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "bad"}}, 1
        )


def test_http_request_without_response_body_is_rejected(monkeypatch):
    client = HttpMcpClient({"url": "https://example.test/mcp"})
    monkeypatch.setattr(client, "_post", lambda payload, expect: None)
    with pytest.raises(McpError) as caught:
        client.request("tools/list")
    assert "no response" in caught.value.message


def test_http_list_tools_caps_pages_and_handles_repeated_cursor(monkeypatch):
    client = HttpMcpClient({"url": "https://example.test/mcp"})
    pages = [
        {
            "tools": [
                {"name": "one", "description": "", "inputSchema": {"type": "object"}}
            ],
            "nextCursor": "c1",
        },
        {
            "tools": [
                {"name": "two", "description": "", "inputSchema": {"type": "object"}}
            ],
            "nextCursor": "c1",
        },
    ]
    monkeypatch.setattr(client, "request", lambda method, params=None: pages.pop(0))
    assert [tool["name"] for tool in client.list_tools()] == ["one", "two"]

    many = {
        "tools": [
            {"name": f"t{i}", "description": "", "inputSchema": {"type": "object"}}
            for i in range(MAX_TOOL_LIST)
        ]
    }
    monkeypatch.setattr(client, "request", lambda method, params=None: many)
    assert len(client.list_tools()) == MAX_TOOL_LIST


def test_http_close_ignores_delete_errors_and_is_idempotent(monkeypatch):
    client = HttpMcpClient({"url": "https://example.test/mcp"})
    client.session_id = "sess"
    monkeypatch.setattr(
        client_module.requests,
        "delete",
        lambda *a, **k: (_ for _ in ()).throw(client_module.requests.ConnectionError()),
    )
    client.close()
    client.close()

    client2 = HttpMcpClient({"url": "not a url"})
    client2.session_id = "sess"
    client2.close()


def test_create_client_builds_the_transport_by_name():
    http = create_client({"transport": "http", "url": "https://example.test/mcp"})
    assert isinstance(http, HttpMcpClient)
    stdio = create_client({"transport": "stdio", "command": "x"})
    assert isinstance(stdio, StdioMcpClient)
