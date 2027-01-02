"""Edge cases for the MCP connection manager."""

from copy import deepcopy

import pytest

import core.mcp.manager as manager_module
from core.mcp.config import validate_mcp_servers
from core.mcp.manager import McpManager
from core.mcp.protocol import McpError
from core.settings import DEFAULT_SETTINGS


def make_settings(server=None):
    settings = deepcopy(DEFAULT_SETTINGS)
    settings["mcp_servers"] = validate_mcp_servers(
        {"fake": server or {"transport": "stdio", "command": "fake-cmd"}}
    )
    return settings


class FakeClient:
    def __init__(self, tools=None):
        self.tools = tools or [
            {
                "name": "echo",
                "description": "Echo",
                "inputSchema": {"type": "object", "properties": {}},
            }
        ]
        self.closed = False
        self.calls = []

    def initialize(self):
        pass

    def list_tools(self):
        return list(self.tools)

    def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return {"content": "result", "is_error": False}

    def close(self):
        self.closed = True


def test_close_state_swallows_client_close_errors():
    class BrokenClient:
        def close(self):
            raise RuntimeError("boom")

    state = {"client": BrokenClient(), "tools": [], "fetched_at": 1.0}
    McpManager._close_state(state)
    assert state["client"] is None
    assert state["tools"] is None


def test_safe_message_falls_back_when_redaction_raises(monkeypatch):
    monkeypatch.setattr(
        manager_module,
        "redact_secrets",
        lambda text: (_ for _ in ()).throw(ValueError("bad")),
    )
    assert (
        McpManager._safe_message(McpError("protocol", "secret text")) == "secret text"
    )


def test_client_error_returns_an_existing_mcp_error_unchanged():
    error = McpError("config", "nope")
    assert McpManager._client_error(error) is error


def test_public_names_disambiguate_collisions(monkeypatch):
    manager = McpManager()
    monkeypatch.setattr(
        manager_module, "mcp_public_tool_name", lambda server_id, name: "same"
    )
    tools = manager._public_names("srv", [{"name": "a"}, {"name": "b"}])
    assert tools[0]["public_name"] == "same"
    assert tools[1]["public_name"].startswith("same_")
    assert tools[1]["public_name"] != tools[0]["public_name"]


def test_ensure_tools_reuses_cached_error_and_reconnects_on_force(monkeypatch):
    manager = McpManager()
    created = []

    class FlakyClient(FakeClient):
        def initialize(self):
            created.append(self)
            if len(created) == 1:
                raise McpError("protocol", "bad handshake")

    monkeypatch.setattr(manager_module, "create_client", lambda server: FlakyClient())
    settings = make_settings()
    server = settings["mcp_servers"]["fake"]

    tools, error = manager._ensure_tools("fake", server)
    assert tools == [] and error is not None and error.category == "protocol"
    assert len(created) == 1

    tools, error = manager._ensure_tools("fake", server)
    assert tools == [] and error is not None
    assert len(created) == 1

    tools, error = manager._ensure_tools("fake", server, force=True)
    assert error is None and [tool["name"] for tool in tools] == ["echo"]
    assert len(created) == 2

    # A changed config closes the old client and reconnects.
    changed = dict(server)
    changed["timeout_seconds"] = server["timeout_seconds"] + 1
    monkeypatch.setattr(manager_module, "create_client", lambda server: FlakyClient())
    tools, error = manager._ensure_tools("fake", changed)
    assert error is None
    assert created[-1].closed is False


def test_ensure_tools_swallows_close_failure_after_initialize_error(monkeypatch):
    manager = McpManager()
    created = []

    class BrokenCloseClient(FakeClient):
        def initialize(self):
            created.append(self)
            raise McpError("protocol", "bad handshake")

        def close(self):
            raise RuntimeError("close failed")

    monkeypatch.setattr(
        manager_module, "create_client", lambda server: BrokenCloseClient()
    )
    settings = make_settings()
    tools, error = manager._ensure_tools("fake", settings["mcp_servers"]["fake"])
    assert tools == [] and error is not None
    assert len(created) == 1


