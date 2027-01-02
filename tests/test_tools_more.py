"""More edge cases for core.tools: approvals, MCP, schedules and parsing."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from core import tools


def quiet_log(monkeypatch):
    monkeypatch.setattr(tools, "log_event", lambda *a, **k: None)


def test_approval_required_tools_policies_and_mcp_failure(monkeypatch):
    quiet_log(monkeypatch)
    monkeypatch.setattr(tools, "enabled_mcp_servers", lambda settings: [])
    settings = {
        "machine_access": True,
        "tool_approval_policies": {
            "read_file": "always",
            "write_file": "never",
        },
    }
    required = tools.approval_required_tools(settings)
    assert "read_file" in required
    assert "write_file" not in required

    monkeypatch.setattr(tools, "enabled_mcp_servers", lambda settings: [True])
    monkeypatch.setattr(
        tools,
        "mcp_manager",
        SimpleNamespace(
            tool_names=lambda settings: (_ for _ in ()).throw(RuntimeError("boom"))
        ),
    )
    assert isinstance(tools.approval_required_tools(settings), set)


def test_resolve_helpers_guard_prefix(monkeypatch, tmp_path):
    quiet_log(monkeypatch)
    monkeypatch.setattr(tools, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(tools, "PROJECT_ROOT_TEXT", str(tmp_path))
    monkeypatch.setattr(tools, "PROTECTED_NAMES", set())
    monkeypatch.setattr(tools, "PROTECTED_PARTS", set())
    monkeypatch.setattr(tools, "configured_secret_targets", lambda: [])

    monkeypatch.setattr(tools, "normalized_path_under", lambda *a, **k: tmp_path)
    assert tools.resolve_project_path("x") == tmp_path
    assert tools.resolve_tool_path("x") == tmp_path

    outside = tmp_path.parent / "outside-target"
    monkeypatch.setattr(tools, "normalized_path_under", lambda *a, **k: outside)
    with pytest.raises(ValueError, match="inside the project"):
        tools.resolve_project_path("x")
    with pytest.raises(PermissionError, match="outside the project"):
        tools.resolve_tool_path("x")


def test_secret_targets_and_protected_write_target_edge_cases(monkeypatch, tmp_path):
    quiet_log(monkeypatch)

    class BadTarget:
        def __str__(self):
            return str(tmp_path / "bad-target")

        def expanduser(self):
            raise OSError("cannot expand")

    monkeypatch.setattr(tools, "SETTINGS_FILE", BadTarget())
    targets = tools.configured_secret_targets()
    assert targets and all(isinstance(item, Path) for item in targets)

    monkeypatch.setattr(tools, "PROTECTED_NAMES", set())
    monkeypatch.setattr(tools, "PROTECTED_PARTS", set())
    monkeypatch.setattr(tools, "configured_secret_targets", lambda: [])
    monkeypatch.setattr(
        tools.os.path, "realpath", lambda path: (_ for _ in ()).throw(OSError("bad"))
    )
    assert tools.protected_write_target(tmp_path / "safe.txt") is False
    monkeypatch.undo()

    quiet_log(monkeypatch)
    monkeypatch.setattr(tools, "PROTECTED_NAMES", set())
    monkeypatch.setattr(tools, "PROTECTED_PARTS", set())
    monkeypatch.setattr(tools, "configured_secret_targets", lambda: [])
    assert tools.protected_write_target(tmp_path / "missing-safe.txt") is False

    target = tmp_path / "vault"
    target.write_text("x", encoding="utf-8")
    monkeypatch.setattr(tools, "configured_secret_targets", lambda: [target])
    assert tools.protected_write_target(target) is True


def test_tool_handlers_approval_and_validation(monkeypatch):
    quiet_log(monkeypatch)
    with pytest.raises(PermissionError, match="approval"):
        tools._handle_create_skill({}, False)
    with pytest.raises(PermissionError, match="approval"):
        tools._handle_update_agents_md({}, False)
    with pytest.raises(PermissionError, match="approval"):
        tools._handle_create_schedule({}, False)
    with pytest.raises(PermissionError, match="approval"):
        tools._handle_update_settings({}, False)
    with pytest.raises(PermissionError, match="approval"):
        tools._handle_update_schedule({}, False)

    monkeypatch.setattr(tools, "validate_cron", lambda value: value or "0 9 * * *")
    with pytest.raises(ValueError, match="required"):
        tools._handle_create_schedule({"name": " ", "prompt": "p"}, True)
    with pytest.raises(ValueError, match="required"):
        tools._handle_create_schedule({"name": "n", "prompt": "  "}, True)
    with pytest.raises(ValueError, match="Discord Channel ID"):
        tools._handle_create_schedule(
            {
                "name": "n",
                "prompt": "p",
                "schedule": "0 9 * * *",
                "discord_channel_id": "abc",
            },
            True,
        )

    monkeypatch.setattr(
        tools,
        "normalize_custom_key_name",
        lambda name: (
            (_ for _ in ()).throw(ValueError("bad")) if name == "bad" else name
        ),
    )
    assert tools.normalize_key_names("ok, bad, nice") == ["ok", "nice"]
    assert tools.normalize_key_names([" ok ", "bad"]) == ["ok"]
    assert tools.normalize_key_names(123) == []

    with pytest.raises(ValueError, match="settings object"):
        tools._handle_update_settings({}, True)

    base_job = {"id": "job-1", "name": "Old", "prompt": "old", "provider": ""}
    monkeypatch.setattr(tools, "load_schedules", lambda: [dict(base_job)])
    saved: list[list[dict]] = []
    monkeypatch.setattr(tools, "save_schedules", lambda jobs: saved.append(jobs))
    monkeypatch.setattr(tools, "normalize_key_names", lambda raw: ["k"])

    with pytest.raises(ValueError, match="job_id is required"):
        tools._handle_update_schedule({}, True)
    with pytest.raises(ValueError, match="not found"):
        tools._handle_update_schedule({"job_id": "missing"}, True)

    result = tools._handle_update_schedule(
        {"job_id": "job-1", "schedule": "*/5 * * * *"}, True
    )
    assert result["job"]["schedule"] == "*/5 * * * *"
    result = tools._handle_update_schedule({"job_id": "job-1", "prompt": " new "}, True)
    assert result["job"]["prompt"] == "new"
    result = tools._handle_update_schedule(
        {"job_id": "job-1", "discord_channel_id": "12345", "key_names": ["x"]}, True
    )
    assert result["job"]["discord_channel_id"] == "12345"
    assert result["job"]["key_names"] == ["k"]
    with pytest.raises(ValueError, match="Discord Channel ID"):
        tools._handle_update_schedule(
            {"job_id": "job-1", "discord_channel_id": "abc"}, True
        )
    assert saved

    ask = tools._handle_ask_user({"question": "q", "options": ["a", "b"]}, False)
    assert ask["ok"] is True
    assert ask["arguments"]["question"] == "q"


def test_list_files_rejects_outside_project_root(monkeypatch, tmp_path):
    quiet_log(monkeypatch)
    monkeypatch.setattr(tools, "machine_access_enabled", lambda settings=None: False)
    monkeypatch.setattr(tools, "workspace_tool_path", lambda raw: tmp_path)
    monkeypatch.setattr(tools, "PROJECT_ROOT_TEXT", str(tmp_path))
    outside = tmp_path.parent / "outside-list"
    monkeypatch.setattr(
        tools, "resolve_tool_path", lambda raw, must_exist=False: outside
    )
    with pytest.raises(PermissionError, match="outside the project"):
        tools._handle_list_files({}, False)


def test_tool_definitions_and_run_local_tool_edge_paths(monkeypatch):
    quiet_log(monkeypatch)
    monkeypatch.setattr(
        tools,
        "mcp_manager",
        SimpleNamespace(
            tool_definitions=lambda settings: (_ for _ in ()).throw(RuntimeError("bad"))
        ),
    )
    assert isinstance(tools.tool_definitions({"x": 1}), list)

    with pytest.raises(ValueError, match="Unknown tool"):
        tools.run_local_tool("does-not-exist", {}, approved=True)

    registry = tools.ToolRegistry()

    def handler(arguments, approved):
        return {"ok": True, "approved": approved}

    registry.register(
        tools.ToolSpec(
            name="demo_optional",
            description="",
            parameters={},
            handler=handler,
            approval_required=False,
        )
    )
    registry.register(
        tools.ToolSpec(
            name="demo_guarded",
            description="",
            parameters={},
            handler=handler,
            approval_required=True,
        )
    )
    monkeypatch.setattr(tools, "TOOL_REGISTRY", registry)
    with pytest.raises(PermissionError, match="approval"):
        tools.run_local_tool(
            "demo_optional",
            {},
            settings={"tool_approval_policies": {"demo_optional": "always"}},
        )
    never = tools.run_local_tool(
        "demo_guarded",
        {},
        approved=False,
        settings={"tool_approval_policies": {"demo_guarded": "never"}},
    )
    assert never["approved"] is True

    token = tools.MCP_TOOLS_ALLOWED.set(True)
    try:
        calls: list[str] = []

        def call_tool(name, arguments, settings):
            calls.append(name)
            if name == "mcp__fail":
                raise RuntimeError("mcp down")
            return {"ok": True}

        monkeypatch.setattr(tools, "mcp_manager", SimpleNamespace(call_tool=call_tool))
        monkeypatch.setattr(
            tools, "load_settings", lambda: {"tool_approval_policies": {}}
        )
        ok = tools.run_local_tool("mcp__demo", {}, approved=True)
        assert ok == {"ok": True}
        with pytest.raises(RuntimeError, match="mcp down"):
            tools.run_local_tool("mcp__fail", {}, approved=True)
        assert calls == ["mcp__demo", "mcp__fail"]
    finally:
        tools.MCP_TOOLS_ALLOWED.reset(token)


def test_command_helpers_edge_paths(monkeypatch):
    quiet_log(monkeypatch)
    monkeypatch.setattr(tools.os, "getenv", lambda *a, **k: "")
    monkeypatch.setattr(tools.shutil, "which", lambda name: None)
    monkeypatch.setattr(
        tools, "Path", lambda candidate: SimpleNamespace(exists=lambda: False)
    )
    assert tools.command_shell() == "sh"

    monkeypatch.setattr(
        tools, "load_settings", lambda: (_ for _ in ()).throw(ValueError("bad"))
    )
    assert tools.command_custom_key_names() == []

    monkeypatch.setattr(
        tools, "load_settings", lambda: (_ for _ in ()).throw(OSError("bad"))
    )
    env, injected = tools.command_environment()
    assert injected == []
    assert env["TERM"]

    monkeypatch.setattr(tools.os, "killpg", lambda pgid, sig: None)
    assert tools.process_group_alive(123) is True
    monkeypatch.setattr(
        tools.os,
        "killpg",
        lambda pgid, sig: (_ for _ in ()).throw(PermissionError("denied")),
    )
    assert tools.process_group_alive(123) is True
    tools.kill_process_group(123)
    monkeypatch.setattr(
        tools.os,
        "killpg",
        lambda pgid, sig: (_ for _ in ()).throw(ProcessLookupError("gone")),
    )
    tools.kill_process_group(123)

    monkeypatch.setattr(tools, "command_environment", lambda: ({}, []))
    with pytest.raises(ValueError, match="Type a command"):
        tools.run_shell_process("   ", Path("."))


def test_parsing_helpers_reject_bad_shapes():
    assert tools.parse_tool_requests(123) == []
    with pytest.raises(ValueError, match="Invalid tool_call payload"):
        tools.normalize_tool_payload("not-a-dict")

    with pytest.raises(ValueError, match="ask_user needs"):
        tools.normalize_question_request("bad")
    with pytest.raises(ValueError, match="ask_user needs"):
        tools.normalize_question_request({"question": "q", "options": "bad"})

    options = [{"label": "A"}, {"text": "B"}, {"label": "A"}] + [
        f"opt{index}" for index in range(10)
    ]
    question = tools.normalize_question_request(
        {"question": " pick ", "options": options}
    )
    assert question["question"] == "pick"
    assert question["options"] == [
        "A",
        "B",
        "opt0",
        "opt1",
        "opt2",
        "opt3",
        "opt4",
        "opt5",
    ]
    assert tools.strip_tool_markers(123) == ""
