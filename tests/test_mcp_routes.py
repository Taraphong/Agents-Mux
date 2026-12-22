"""MCP settings and status endpoints: masked secrets, errors and limits."""

from types import SimpleNamespace

import pytest
from flask import Flask

import core.settings_update as settings_update_module
import routes.index as index_routes
import routes.shared as shared_routes
from core.config import AUTH_PUBLIC_PATHS, AUTH_PUBLIC_PREFIXES
from core.mcp.config import MCP_SECRET_MASK, validate_mcp_servers
from core.mcp.protocol import McpError


def stored_settings():
    return {
        "provider": "openai",
        "base_url": "",
        "memory": {},
        "discord_enabled": False,
        "skills": [],
        "connectors": {},
        "mcp_servers": validate_mcp_servers(
            {
                "remote": {
                    "label": "Remote MCP",
                    "transport": "http",
                    "url": "https://mcp.example/mcp",
                    "headers": {"Authorization": "Bearer top-secret"},
                    "env": {},
                }
            }
        ),
    }


@pytest.fixture()
def client(monkeypatch):
    stored = stored_settings()
    saved = {}

    def fresh():
        return {**stored, "memory": dict(stored.get("memory") or {})}

    for module in (index_routes, shared_routes):
        monkeypatch.setattr(module, "load_settings", fresh)
    monkeypatch.setattr(
        index_routes, "get_api_key", lambda provider, settings=None: "k"
    )
    monkeypatch.setattr(
        index_routes, "key_is_configured", lambda provider, settings=None: True
    )
    monkeypatch.setattr(
        index_routes, "stored_custom_api_keys", lambda settings=None: {}
    )
    monkeypatch.setattr(index_routes, "get_discord_token", lambda settings=None: "")
    monkeypatch.setattr(index_routes, "discord_status", lambda: {})
    monkeypatch.setattr(index_routes, "list_skills", lambda: [])
    monkeypatch.setattr(
        index_routes, "apply_settings_update", shared_routes.apply_settings_update
    )
    monkeypatch.setattr(settings_update_module, "list_skills", lambda: [])
    monkeypatch.setattr(
        shared_routes, "save_settings", lambda value: saved.update(value)
    )
    monkeypatch.setattr(
        shared_routes, "key_is_configured", lambda provider, settings=None: True
    )
    monkeypatch.setattr(shared_routes, "start_discord_bot", lambda: None)
    monkeypatch.setattr(shared_routes, "stop_discord_bot", lambda: None)
    monkeypatch.setattr(
        index_routes.mcp_manager, "settings_changed", lambda value: None
    )
    app = Flask(__name__)
    app.register_blueprint(index_routes.index_bp)
    return SimpleNamespace(client=app.test_client(), saved=saved, fresh=fresh)


def test_settings_response_masks_mcp_secrets(client):
    body = client.client.get("/api/settings").get_json()
    server = body["mcp_servers"]["remote"]
    assert server["headers"] == {"Authorization": MCP_SECRET_MASK}
    assert server["has_headers"] is True
    assert "top-secret" not in str(body)


def test_saving_masked_mcp_servers_keeps_the_stored_secret(client):
    body = client.client.get("/api/settings").get_json()
    response = client.client.put(
        "/api/settings", json={"mcp_servers": body["mcp_servers"]}
    )
    assert response.status_code == 200
    saved_server = client.saved["mcp_servers"]["remote"]
    assert saved_server["headers"]["Authorization"] == "Bearer top-secret"


def test_invalid_mcp_save_returns_a_localized_error(client):
    response = client.client.put(
        "/api/settings",
        json={
            "mcp_servers": {
                "remote": {"transport": "http", "url": "http://example.org/mcp"}
            }
        },
    )
    assert response.status_code == 400
    assert "MCP" in response.get_json()["error"]
    assert "remote" not in client.saved.get("mcp_servers", {})


def test_mcp_status_never_returns_secrets(client):
    body = client.client.get("/api/mcp/status").get_json()
    assert body["servers"][0]["id"] == "remote"
    assert "top-secret" not in str(body)


def test_unknown_server_test_and_refresh_return_404(client):
    assert client.client.post("/api/mcp/missing/test").status_code == 404
    assert client.client.post("/api/mcp/missing/refresh").status_code == 404


def test_test_failure_is_localized_and_hides_internal_detail(client, monkeypatch):
    def fail(server_id, settings):
        raise McpError("timeout", "server did not answer")

    monkeypatch.setattr(index_routes.mcp_manager, "test_server", fail)
    response = client.client.post("/api/mcp/remote/test")
    assert response.status_code == 502
    body = response.get_json()
    assert body["ok"] is False
    assert "server did not answer" in body["error"]


def test_refresh_success_returns_the_server_status(client, monkeypatch):
    monkeypatch.setattr(
        index_routes.mcp_manager,
        "refresh_server",
        lambda server_id, settings: {
            "id": server_id,
            "connected": True,
            "tools": [{"name": "echo", "public_name": "mcp__remote__echo"}],
            "error": None,
        },
    )
    response = client.client.post("/api/mcp/remote/refresh")
    assert response.status_code == 200
    assert response.get_json()["server"]["connected"] is True


def test_mcp_endpoints_use_the_rate_limit_bucket(client, monkeypatch):
    from flask import jsonify

    monkeypatch.setattr(
        index_routes,
        "rate_limit_response",
        lambda bucket: (jsonify({"ok": False, "error": "limited"}), 429),
    )
    assert client.client.post("/api/mcp/remote/test").status_code == 429
    assert client.client.post("/api/mcp/remote/refresh").status_code == 429


def test_mcp_endpoints_are_not_public_paths():
    assert "/api/mcp/status" not in AUTH_PUBLIC_PATHS
    assert not any(
        "/api/mcp/status".startswith(prefix) for prefix in AUTH_PUBLIC_PREFIXES
    )


def test_tools_listing_includes_mcp_tools_as_approval_gated(client, monkeypatch):
    settings = client.fresh()
    monkeypatch.setattr(index_routes, "load_settings", lambda: settings)
    monkeypatch.setattr(
        index_routes.mcp_manager,
        "tool_definitions",
        lambda active: [
            {
                "name": "mcp__remote__echo",
                "description": "Echo",
                "parameters": {"type": "object", "properties": {}},
            }
        ],
    )
    monkeypatch.setattr(
        index_routes, "approval_required_tools", lambda active: {"run_command"}
    )
    body = client.client.get("/api/tools?mode=auto").get_json()
    tool = next(item for item in body["tools"] if item["name"] == "mcp__remote__echo")
    assert tool["approval_required"] is True