def test_resolve_tool_unknown_and_allowlist_blocked():
    manager = McpManager()
    settings = make_settings()
    manager._states["fake"] = {
        "lock": manager_module.threading.RLock(),
        "hash": manager_module.mcp_config_hash(settings["mcp_servers"]["fake"]),
        "client": FakeClient(),
        "tools": [
            {
                "name": "echo",
                "public_name": "mcp__fake__echo",
                "description": "",
                "inputSchema": {},
            }
        ],
        "fetched_at": 1e18,
        "error": None,
        "error_at": 0.0,
    }
    with pytest.raises(McpError) as caught:
        manager.resolve_tool("mcp__fake__missing", settings)
    assert caught.value.category == "config"

    settings["mcp_servers"]["fake"]["tool_allowlist"] = ["other"]
    manager._states["fake"]["hash"] = manager_module.mcp_config_hash(
        settings["mcp_servers"]["fake"]
    )
    with pytest.raises(McpError):
        manager.resolve_tool("mcp__fake__echo", settings)


def test_call_tool_validates_arguments_and_connection(monkeypatch):
    manager = McpManager()
    settings = make_settings()
    with pytest.raises(McpError) as caught:
        manager.call_tool("mcp__fake__echo", "not a dict", settings)  # type: ignore[arg-type]
    assert caught.value.category == "config"

    monkeypatch.setattr(
        manager, "resolve_tool", lambda name, settings: ("fake", {}, {"name": "echo"})
    )
    monkeypatch.setattr(manager, "_ensure_tools", lambda *args, **kwargs: ([], None))
    with pytest.raises(McpError) as caught:
        manager.call_tool("mcp__fake__echo", {}, settings)
    assert "not connected" in caught.value.message

    error = McpError("protocol", "cannot connect")
    monkeypatch.setattr(manager, "_ensure_tools", lambda *args, **kwargs: ([], error))
    with pytest.raises(McpError) as caught:
        manager.call_tool("mcp__fake__echo", {}, settings)
    assert caught.value is error


def test_call_tool_reports_error_payload_and_tolerates_redaction_failure(monkeypatch):
    manager = McpManager()
    settings = make_settings()

    class ErrorClient(FakeClient):
        def call_tool(self, name, arguments):
            return {"content": "secret failed", "is_error": True}

    manager._states["fake"] = {
        "lock": manager_module.threading.RLock(),
        "hash": manager_module.mcp_config_hash(settings["mcp_servers"]["fake"]),
        "client": ErrorClient(),
        "tools": [
            {
                "name": "echo",
                "public_name": "mcp__fake__echo",
                "description": "",
                "inputSchema": {},
            }
        ],
        "fetched_at": 1e18,
        "error": None,
        "error_at": 0.0,
    }
    import core.settings as settings_module

    monkeypatch.setattr(
        settings_module,
        "secret_values",
        lambda: (_ for _ in ()).throw(ValueError("cannot read")),
    )
    result = manager.call_tool("mcp__fake__echo", {}, settings)
    assert result["ok"] is False
    assert result["error"] == "secret failed"


def test_test_server_refresh_server_and_settings_changed_paths(monkeypatch):
    manager = McpManager()
    settings = make_settings()

    class Client(FakeClient):
        pass

    monkeypatch.setattr(manager_module, "create_client", lambda server: Client())
    manager._states["fake"] = {
        "lock": manager_module.threading.RLock(),
        "hash": "stale",
        "client": Client(),
        "tools": [],
        "fetched_at": 1e18,
        "error": None,
        "error_at": 0.0,
    }
    status = manager.refresh_server("fake", settings)
    assert status["id"] == "fake"
    assert manager._states["fake"]["error"] is None

    with pytest.raises(McpError):
        manager.test_server("missing", settings)

    manager.settings_changed({"mcp_servers": {}})
    assert "fake" not in manager._states

    # A state entry that disappears mid-loop is skipped safely.
    manager._states["ghost"] = {
        "lock": manager_module.threading.RLock(),
        "hash": "",
        "client": None,
        "tools": None,
        "fetched_at": 0.0,
        "error": None,
        "error_at": 0.0,
    }
    manager.settings_changed(settings)
    assert "ghost" not in manager._states

    manager._states["ghost"] = None  # type: ignore[assignment]
    manager.close_all()
    assert manager._states == {}


def test_tool_definitions_and_names(tmp_path):
    manager = McpManager()
    settings = make_settings()
    monkeypatch_settings = settings
    manager._states["fake"] = {
        "lock": manager_module.threading.RLock(),
        "hash": manager_module.mcp_config_hash(settings["mcp_servers"]["fake"]),
        "client": FakeClient(),
        "tools": None,
        "fetched_at": 0.0,
        "error": None,
        "error_at": 0.0,
    }
    definitions = manager.tool_definitions(monkeypatch_settings)
    assert definitions[0]["name"] == "mcp__fake__echo"
    assert manager.tool_names(monkeypatch_settings) == ["mcp__fake__echo"]
