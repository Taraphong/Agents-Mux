"""Transports for talking to one MCP server: stdio and Streamable HTTP.

Both clients speak the same small interface used by the manager:
``initialize()``, ``list_tools()``, ``call_tool(name, arguments)`` and
``close()``. Neither ever logs or raises raw headers, tokens or full response
bodies.
"""

import json
import os
import queue
import signal
import subprocess
import threading
import time
from typing import Any

import requests

from core.mcp.config import MAX_OUTPUT_BYTES, MAX_TOOL_LIST, validate_mcp_url
from core.mcp.protocol import (
    McpError,
    extract_sse_response,
    initialize_params,
    jsonrpc_notification,
    jsonrpc_request,
    normalize_tool_result,
    normalize_tools_list,
    parse_jsonrpc_message,
    response_error,
)

# The stdio child gets a minimal environment. Secrets from the app's own
# environment (API keys, bot tokens) are not passed through; only the values
# the user configured for this server are added.
SAFE_ENV_NAMES = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TEMP",
    "TMP",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
)
MAX_TOOL_PAGES = 20
MAX_STDIO_MESSAGE_BYTES = 1_000_000
MAX_STDIO_QUEUE_SIZE = 64


def child_environment(configured: dict[str, str]) -> dict[str, str]:
    """Build the environment for a stdio MCP child process."""
    env = {
        name: value
        for name, value in os.environ.items()
        if name in SAFE_ENV_NAMES and value
    }
    for name, value in configured.items():
        env[name] = value
    return env


