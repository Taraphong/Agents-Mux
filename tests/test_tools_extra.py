"""Edge paths for the local tool layer: parsing, approvals and file tools."""

import os
import subprocess
from types import SimpleNamespace

import pytest

from core import tools


def quiet_log(monkeypatch):
    monkeypatch.setattr(tools, "log_event", lambda *a, **k: None)


def test_parse_command_rejects_unsafe_and_unknown_commands():
    with pytest.raises(ValueError, match="not allowed"):
        tools.parse_command("ls; rm -rf /")
    with pytest.raises(ValueError, match="not allowed"):
        tools.parse_command("ls\nwhoami")
    with pytest.raises(ValueError, match="Invalid command format"):
        tools.parse_command("ls 'unterminated")
    with pytest.raises(ValueError, match="A command is required"):
        tools.parse_command("   ")
    with pytest.raises(ValueError, match="pwd takes no arguments"):
        tools.parse_command("pwd extra")
    assert tools.parse_command("pwd") == ["pwd"]
    with pytest.raises(ValueError, match="ls option"):
        tools.parse_command("ls --bogus")
    with pytest.raises(ValueError, match="outside|secrets|allowed|inside|project"):
        tools.parse_command("ls ../etc")
    with pytest.raises(ValueError, match="secrets"):
        tools.parse_command("ls .env")
    assert tools.parse_command("ls") == ["ls"]

    with pytest.raises(ValueError, match="Only git status"):
        tools.parse_command("git")
    with pytest.raises(ValueError, match="Only git status"):
        tools.parse_command("git commit -m x")
    with pytest.raises(ValueError, match="git option"):
        tools.parse_command("git log --bogus")
    with pytest.raises(ValueError, match="outside|secrets|inside|project"):
        tools.parse_command("git log ../x")
    status = tools.parse_command("git status")
    assert status == ["git", "-c", "diff.external=", "--no-pager", "status"]
    log = tools.parse_command("git log -5")
    assert log[-5:] == ["--no-pager", "log", "-5", "--no-ext-diff", "--no-textconv"]

    with pytest.raises(ValueError, match="syntax check"):
        tools.parse_command("python -c pass")
    assert tools.parse_command("python -m py_compile app.py") == [
        "python",
        "-m",
        "py_compile",
        "app.py",
    ]
    with pytest.raises(ValueError, match="defined project check commands"):
        tools.parse_command("curl https://example.test")


def test_ensure_safe_command_token_rejects_escapes(monkeypatch, tmp_path):
    tools.ensure_safe_command_token("")
    tools.ensure_safe_command_token("--flag")
    with pytest.raises(ValueError, match="inside the project"):
        tools.ensure_safe_command_token("/etc/passwd")
    with pytest.raises(ValueError, match="inside the project"):
        tools.ensure_safe_command_token("~/secret")
    with pytest.raises(ValueError, match="inside the project"):
        tools.ensure_safe_command_token("a/../../etc")
    with pytest.raises(ValueError, match="secrets"):
        tools.ensure_safe_command_token(".git/config")

    monkeypatch.setattr(tools, "PROJECT_ROOT_TEXT", str(tmp_path))
    monkeypatch.setattr(tools, "PROJECT_ROOT", tmp_path)
    (tmp_path / "ok.txt").write_text("ok", encoding="utf-8")
    tools.ensure_safe_command_token("ok.txt")
    outside = tmp_path.parent / "outside-target.txt"
    outside.write_text("x", encoding="utf-8")
    link = tmp_path / "escape.txt"
    link.symlink_to(outside)
    with pytest.raises(ValueError, match="outside|inside"):
        tools.ensure_safe_command_token("escape.txt")


