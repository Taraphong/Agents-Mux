"""MCP integration: encrypted settings, masks, tool approval, redaction, limits."""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

import core.mcp.manager as mcp_manager_module
import core.settings as settings_module
from core.mcp.config import MCP_SECRET_MASK, masked_mcp_servers, validate_mcp_servers
from core.mcp.manager import mcp_manager
from core.mcp.protocol import McpError
from core.settings import DEFAULT_SETTINGS, load_settings, save_settings, secret_values
from core.settings_update import (
    LOCKED_AGENT_KEYS,
    SettingsUpdateError,
    apply_settings_payload,
    settings_snapshot,
)
from core.tools import approval_required_tools, run_local_tool, tool_definitions

FAKE_SERVER = str(Path(__file__).with_name("fake_mcp_server.py"))


@pytest.fixture(autouse=True)
def clean_manager():
    mcp_manager.close_all()
    yield
    mcp_manager.close_all()


@pytest.fixture()
def isolated_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_module, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(settings_module, "SETTINGS_KEY_FILE", tmp_path / "settings.key")
    return tmp_path


def fake_server(mode="normal", **overrides):
    server = {
        "label": "Fake MCP",
        "transport": "stdio",
        "command": sys.executable,
        "args": [FAKE_SERVER, mode],
        "env": {"ECHO_TOKEN": "supersecret-token-value"},
        "enabled": True,
        "tool_allowlist": [],
        "timeout_seconds": 10,
    }
    server.update(overrides)
    return server


def active_settings(server=None, **overrides):
    settings = deepcopy(DEFAULT_SETTINGS)
    settings["memory"] = dict(DEFAULT_SETTINGS["memory"])
    settings["api_keys"] = {}
    settings["custom_api_keys"] = {}
    settings["connectors"] = {}
    settings["mcp_servers"] = validate_mcp_servers({"fake": server or fake_server()})
    settings.update(overrides)
    return settings


def test_saved_mcp_secrets_are_encrypted_on_disk_and_decrypted_on_load(
    isolated_settings,
):
    settings = load_settings()
    settings["mcp_servers"] = validate_mcp_servers(
        {
            "remote": {
                "transport": "http",
                "url": "https://mcp.example/mcp",
                "headers": {"Authorization": "Bearer top-secret-token"},
            }
        }
    )
    save_settings(settings)
    raw = (isolated_settings / "settings.json").read_text(encoding="utf-8")
    assert "top-secret-token" not in raw
    assert "enc:v1:" in raw
    reloaded = load_settings()
    assert (
        reloaded["mcp_servers"]["remote"]["headers"]["Authorization"]
        == "Bearer top-secret-token"
    )
    assert "Bearer top-secret-token" in secret_values()


def test_saved_mcp_args_and_command_are_encrypted_on_disk_and_decrypted_on_load(
    isolated_settings,
):
    settings = load_settings()
    settings["mcp_servers"] = validate_mcp_servers(
        {
            "local": fake_server(
                command=sys.executable,
                args=[FAKE_SERVER, "normal", "--token", "arg-secret-value"],
            )
        }
    )
    save_settings(settings)
    raw = (isolated_settings / "settings.json").read_text(encoding="utf-8")
    assert "arg-secret-value" not in raw
    assert "enc:v1:" in raw
    reloaded = load_settings()
    assert reloaded["mcp_servers"]["local"]["args"] == [
        FAKE_SERVER,
        "normal",
        "--token",
        "arg-secret-value",
    ]
    assert "arg-secret-value" in secret_values()


def test_masked_settings_payload_round_trip_keeps_secrets():
    current = apply_settings_payload(
        active_settings(), {"mcp_servers": {"fake": fake_server()}}
    )
    secret = current["mcp_servers"]["fake"]["env"]["ECHO_TOKEN"]
    assert secret == "supersecret-token-value"
    masked = masked_mcp_servers(current)
    assert "supersecret-token-value" not in json.dumps(masked)
    updated = apply_settings_payload(current, {"mcp_servers": masked})
    assert updated["mcp_servers"]["fake"]["env"]["ECHO_TOKEN"] == secret