def kill_process_tree(process: subprocess.Popen) -> None:
    """Kill a stdio server's process group and reap the child."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, AttributeError):
        try:
            process.kill()
        except OSError:
            pass
    try:
        process.wait(timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        pass


class StdioMcpClient:
    """Newline-delimited JSON-RPC over a child process's stdin/stdout."""

    def __init__(self, server: dict[str, Any]):
        self.command = str(server.get("command") or "")
        self.args = [str(item) for item in server.get("args") or []]
        self.env = dict(server.get("env") or {})
        self.timeout = float(server.get("timeout_seconds") or 30)
        self._process: subprocess.Popen | None = None
        self._messages: queue.Queue[str | None] = queue.Queue(
            maxsize=MAX_STDIO_QUEUE_SIZE
        )
        self._reader: threading.Thread | None = None
        self._request_lock = threading.RLock()
        self._next_id = 0
        self._closed = False
        self._eof = threading.Event()

    def start(self) -> None:
        """Start the child process once if it is not running."""
        if self._process is not None and self._process.poll() is None:
            return
        if not self.command:
            raise McpError("config", "This MCP server has no command")
        try:
            self._process = subprocess.Popen(
                [self.command, *self.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=child_environment(self.env),
                shell=False,
                start_new_session=True,
            )
        except OSError as exc:
            raise McpError(
                "config", f"Could not start the MCP server: {exc.__class__.__name__}"
            ) from exc
        self._closed = False
        self._messages = queue.Queue(maxsize=MAX_STDIO_QUEUE_SIZE)
        self._eof = threading.Event()
        self._reader = threading.Thread(
            target=self._read_loop, name="mcp-stdio-reader", daemon=True
        )
        self._reader.start()

    def _enqueue(self, messages: queue.Queue[str | None], message: str | None) -> None:
        """Put one message in a bounded queue without blocking forever."""
        while True:
            try:
                messages.put(message, timeout=0.5)
                return
            except queue.Full:
                if message is None or self._closed:
                    return
                process = self._process
                if process is None or process.poll() is not None:
                    return

    def _read_loop(self) -> None:
        process = self._process
        messages = self._messages
        eof = self._eof
        if process is None or process.stdout is None:
            eof.set()
            self._enqueue(messages, None)
            return
        try:
            while True:
                line = process.stdout.readline(MAX_STDIO_MESSAGE_BYTES + 1)
                if not line:
                    break
                if len(line) > MAX_STDIO_MESSAGE_BYTES:
                    # Drain the oversized line without keeping it in memory.
                    while line and not line.endswith(b"\n"):
                        line = process.stdout.readline(65536)
                    continue
                text = line.decode("utf-8", errors="replace").strip()
                if text:
                    self._enqueue(messages, text)
        except (OSError, ValueError):
            pass
        finally:
            # A bounded queue can be full at EOF and drop the None sentinel,
            # so the event is the reliable end-of-stream signal for waiters.
            eof.set()
            self._enqueue(messages, None)

    def _write(self, payload: dict[str, Any]) -> None:
        process = self._process
        if process is None or process.stdin is None:
            raise McpError("protocol", "The MCP server is not running")
        try:
            data = json.dumps(payload, ensure_ascii=False) + "\n"
            process.stdin.write(data.encode("utf-8"))
            process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError, TypeError) as exc:
            raise McpError("protocol", "The MCP server closed its input") from exc

    def _wait_for_response(self, request_id: int) -> dict[str, Any]:
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise McpError(
                    "timeout",
                    f"The MCP server did not answer within {int(self.timeout)} seconds",
                )
            try:
                raw = self._messages.get(timeout=min(0.2, remaining))
            except queue.Empty:
                if self._eof.is_set():
                    raise McpError("protocol", "The MCP server closed the connection")
                if self._process is not None and self._process.poll() is not None:
                    raise McpError("protocol", "The MCP server exited unexpectedly")
                continue
            if raw is None:
                raise McpError("protocol", "The MCP server closed the connection")
            message = parse_jsonrpc_message(raw)
            if message is None:
                continue
            if message.get("id") != request_id:
                # Notifications and unrelated responses are skipped.
                continue
            error = response_error(message)
            if error is not None:
                raise error
            if "result" not in message:
                raise McpError("protocol", "MCP response has no result")
            return message

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Send one JSON-RPC request and return its result."""
        with self._request_lock:
            self.start()
            self._next_id += 1
            request_id = self._next_id
            try:
                self._write(jsonrpc_request(request_id, method, params))
                return self._wait_for_response(request_id).get("result")
            except McpError as exc:
                if exc.category == "timeout":
                    self._stop_process()
                raise

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send one JSON-RPC notification without waiting for an answer."""
        with self._request_lock:
            self.start()
            self._write(jsonrpc_notification(method, params))

    def initialize(self) -> None:
        """Run the MCP handshake: initialize then notifications/initialized."""
        with self._request_lock:
            self.start()
            self._next_id += 1
            request_id = self._next_id
            try:
                self._write(
                    jsonrpc_request(request_id, "initialize", initialize_params())
                )
                self._wait_for_response(request_id)
                self._write(jsonrpc_notification("notifications/initialized"))
            except McpError as exc:
                if exc.category == "timeout":
                    self._stop_process()
                raise

    def list_tools(self) -> list[dict[str, Any]]:
        """Fetch the server's tools, following pagination with hard caps."""
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        for _ in range(MAX_TOOL_PAGES):
            params = {"cursor": cursor} if cursor else {}
            result = self.request("tools/list", params)
            page = normalize_tools_list(result)
            tools.extend(page)
            if len(tools) >= MAX_TOOL_LIST:
                return tools[:MAX_TOOL_LIST]
            next_cursor = result.get("nextCursor") if isinstance(result, dict) else None
            if not isinstance(next_cursor, str) or not next_cursor:
                break
            if next_cursor in seen_cursors:
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        return tools[:MAX_TOOL_LIST]

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call one tool and normalize its result."""
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        return normalize_tool_result(result)

    def _stop_process(self) -> None:
        process = self._process
        self._process = None
        if process is not None:
            try:
                if process.stdin is not None:
                    process.stdin.close()
            except OSError:
                pass
            kill_process_tree(process)

    def close(self) -> None:
        """Stop the child process and its whole process group."""
        if self._closed:
            self._stop_process()
            return
        self._closed = True
        process = self._process
        if process is not None:
            try:
                if process.stdin is not None:
                    process.stdin.close()
            except OSError:
                pass
            if process.poll() is None:
                kill_process_tree(process)
            else:
                try:
                    process.wait(timeout=2)
                except (subprocess.TimeoutExpired, OSError):
                    kill_process_tree(process)
        self._process = None
        reader = self._reader
        if reader is not None and reader.is_alive():
            reader.join(timeout=1)


class HttpMcpClient:
    """Streamable HTTP MCP client (POST JSON or SSE, session header aware)."""

    def __init__(self, server: dict[str, Any]):
        self.url = str(server.get("url") or "")
        self.headers = dict(server.get("headers") or {})
        self.timeout = float(server.get("timeout_seconds") or 30)
        self.session_id = ""
        self._request_lock = threading.RLock()
        self._next_id = 0
        self._closed = False

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        headers.update(self.headers)
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        return headers

    def _post(
        self, payload: dict[str, Any], expect_response: bool
    ) -> dict[str, Any] | None:
        # Re-check the endpoint on every request; redirects are not followed
        # because MCP headers (and session ids) must not cross origins.
        try:
            url = validate_mcp_url(self.url)
        except ValueError as exc:
            raise McpError("config", str(exc)) from exc
        try:
            response = requests.post(
                url,
                headers=self._headers(),
                json=payload,
                timeout=self.timeout,
                allow_redirects=False,
                stream=True,
            )
        except requests.Timeout as exc:
            raise McpError(
                "timeout",
                f"The MCP server did not answer within {int(self.timeout)} seconds",
            ) from exc
        except requests.RequestException as exc:
            raise McpError(
                "protocol",
                f"Could not connect to the MCP server: {exc.__class__.__name__}",
            ) from exc
        try:
            session_id = response.headers.get("Mcp-Session-Id")
            if session_id:
                self.session_id = session_id.strip()[:200]
            status = response.status_code
            if 300 <= status < 400:
                raise McpError(
                    "protocol",
                    f"The MCP server answered with a redirect (HTTP {status}); redirects are not followed",
                )
            if status in {401, 403}:
                raise McpError(
                    "auth", f"The MCP server refused the credentials (HTTP {status})"
                )
            if status == 429:
                raise McpError(
                    "rate_limit", "The MCP server rate limited the request (HTTP 429)"
                )
            if status >= 400:
                raise McpError("protocol", f"The MCP server answered HTTP {status}")
            if not expect_response:
                return None
            content_type = str(response.headers.get("Content-Type") or "").lower()
            request_id = payload.get("id")
            body = self._bounded_body(response)
            if "text/event-stream" in content_type:
                return extract_sse_response(
                    body.decode("utf-8", errors="replace"), request_id
                )
            try:
                message = json.loads(body)
            except (ValueError, TypeError):
                raise McpError(
                    "protocol", "The MCP server sent an unreadable response"
                ) from None
            parsed = parse_jsonrpc_message(message)
            if parsed is None:
                raise McpError(
                    "protocol", "The MCP server sent an invalid JSON-RPC response"
                )
            return parsed
        finally:
            response.close()

    @staticmethod
    def _bounded_body(response: requests.Response) -> bytes:
        """Read the response body with a hard byte cap so a large or malicious
        response cannot exhaust the process memory."""
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_content(chunk_size=8192):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_OUTPUT_BYTES:
                raise McpError("protocol", "The MCP server response is too large")
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    def _result(message: dict[str, Any], request_id: int) -> Any:
        error = response_error(message)
        if error is not None:
            raise error
        if message.get("id") != request_id:
            raise McpError("protocol", "MCP response id does not match the request")
        if "result" not in message:
            raise McpError("protocol", "MCP response has no result")
        return message["result"]

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Send one JSON-RPC request over HTTP and return its result."""
        with self._request_lock:
            self._next_id += 1
            request_id = self._next_id
            message = self._post(jsonrpc_request(request_id, method, params), True)
            if message is None:
                raise McpError("protocol", "MCP server returned no response")
            return self._result(message, request_id)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send one JSON-RPC notification over HTTP."""
        with self._request_lock:
            self._post(jsonrpc_notification(method, params), False)

    def initialize(self) -> None:
        self.request("initialize", initialize_params())
        self.notify("notifications/initialized")

    def list_tools(self) -> list[dict[str, Any]]:
        """Fetch the server's tools, following pagination with hard caps."""
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        for _ in range(MAX_TOOL_PAGES):
            params = {"cursor": cursor} if cursor else {}
            result = self.request("tools/list", params)
            tools.extend(normalize_tools_list(result))
            if len(tools) >= MAX_TOOL_LIST:
                return tools[:MAX_TOOL_LIST]
            next_cursor = result.get("nextCursor") if isinstance(result, dict) else None
            if not isinstance(next_cursor, str) or not next_cursor:
                break
            if next_cursor in seen_cursors:
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        return tools[:MAX_TOOL_LIST]

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        return normalize_tool_result(result)

    def close(self) -> None:
        """Best-effort session termination, then drop local state."""
        if self._closed:
            return
        self._closed = True
        if not self.session_id:
            return
        try:
            url = validate_mcp_url(self.url)
            requests.delete(
                url,
                headers=self._headers(),
                timeout=min(2.0, self.timeout),
                allow_redirects=False,
            )
        except (ValueError, requests.RequestException, McpError):
            pass


def create_client(server: dict[str, Any]) -> StdioMcpClient | HttpMcpClient:
    """Build the transport client for one normalized server configuration."""
    if server.get("transport") == "http":
        return HttpMcpClient(server)
    return StdioMcpClient(server)