def test_protected_write_target_checks_names_symlinks_and_hardlinks(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(tools, "PROTECTED_NAMES", {"secret.txt"})
    monkeypatch.setattr(tools, "PROTECTED_PARTS", {"secretdir"})

    assert tools.protected_write_target(tmp_path / "secret.txt") is True
    assert tools.protected_write_target(tmp_path / "secretdir" / "a.txt") is True

    real = tmp_path / "real.txt"
    real.write_text("x", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(tmp_path / "secret.txt")
    assert tools.protected_write_target(link) is True
    assert tools.protected_write_target(real) is False

    target = tmp_path / "settings.json"
    target.write_text("{}", encoding="utf-8")
    hardlink = tmp_path / "hard.txt"
    os.link(target, hardlink)
    monkeypatch.setattr(tools, "configured_secret_targets", lambda: [target])
    assert tools.protected_write_target(hardlink) is True
    assert tools.protected_write_target(real) is False


def test_resolve_path_helpers_validate_inputs(monkeypatch, tmp_path):
    monkeypatch.setattr(tools, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(tools, "PROJECT_ROOT_TEXT", str(tmp_path))
    monkeypatch.setattr(tools, "PROTECTED_NAMES", {".env"})
    monkeypatch.setattr(tools, "PROTECTED_PARTS", {"certs"})
    secret_dir = tmp_path / "secret-store"
    secret_dir.mkdir()
    secret_file = secret_dir / "key.txt"
    secret_file.write_text("secret", encoding="utf-8")
    monkeypatch.setattr(tools, "configured_secret_targets", lambda: [secret_dir])

    for bad in ("", "   ", "../outside"):
        with pytest.raises((ValueError, PermissionError)):
            tools.resolve_project_path(bad)
    with pytest.raises(ValueError, match="secrets"):
        tools.resolve_project_path(".env")
    with pytest.raises(ValueError, match="secrets"):
        tools.resolve_project_path("certs/a.txt")
    with pytest.raises(ValueError, match="secrets"):
        tools.resolve_project_path("secret-store/key.txt")
    with pytest.raises(FileNotFoundError):
        tools.resolve_project_path("missing.txt", must_exist=True)
    good = tmp_path / "good.txt"
    good.write_text("hi", encoding="utf-8")
    assert tools.resolve_project_path("good.txt") == good
    assert tools.resolve_project_path("good.txt", must_exist=True) == good

    for bad in ("", None):
        with pytest.raises(ValueError, match="A path is required"):
            tools.resolve_tool_path(bad)
    outside = tmp_path.parent / "outside-tool.txt"
    with pytest.raises(PermissionError, match="outside the project"):
        tools.resolve_tool_path(str(outside))
    with pytest.raises(FileNotFoundError):
        tools.resolve_tool_path("missing.txt", must_exist=True)
    assert tools.resolve_tool_path("good.txt") == good

    for bad in ("", "bad\x00path", ".", "..", "folder/"):
        with pytest.raises(ValueError):
            tools.resolve_machine_path(bad)
    with pytest.raises(FileNotFoundError):
        tools.resolve_machine_path("good.txt", must_exist=True)
    assert tools.resolve_machine_path(str(good)) == good.resolve()

    monkeypatch.setattr(tools, "workspace_directory", lambda: tmp_path)
    assert tools.workspace_tool_path(None) == tmp_path
    assert tools.workspace_tool_path("./") == tmp_path
    assert tools.workspace_tool_path("sub/x.txt") == tmp_path / "sub" / "x.txt"
    assert tools.workspace_tool_path(str(tmp_path / "abs.txt")) == tmp_path / "abs.txt"


def test_tool_cancel_and_approval_tokens(monkeypatch):
    token = tools.TOOL_CANCEL.set(None)
    try:
        assert tools.tool_cancel_requested() is False
        token2 = tools.TOOL_CANCEL.set(lambda: True)
        try:
            assert tools.tool_cancel_requested() is True
        finally:
            tools.TOOL_CANCEL.reset(token2)
        token3 = tools.TOOL_CANCEL.set(
            lambda: (_ for _ in ()).throw(RuntimeError("bad cancel check"))
        )
        try:
            assert tools.tool_cancel_requested() is False
        finally:
            tools.TOOL_CANCEL.reset(token3)
    finally:
        tools.TOOL_CANCEL.reset(token)

    monkeypatch.setattr(tools, "APPROVAL_TTL_SECONDS", 60)
    monkeypatch.setattr(tools, "MAX_PENDING_APPROVALS", 1)
    now = 1000.0
    monkeypatch.setattr(tools.time, "time", lambda: now)
    tools.PENDING_TOOL_REQUESTS.clear()
    tools.PENDING_TOOL_REQUESTS["expired"] = {
        "name": "write_file",
        "arguments": {},
        "created_at": now - 100,
    }
    approval_id, expires = tools.request_tool_approval("write_file", {"path": "a.txt"})
    assert expires == int(now) + 60
    assert "expired" not in tools.PENDING_TOOL_REQUESTS
    assert "expired" not in tools.PENDING_TOOL_REQUESTS
    assert tools.consume_tool_approval(None, "write_file", {}) is False
    assert tools.consume_tool_approval("", "write_file", {}) is False
    assert tools.consume_tool_approval("unknown", "write_file", {}) is False
    assert (
        tools.consume_tool_approval(approval_id, "read_file", {"path": "a.txt"})
        is False
    )
    assert (
        tools.consume_tool_approval(approval_id, "write_file", {"path": "b.txt"})
        is False
    )
    assert tools.consume_tool_approval(approval_id, "write_file", {"path": "a.txt"})
    assert (
        tools.consume_tool_approval(approval_id, "write_file", {"path": "a.txt"})
        is False
    )

    expired_id, _ = tools.request_tool_approval("write_file", {})
    tools.PENDING_TOOL_REQUESTS[expired_id]["created_at"] = now - 100
    assert tools.consume_tool_approval(expired_id, "write_file", {}) is False
    assert expired_id not in tools.PENDING_TOOL_REQUESTS

    monkeypatch.setattr(tools, "MAX_PENDING_APPROVALS", 2)
    first, _ = tools.request_tool_approval("one", {})
    second, _ = tools.request_tool_approval("two", {})
    third, _ = tools.request_tool_approval("three", {})
    assert first not in tools.PENDING_TOOL_REQUESTS
    assert {second, third} <= set(tools.PENDING_TOOL_REQUESTS)

    assert tools.discard_tool_approvals("not-a-list") == 0
    assert tools.discard_tool_approvals([5, ""]) == 0
    assert tools.discard_tool_approvals([second, "missing"]) == 1
    assert tools.discard_tool_approvals([third]) == 1


def test_write_file_handler_paths_and_validation(monkeypatch, tmp_path):
    quiet_log(monkeypatch)
    monkeypatch.setattr(tools, "display_tool_path", lambda path: str(path))
    monkeypatch.setattr(tools, "PROJECT_ROOT_TEXT", str(tmp_path))
    target = tmp_path / "out.txt"

    with pytest.raises(PermissionError, match="approval"):
        tools._handle_write_file({"path": "out.txt", "content": "x"}, False)

    monkeypatch.setattr(tools, "machine_access_enabled", lambda settings=None: False)
    monkeypatch.setattr(
        tools, "workspace_tool_path", lambda raw: tmp_path / str(raw or "")
    )
    monkeypatch.setattr(
        tools, "resolve_tool_path", lambda raw, must_exist=False: target
    )
    monkeypatch.setattr(tools, "protected_write_target", lambda path: False)

    with pytest.raises(ValueError, match="file path is required"):
        tools._handle_write_file({"path": "  ", "content": "x"}, True)
    with pytest.raises(ValueError, match="larger than allowed"):
        tools._handle_write_file({"path": "out.txt", "content": 5}, True)
    monkeypatch.setattr(tools, "TOOL_MAX_WRITE_BYTES", 3)
    with pytest.raises(ValueError, match="larger than allowed"):
        tools._handle_write_file({"path": "out.txt", "content": "abcd"}, True)
    monkeypatch.setattr(tools, "TOOL_MAX_WRITE_BYTES", 100)
    monkeypatch.setattr(tools, "protected_write_target", lambda path: True)
    with pytest.raises(PermissionError, match="secrets"):
        tools._handle_write_file({"path": "out.txt", "content": "abc"}, True)
    monkeypatch.setattr(tools, "protected_write_target", lambda path: False)
    result = tools._handle_write_file({"path": "out.txt", "content": "abc"}, True)
    assert result["ok"] is True
    assert result["bytes"] == 3
    assert target.read_text(encoding="utf-8") == "abc"

    # Outside the project root is rejected.
    outside = tmp_path.parent / "outside-write.txt"
    monkeypatch.setattr(
        tools, "resolve_tool_path", lambda raw, must_exist=False: outside
    )
    with pytest.raises(PermissionError, match="outside the project"):
        tools._handle_write_file({"path": "x", "content": "x"}, True)

    monkeypatch.setattr(tools, "machine_access_enabled", lambda settings=None: True)
    machine_target = tmp_path / "machine.txt"
    monkeypatch.setattr(
        tools, "resolve_machine_path", lambda raw, must_exist=False: machine_target
    )
    monkeypatch.setattr(tools, "machine_path_allowed", lambda path: False)
    with pytest.raises(PermissionError, match="allowlist"):
        tools._handle_write_file({"path": "machine.txt", "content": "x"}, True)
    monkeypatch.setattr(tools, "machine_path_allowed", lambda path: True)
    monkeypatch.setattr(tools, "protected_write_target", lambda path: True)
    with pytest.raises(PermissionError, match="secrets"):
        tools._handle_write_file({"path": "machine.txt", "content": "x"}, True)
    monkeypatch.setattr(tools, "protected_write_target", lambda path: False)
    machine_result = tools._handle_write_file(
        {"path": "machine.txt", "content": "machine"}, True
    )
    assert machine_result["ok"] is True
    assert machine_target.read_text(encoding="utf-8") == "machine"


def test_read_file_handler_validation_and_scopes(monkeypatch, tmp_path):
    quiet_log(monkeypatch)
    monkeypatch.setattr(tools, "display_tool_path", lambda path: str(path))
    monkeypatch.setattr(tools, "PROJECT_ROOT_TEXT", str(tmp_path))
    file_path = tmp_path / "data.txt"
    file_path.write_text("hello", encoding="utf-8")

    with pytest.raises(ValueError, match="file path is required"):
        tools._handle_read_file({"path": " "}, False)

    monkeypatch.setattr(tools, "machine_access_enabled", lambda settings=None: False)
    monkeypatch.setattr(
        tools, "workspace_tool_path", lambda raw: tmp_path / str(raw or "")
    )
    monkeypatch.setattr(
        tools, "resolve_project_path", lambda raw, must_exist=False: file_path
    )
    directory = tmp_path / "folder"
    directory.mkdir()
    monkeypatch.setattr(
        tools, "resolve_project_path", lambda raw, must_exist=False: directory
    )
    with pytest.raises(ValueError, match="not a file"):
        tools._handle_read_file({"path": "folder"}, False)
    monkeypatch.setattr(
        tools, "resolve_project_path", lambda raw, must_exist=False: file_path
    )
    monkeypatch.setattr(tools, "TOOL_MAX_READ_BYTES", 2)
    with pytest.raises(ValueError, match="larger than"):
        tools._handle_read_file({"path": "data.txt"}, False)
    monkeypatch.setattr(tools, "TOOL_MAX_READ_BYTES", 100)
    result = tools._handle_read_file({"path": "data.txt"}, False)
    assert result["content"] == "hello"
    assert result["scope"] == "project"

    outside = tmp_path.parent / "outside-read.txt"
    outside.write_text("outside", encoding="utf-8")
    monkeypatch.setattr(tools, "PROJECT_ROOT_TEXT", str(tmp_path / "root"))
    monkeypatch.setattr(
        tools, "resolve_project_path", lambda raw, must_exist=False: outside
    )
    with pytest.raises(PermissionError, match="outside the project"):
        tools._handle_read_file({"path": "x"}, False)

    monkeypatch.setattr(tools, "PROJECT_ROOT_TEXT", str(tmp_path))
    monkeypatch.setattr(tools, "machine_access_enabled", lambda settings=None: True)
    monkeypatch.setattr(
        tools, "resolve_machine_path", lambda raw, must_exist=False: file_path
    )
    monkeypatch.setattr(tools, "machine_path_allowed", lambda path: True)
    monkeypatch.setattr(tools, "protected_write_target", lambda path: False)
    monkeypatch.setattr(
        tools,
        "secret_values",
        lambda *a: (_ for _ in ()).throw(OSError("no secrets")),
    )
    monkeypatch.setattr(
        tools, "redact_secrets", lambda text: text.replace("hello", "[r]")
    )
    monkeypatch.setattr(tools, "redact_command_output", lambda text, secrets: text)
    machine_result = tools._handle_read_file({"path": "data.txt"}, False)
    assert machine_result["content"] == "[r]"
    assert machine_result["scope"] == "machine"

    monkeypatch.setattr(tools, "secret_values", lambda *a: ["hello"])
    monkeypatch.setattr(
        tools,
        "redact_command_output",
        lambda text, secrets: text.replace("hello", "[s]"),
    )
    assert tools._handle_read_file({"path": "data.txt"}, False)["content"] == "[r]"

    monkeypatch.setattr(tools, "protected_write_target", lambda path: True)
    with pytest.raises(PermissionError, match="Reading files"):
        tools._handle_read_file({"path": "data.txt"}, False)


def test_list_files_handler_filters_and_errors(monkeypatch, tmp_path):
    quiet_log(monkeypatch)
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_text("a", encoding="utf-8")
    (root / "secret.txt").write_text("s", encoding="utf-8")
    (root / "secretdir").mkdir()
    (root / "secretdir" / "hidden.txt").write_text("h", encoding="utf-8")
    (root / "sub").mkdir()
    (root / "sub" / "b.txt").write_text("b", encoding="utf-8")

    monkeypatch.setattr(tools, "PROJECT_ROOT_TEXT", str(root))
    monkeypatch.setattr(tools, "PROTECTED_PARTS", {"secretdir"})
    monkeypatch.setattr(tools, "PROTECTED_NAMES", {"secret.txt"})
    monkeypatch.setattr(tools, "display_tool_path", lambda path: path.name)
    monkeypatch.setattr(tools, "machine_access_enabled", lambda settings=None: False)
    monkeypatch.setattr(tools, "workspace_tool_path", lambda raw: root)
    monkeypatch.setattr(tools, "resolve_tool_path", lambda raw, must_exist=False: root)

    result = tools._handle_list_files({}, False)
    assert result["ok"] is True
    assert result["scope"] == "project"
    assert sorted(result["files"]) == ["a.txt", "b.txt"]
    assert result["truncated"] is False

    missing = root / "missing"
    monkeypatch.setattr(
        tools, "resolve_tool_path", lambda raw, must_exist=False: missing
    )
    with pytest.raises(FileNotFoundError):
        tools._handle_list_files({}, False)

    monkeypatch.setattr(
        tools, "resolve_tool_path", lambda raw, must_exist=False: root / "a.txt"
    )
    with pytest.raises(ValueError, match="not a folder"):
        tools._handle_list_files({}, False)

    protected_root = root / "secretdir"
    monkeypatch.setattr(
        tools, "resolve_tool_path", lambda raw, must_exist=False: protected_root
    )
    with pytest.raises(PermissionError, match="secrets"):
        tools._handle_list_files({}, False)

    monkeypatch.setattr(tools, "machine_access_enabled", lambda settings=None: True)
    monkeypatch.setattr(
        tools, "resolve_machine_path", lambda raw, must_exist=False: root
    )
    monkeypatch.setattr(tools, "machine_path_allowed", lambda path: False)
    with pytest.raises(PermissionError, match="allowlist"):
        tools._handle_list_files({}, False)
    monkeypatch.setattr(tools, "machine_path_allowed", lambda path: True)
    monkeypatch.setattr(tools, "protected_write_target", lambda path: True)
    with pytest.raises(PermissionError, match="secrets"):
        tools._handle_list_files({}, False)
    monkeypatch.setattr(tools, "protected_write_target", lambda path: False)
    machine = tools._handle_list_files({}, False)
    assert machine["scope"] == "machine"
    assert "secret.txt" in machine["files"]

    # Truncate at 500 files.
    many = tmp_path / "many"
    many.mkdir()
    for index in range(505):
        (many / f"f{index:03d}.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(
        tools, "resolve_machine_path", lambda raw, must_exist=False: many
    )
    truncated = tools._handle_list_files({}, False)
    assert truncated["truncated"] is True
    assert len(truncated["files"]) == 500


def test_run_command_handler_project_and_machine_paths(monkeypatch, tmp_path):
    quiet_log(monkeypatch)
    monkeypatch.setattr(tools, "record_command_result", lambda command, ok: None)
    monkeypatch.setattr(tools, "secret_values", lambda launch=None: [])
    monkeypatch.setattr(tools, "redact_command_output", lambda text, secrets: text)
    monkeypatch.setattr(tools, "PROJECT_ROOT", tmp_path)

    with pytest.raises(PermissionError, match="approval"):
        tools._handle_run_command({"command": "pwd"}, False)
    with pytest.raises(ValueError, match="A command is required"):
        tools._handle_run_command({"command": "  "}, True)
    with pytest.raises(ValueError, match="too long"):
        tools._handle_run_command({"command": "x" * 4001}, True)

    monkeypatch.setattr(tools, "machine_access_enabled", lambda settings=None: False)
    monkeypatch.setattr(tools, "parse_command", lambda command: ["echo", "ok"])

    monkeypatch.setattr(
        tools.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout="out", stderr=""),
    )
    ok = tools._handle_run_command({"command": "echo ok"}, True)
    assert ok["ok"] is True
    assert ok["stdout"] == "out"
    assert ok["scope"] == "project"

    monkeypatch.setattr(
        tools.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=2, stdout="", stderr="fail"),
    )
    failed = tools._handle_run_command({"command": "echo ok"}, True)
    assert failed["ok"] is False
    assert "exited with code 2" in failed["error"]

    def timeout(*a, **k):
        raise subprocess.TimeoutExpired(
            cmd="echo", timeout=1, output=b"partial", stderr="error"
        )

    monkeypatch.setattr(tools.subprocess, "run", timeout)
    timed = tools._handle_run_command({"command": "echo ok"}, True)
    assert timed["timed_out"] is True
    assert timed["returncode"] == 124
    assert "timed out" in timed["error"]
    assert timed["stdout"] == "partial"

    monkeypatch.setattr(tools, "machine_access_enabled", lambda settings=None: True)
    monkeypatch.setattr(tools, "workspace_directory", lambda: tmp_path)
    results = iter(
        [
            (0, "machine out", "", False, False, 12, {"K": "v"}),
            (1, "", "boom", True, True, 30, {"K": "v"}),
        ]
    )
    monkeypatch.setattr(tools, "run_shell_process", lambda command, cwd: next(results))
    monkeypatch.setattr(tools, "secret_values", lambda launch=None: ["secret"])
    monkeypatch.setattr(
        tools,
        "redact_command_output",
        lambda text, secrets: text.replace("secret", "[redacted]"),
    )
    ok_machine = tools._handle_run_command({"command": "echo secret"}, True)
    assert ok_machine["scope"] == "machine"
    assert ok_machine["ok"] is True
    assert ok_machine["command"] == "echo [redacted]"

    failed_machine = tools._handle_run_command({"command": "echo secret"}, True)
    assert failed_machine["returncode"] == 124
    assert failed_machine["ok"] is False
    assert "timed out" in failed_machine["error"]


def test_use_skill_and_text_helpers(monkeypatch):
    quiet_log(monkeypatch)
    with pytest.raises(ValueError, match="skill name"):
        tools._handle_use_skill({"name": "  "}, False)
    monkeypatch.setattr(
        tools,
        "read_skill",
        lambda name: {
            "name": name,
            "description": "desc",
            "content": "body",
            "files": ["a.txt"],
        },
    )
    result = tools._handle_use_skill({"name": "demo"}, False)
    assert result["ok"] is True
    assert result["scope"] == "skills"
    assert result["content"] == "body"

    assert tools.captured_text(None) == ""
    assert tools.captured_text(b"bytes") == "bytes"
    assert tools.captured_text("text") == "text"
    text, truncated = tools.tail_text("x" * 200000)
    assert truncated is True
    assert len(text) < 200000
    short, short_cut = tools.tail_text("short")
    assert (short, short_cut) == ("short", False)