def test_masked_settings_payload_masks_all_args_and_round_trips():
    args = [FAKE_SERVER, "normal", "--token", "arg-secret-value", "server"]
    server = fake_server(args=args)
    current = active_settings(server=server)
    masked = masked_mcp_servers(current)
    assert masked["fake"]["command"] == MCP_SECRET_MASK
    assert masked["fake"]["args"] == [
        f"{MCP_SECRET_MASK}#0",
        f"{MCP_SECRET_MASK}#1",
        f"{MCP_SECRET_MASK}#2",
        f"{MCP_SECRET_MASK}#3",
        f"{MCP_SECRET_MASK}#4",
    ]
    text = json.dumps(masked)
    assert "arg-secret-value" not in text
    assert "normal" not in text
    updated = apply_settings_payload(current, {"mcp_servers": masked})
    assert updated["mcp_servers"]["fake"]["command"] == sys.executable
    assert updated["mcp_servers"]["fake"]["args"] == args


def test_invalid_mcp_save_is_rejected_with_a_localized_key():
    with pytest.raises(SettingsUpdateError) as caught:
        apply_settings_payload(
            active_settings(),
            {
                "mcp_servers": {
                    "remote": {"transport": "http", "url": "http://example.org/mcp"}
                }
            },
        )
    assert caught.value.key == "mcp_config_invalid"


def test_the_agent_cannot_change_mcp_servers_and_sees_only_masks():
    assert "mcp_servers" in LOCKED_AGENT_KEYS
    settings = active_settings()
    snapshot = settings_snapshot(settings)
    assert "supersecret-token-value" not in json.dumps(snapshot)
    assert snapshot["mcp_servers"]["fake"]["env"]["ECHO_TOKEN"] == "••••••••"


def test_mcp_tool_definitions_and_approved_call_work():
    settings = active_settings()
    mcp_manager.settings_changed(settings)
    names = {item["name"] for item in tool_definitions(settings)}
    assert "mcp__fake__echo" in names
    with pytest.raises(PermissionError):
        run_local_tool("mcp__fake__echo", {"text": "hi"}, settings=settings)
    result = run_local_tool(
        "mcp__fake__echo", {"text": "hi"}, approved=True, settings=settings
    )
    assert result["ok"] is True
    assert result["content"] == "echo:hi"
    assert result["server"] == "fake"


def test_a_never_policy_skips_mcp_approval_explicitly():
    settings = active_settings(tool_approval_policies={"mcp__fake__echo": "never"})
    result = run_local_tool("mcp__fake__echo", {"text": "ok"}, settings=settings)
    assert result["content"] == "echo:ok"


def test_mcp_output_redacts_server_secrets_and_caps_size():
    settings = active_settings()
    redacted = run_local_tool(
        "mcp__fake__secret_echo", {}, approved=True, settings=settings
    )
    assert "supersecret-token-value" not in json.dumps(redacted)
    assert "••••••••" in redacted["content"]

    arg_settings = active_settings(
        server=fake_server(args=[FAKE_SERVER, "normal", "--token", "arg-secret-value"])
    )
    arg_redacted = run_local_tool(
        "mcp__fake__secret_echo", {}, approved=True, settings=arg_settings
    )
    assert "arg-secret-value" not in json.dumps(arg_redacted)
    assert "••••••••" in arg_redacted["content"]

    huge_settings = active_settings(server=fake_server("huge"))
    huge = run_local_tool(
        "mcp__fake__echo", {"text": "x"}, approved=True, settings=huge_settings
    )
    assert huge["truncated"] is True
    assert len(huge["content"].encode("utf-8")) < 101000


def test_tool_allowlist_hides_and_blocks_other_tools():
    settings = active_settings(server=fake_server(tool_allowlist=["echo"]))
    names = {item["name"] for item in tool_definitions(settings)}
    assert "mcp__fake__echo" in names
    assert "mcp__fake__secret_echo" not in names
    with pytest.raises(ValueError):
        run_local_tool("mcp__fake__secret_echo", {}, approved=True, settings=settings)


