"""Host AGENTS.md instructions: storage guards, prompt wiring and tools.

The file lives in the agent workspace folder on the host
(``workspace/AGENTS.md`` by default) and is bounded so a huge or malformed file
cannot fill every system prompt. These tests point the module at a temporary
project folder, then verify the Settings API, the AI editing tool's approval
gate, and the shared prompt seam.
"""

import copy
from pathlib import Path

import pytest
from flask import Flask

from core import agents_md
from core.config import (
    APPROVAL_REQUIRED_TOOLS,
    MACHINE_TOOL_NAMES,
    TOOL_INSTRUCTIONS,
)
from core.settings import DEFAULT_SETTINGS
from core.settings_update import apply_settings_payload
from core.tools import (
    TOOL_REGISTRY,
    approval_required_tools,
    run_local_tool,
)


@pytest.fixture()
def host_file(tmp_path, monkeypatch):
    """Point ``core.agents_md`` at a temporary app workspace."""
    monkeypatch.setattr(agents_md, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(agents_md, "AGENTS_MD_FILE", Path("workspace/AGENTS.md"))
    return tmp_path / "workspace" / "AGENTS.md"


def test_missing_file_reads_as_empty_text(host_file):
    assert not host_file.exists()
    assert agents_md.read_agents_md() == ""


def test_save_writes_atomically_and_round_trips_unicode(host_file):
    text = "ตอบเป็นภาษาไทย\n- ใช้น้ำเสียงสุภาพ\n"

    saved = agents_md.save_agents_md(text)

    assert saved == {
        "path": "workspace/AGENTS.md",
        "bytes": len(text.encode("utf-8")),
    }
    assert host_file.read_text(encoding="utf-8") == text
    assert agents_md.read_agents_md() == text
    assert list(host_file.parent.glob("*.tmp")) == []


def test_read_truncates_an_oversized_file(host_file):
    host_file.parent.mkdir(parents=True, exist_ok=True)
    host_file.write_bytes(b"a" * (agents_md.AGENTS_MD_MAX_BYTES + 500))

    content = agents_md.read_agents_md()

    assert len(content) == agents_md.AGENTS_MD_MAX_BYTES


@pytest.mark.parametrize(
    "content",
    [
        None,
        123,
        ["not", "text"],
        "bad\x00value",
        "x" * (agents_md.AGENTS_MD_MAX_BYTES + 1),
        "ก" * (agents_md.AGENTS_MD_MAX_BYTES // 2),
    ],
)
def test_save_rejects_invalid_or_oversized_content(host_file, content):
    with pytest.raises(ValueError):
        agents_md.save_agents_md(content)
    assert not host_file.exists()


@pytest.mark.parametrize(
    "configured",
    [
        Path("../outside/AGENTS.md"),
        Path("/tmp/ai-web-outside-AGENTS.md"),
        Path(".env"),
        Path("history/AGENTS.md"),
        Path(".hidden/AGENTS.md"),
        Path(".workspace/AGENTS.md"),
        Path("."),
    ],
)
def test_path_guard_refuses_outside_hidden_and_protected_targets(
    tmp_path, monkeypatch, configured
):
    monkeypatch.setattr(agents_md, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(agents_md, "AGENTS_MD_FILE", configured)

    with pytest.raises(PermissionError):
        agents_md.save_agents_md("instructions")
    with pytest.raises(PermissionError):
        agents_md.read_agents_md()


def test_prompt_block_honors_the_toggle(host_file):
    agents_md.save_agents_md("Always sign off with a one-line summary.")

    enabled = agents_md.agents_md_prompt({"agents_md_enabled": True})
    default = agents_md.agents_md_prompt({})
    no_tools = agents_md.agents_md_prompt(
        {"agents_md_enabled": True}, include_edit_hint=False
    )
    disabled = agents_md.agents_md_prompt({"agents_md_enabled": False})

    assert "Always sign off with a one-line summary." in enabled
    assert "update_agents_md" in enabled
    assert default == enabled
    assert "Always sign off with a one-line summary." in no_tools
    assert "update_agents_md" not in no_tools
    assert disabled == ""


def test_prompt_block_is_empty_for_blank_or_missing_instructions(host_file):
    assert agents_md.agents_md_prompt({"agents_md_enabled": True}) == ""

    agents_md.save_agents_md("   \n\t")

    assert agents_md.agents_md_prompt({"agents_md_enabled": True}) == ""


def test_build_system_prompt_includes_enabled_instructions_before_tool_rules(
    host_file, monkeypatch
):
    from core import prompts

    agents_md.save_agents_md("Treat every code review as security-first.")
    monkeypatch.setattr(prompts, "memory_context_block", lambda *args: "")
    settings = {
        **DEFAULT_SETTINGS,
        "agents_md_enabled": True,
        "machine_access": False,
    }

    prompt = prompts.build_system_prompt(settings, [{"role": "user", "content": "hi"}])
    chat_only = prompts.build_system_prompt(
        settings, [{"role": "user", "content": "hi"}], tools_enabled=False
    )
    disabled = prompts.build_system_prompt(
        {**settings, "agents_md_enabled": False},
        [{"role": "user", "content": "hi"}],
    )

    assert "Treat every code review as security-first." in prompt
    assert prompt.index("Treat every code review") < prompt.index(TOOL_INSTRUCTIONS)
    assert "call update_agents_md" in prompt
    assert "Treat every code review as security-first." in chat_only
    assert "call update_agents_md" not in chat_only
    assert "Treat every code review" not in disabled


def test_settings_payload_persists_the_toggle_as_a_boolean():
    current = copy.deepcopy(DEFAULT_SETTINGS)
    assert current["agents_md_enabled"] is True

    updated = apply_settings_payload(current, {"agents_md_enabled": "false"})
    assert updated["agents_md_enabled"] is False

    invalid = apply_settings_payload(updated, {"agents_md_enabled": "maybe"})
    assert invalid["agents_md_enabled"] is True


def test_tools_endpoint_lists_update_agents_md_with_its_policy(monkeypatch):
    import routes.index as index_routes

    monkeypatch.setattr(
        index_routes, "load_settings", lambda: {"machine_access": False}
    )
    app = Flask(__name__)
    app.register_blueprint(index_routes.index_bp)

    body = app.test_client().get("/api/tools?mode=manual").get_json()

    entry = next(tool for tool in body["tools"] if tool["name"] == "update_agents_md")
    assert entry["approval_required"] is True


def test_update_agents_md_tool_needs_approval_and_edits_the_host_file(host_file):
    spec = TOOL_REGISTRY.get("update_agents_md")
    assert spec is not None
    assert spec.approval_required is True
    assert "update_agents_md" in APPROVAL_REQUIRED_TOOLS
    assert "update_agents_md" in MACHINE_TOOL_NAMES
    assert "update_agents_md" in approval_required_tools({"machine_access": False})
    assert "update_agents_md" in approval_required_tools({"machine_access": True})

    with pytest.raises(PermissionError):
        run_local_tool(
            "update_agents_md",
            {"content": "# Host rules\n"},
            settings={"tool_approval_policies": {}},
        )
    assert not host_file.exists()

    result = run_local_tool(
        "update_agents_md",
        {"content": "# Host rules\n- Be concise.\n"},
        approved=True,
        settings={"tool_approval_policies": {}},
    )

    assert result["tool"] == "update_agents_md"
    assert result["ok"] is True
    assert result["path"] == "workspace/AGENTS.md"
    assert host_file.read_text(encoding="utf-8") == "# Host rules\n- Be concise.\n"


def test_update_agents_md_tool_rejects_invalid_content(host_file):
    with pytest.raises(ValueError):
        run_local_tool(
            "update_agents_md",
            {"content": 7},
            approved=True,
            settings={"tool_approval_policies": {}},
        )
    assert not host_file.exists()


@pytest.fixture()
def agents_client(host_file):
    import routes.index as index_routes

    app = Flask(__name__)
    app.register_blueprint(index_routes.index_bp)
    return app.test_client(), host_file


def test_agents_md_endpoint_reads_and_saves(agents_client):
    client, host_file = agents_client

    assert client.get("/api/agents-md").get_json()["content"] == ""

    response = client.put("/api/agents-md", json={"content": "# Rules\nBe helpful.\n"})
    assert response.status_code == 200
    body = response.get_json()
    assert body["ok"] is True
    assert body["path"] == "workspace/AGENTS.md"
    assert body["bytes"] == len("# Rules\nBe helpful.\n".encode("utf-8"))
    assert host_file.read_text(encoding="utf-8") == "# Rules\nBe helpful.\n"

    loaded = client.get("/api/agents-md").get_json()
    assert loaded["content"] == "# Rules\nBe helpful.\n"
    assert loaded["path"] == "workspace/AGENTS.md"
    assert loaded["max_bytes"] == agents_md.AGENTS_MD_MAX_BYTES


@pytest.mark.parametrize(
    "payload",
    [
        {"content": None},
        {"content": ["not", "text"]},
        {"content": "bad\x00value"},
        {"content": "x" * (agents_md.AGENTS_MD_MAX_BYTES + 1)},
        {"message": "missing content"},
    ],
)
def test_agents_md_endpoint_rejects_invalid_payloads(agents_client, payload):
    client, host_file = agents_client

    response = client.put(
        "/api/agents-md",
        json=payload,
        headers={"X-Interface-Language": "en"},
    )

    assert response.status_code == 400
    assert "AGENTS.md" in response.get_json()["error"]
    assert not host_file.exists()