def test_mcp_tools_are_approval_required_by_default_even_in_auto_mode():
    from routes.index import _tool_needs_approval

    settings = active_settings(command_mode="auto")
    assert "mcp__fake__echo" in approval_required_tools(settings)
    assert _tool_needs_approval("mcp__fake__echo", settings, "auto") is True
    settings["tool_approval_policies"] = {"mcp__fake__echo": "never"}
    assert _tool_needs_approval("mcp__fake__echo", settings, "auto") is False


def test_scheduled_runs_never_list_or_call_mcp_tools():
    settings = active_settings()
    names = {item["name"] for item in tool_definitions(settings, include_mcp=False)}
    assert not any(name.startswith("mcp__") for name in names)
    with pytest.raises(PermissionError):
        run_local_tool(
            "mcp__fake__echo",
            {"text": "hi"},
            approved=True,
            settings=settings,
            allow_mcp=False,
        )


def test_a_crashing_server_is_reported_without_breaking_local_tools():
    settings = active_settings(server=fake_server("crash-on-list"))
    mcp_manager.settings_changed(settings)
    names = {item["name"] for item in tool_definitions(settings)}
    assert not any(name.startswith("mcp__") for name in names)
    status = mcp_manager.status(settings)
    server = status["servers"][0]
    assert server["error"]["category"] == "protocol"
    assert "supersecret-token-value" not in json.dumps(status)


def test_settings_changed_closes_a_changed_server_connection():
    settings = active_settings()
    run_local_tool("mcp__fake__echo", {"text": "hi"}, approved=True, settings=settings)
    assert mcp_manager._states["fake"]["client"] is not None
    changed = deepcopy(settings)
    changed["mcp_servers"]["fake"]["label"] = "Renamed"
    mcp_manager.settings_changed(changed)
    assert mcp_manager._states["fake"]["client"] is None


def test_test_server_reports_errors_with_categories():
    settings = active_settings(server=fake_server("no-response", timeout_seconds=5))
    with pytest.raises(McpError):
        mcp_manager.test_server("fake", settings)
    with pytest.raises(McpError) as caught:
        mcp_manager.test_server("missing", settings)
    assert caught.value.category == "config"


@pytest.mark.parametrize(
    "error",
    [OSError("disk"), TypeError("shape"), AttributeError("missing")],
)
def test_unexpected_client_errors_become_categorized_mcp_errors(monkeypatch, error):
    class BrokenClient:
        def initialize(self):
            pass

        def list_tools(self):
            raise error

        def close(self):
            pass

    monkeypatch.setattr(
        mcp_manager_module, "create_client", lambda server: BrokenClient()
    )
    settings = active_settings()
    mcp_manager.settings_changed(settings)
    names = {item["name"] for item in tool_definitions(settings)}
    assert "mcp__fake__echo" not in names
    server = mcp_manager.status(settings)["servers"][0]
    assert server["error"]["category"] == "protocol"
    assert type(error).__name__ in server["error"]["message"]


def test_unexpected_tool_name_failures_become_categorized_mcp_errors(monkeypatch):
    class BrokenToolsClient:
        def initialize(self):
            pass

        def list_tools(self):
            return [object()]

        def close(self):
            pass

    monkeypatch.setattr(
        mcp_manager_module, "create_client", lambda server: BrokenToolsClient()
    )
    settings = active_settings()
    mcp_manager.settings_changed(settings)
    assert mcp_manager.tool_definitions(settings) == []
    server = mcp_manager.status(settings)["servers"][0]
    assert server["error"]["category"] == "protocol"
    assert "TypeError" in server["error"]["message"]


def test_unexpected_call_tool_failures_become_categorized_mcp_errors(monkeypatch):
    class BrokenCallClient:
        def initialize(self):
            pass

        def list_tools(self):
            return [
                {
                    "name": "echo",
                    "description": "",
                    "inputSchema": {"type": "object", "properties": {}},
                }
            ]

        def call_tool(self, name, arguments):
            raise OSError("pipe closed")

        def close(self):
            pass

    monkeypatch.setattr(
        mcp_manager_module, "create_client", lambda server: BrokenCallClient()
    )
    settings = active_settings()
    mcp_manager.settings_changed(settings)
    with pytest.raises(McpError) as caught:
        mcp_manager.call_tool("mcp__fake__echo", {}, settings)
    assert caught.value.category == "protocol"
    assert "OSError" in caught.value.message
