"""Edge paths for workspace browsing/git helpers and task queue storage."""

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import task_queue_store as tq
from core import workspace_panel as wp


@pytest.fixture()
def root(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    return project


def test_workspace_blocking_and_resolve(root):
    assert wp._blocked_name(".env.example") is False
    assert wp._blocked_name(".ENV") is True
    assert wp._blocked_name("AGENTS.md") is True
    assert wp._blocked_name(".env.local") is True
    assert wp._blocked_name(".app-state") is True
    assert wp._blocked_name("id_rsa") is True
    assert wp._blocked_name("cert.pem") is True
    assert wp._blocked_relative_path("src/.env") is True
    assert wp._blocked_relative_path("src/app.py") is False

    assert wp._resolve_relative(None, root) == ("", root)
    assert wp._resolve_relative(".", root) == ("", root)
    with pytest.raises(ValueError, match="Invalid path"):
        wp._resolve_relative("bad\x00", root)
    with pytest.raises(ValueError, match="Only paths inside"):
        wp._resolve_relative("/etc/passwd", root)
    with pytest.raises(ValueError, match="Only paths inside"):
        wp._resolve_relative("~/secret", root)
    with pytest.raises(ValueError, match="Only paths inside"):
        wp._resolve_relative("../outside", root)
    with pytest.raises(ValueError, match="secrets"):
        wp._resolve_relative("src/.env", root)
    relative, absolute = wp._resolve_relative("src//app.py", root)
    assert relative == "src/app.py"
    assert absolute == root / "src" / "app.py"
    assert wp._resolve_relative("./", root)[0] == ""


def test_workspace_listing_search_and_read(root, monkeypatch):
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (root / "notes.txt").write_text("hello", encoding="utf-8")
    (root / ".env").write_text("SECRET=1", encoding="utf-8")
    (root / "link.txt").symlink_to(root / "notes.txt")

    listing = wp.list_workspace_files("src", root=root)
    assert listing["path"] == "src"
    assert listing["parent"] == ""
    assert [entry["name"] for entry in listing["entries"]] == ["app.py"]
    top = wp.list_workspace_files("", root=root)
    assert top["entries"][0] == {
        "name": "src",
        "path": "src",
        "kind": "directory",
        "size": None,
    }
    assert "link.txt" not in {entry["name"] for entry in top["entries"]}
    with pytest.raises(FileNotFoundError):
        wp.list_workspace_files("missing", root=root)
    with pytest.raises(NotADirectoryError):
        wp.list_workspace_files("notes.txt", root=root)

    def fake_scandir(directory):
        class Entry:
            name = "ghost"

            def is_symlink(self):
                return False

            def is_dir(self, follow_symlinks=False):
                return False

            def stat(self, follow_symlinks=False):
                raise OSError("gone")

        class Scanner:
            def __enter__(self):
                return iter([Entry()])

            def __exit__(self, *exc):
                return False

        return Scanner()

    monkeypatch.setattr(wp.os, "scandir", fake_scandir)
    assert wp.list_workspace_files("", root=root)["entries"] == []
    monkeypatch.undo()

    assert wp.search_workspace_files("", root=root) == {
        "query": "",
        "entries": [],
        "truncated": False,
    }
    with pytest.raises(ValueError, match="invalid or too long"):
        wp.search_workspace_files("bad\x00", root=root)
    with pytest.raises(ValueError, match="invalid or too long"):
        wp.search_workspace_files("x" * 201, root=root)
    with pytest.raises(FileNotFoundError):
        wp.search_workspace_files("x", root=root.parent / "missing")
    found = wp.search_workspace_files("app", root=root)
    assert [entry["path"] for entry in found["entries"]] == ["src/app.py"]
    assert found["truncated"] is False
    limited = wp.search_workspace_files("s", root=root, limit=1)
    assert len(limited["entries"]) == 1
    assert limited["truncated"] is True

    def fake_walk(project, topdown=True, followlinks=False):
        yield str(project), ["src"], ["ghost.txt", "app.py"]
        yield str(project / "src"), [], []

    original_stat = Path.stat
    ghost_calls = {"count": 0}

    def fake_stat(self, follow_symlinks=False):
        if self.name == "ghost.txt":
            ghost_calls["count"] += 1
            if ghost_calls["count"] > 1:
                raise OSError("gone")
            return SimpleNamespace(st_mode=0o100644)
        return original_stat(self, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(wp.os, "walk", fake_walk)
    monkeypatch.setattr(wp.Path, "stat", fake_stat)
    error_scan = wp.search_workspace_files("ghost", root=root)
    assert error_scan["entries"] == []
    monkeypatch.undo()

    with pytest.raises(ValueError, match="file path is required"):
        wp.read_workspace_file("", root=root)
    with pytest.raises(FileNotFoundError):
        wp.read_workspace_file("missing.txt", root=root)
    with pytest.raises(IsADirectoryError):
        wp.read_workspace_file("src", root=root)
    fifo = root / "pipe"
    os.mkfifo(fifo)
    with pytest.raises(ValueError, match="regular files"):
        wp.read_workspace_file("pipe", root=root)
    (root / "data.bin").write_bytes(b"abc\x00def")
    assert wp.read_workspace_file("data.bin", root=root)["binary"] is True
    monkeypatch.setattr(wp, "MAX_FILE_BYTES", 4)
    truncated = wp.read_workspace_file("notes.txt", root=root)
    assert truncated["truncated"] is True
    assert truncated["content"] == "hell"


def test_workspace_git_command_errors_and_helpers(root, monkeypatch):
    monkeypatch.setattr(
        wp.subprocess,
        "run",
        lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("git")),
    )
    with pytest.raises(wp.GitUnavailableError, match="not installed"):
        wp._run_git(["status"], root)
    monkeypatch.setattr(
        wp.subprocess,
        "run",
        lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(["git"], 1)),
    )
    with pytest.raises(RuntimeError, match="timed out"):
        wp._run_git(["status"], root)
    monkeypatch.undo()

    assert wp._safe_status_path("") is False
    assert wp._safe_status_path("/abs") is False
    assert wp._safe_status_path("a\x00b") is False
    assert wp._safe_status_path("../x") is False
    assert wp._safe_status_path(".env") is False
    assert wp._safe_status_path("src/app.py") is True

    assert wp._parse_branch("## No commits yet on main") == ("main", False)
    assert wp._parse_branch("## Initial commit on main") == ("main", False)
    assert wp._parse_branch("## HEAD (no branch)") == ("HEAD", True)
    assert wp._parse_branch("## main...origin/main") == ("main", False)
    assert wp._parse_branch("## ") == ("HEAD", False)

    def result(returncode=0, stdout="", stderr=""):
        return subprocess.CompletedProcess(["git"], returncode, stdout, stderr)

    monkeypatch.setattr(wp, "_run_git", lambda args, root, **k: result(1, "", ""))
    assert wp._repo_root_inside(root, root) is None
    monkeypatch.setattr(wp, "_run_git", lambda args, root, **k: result(0, "", ""))
    assert wp._repo_root_inside(root, root) is None
    monkeypatch.setattr(
        wp, "_run_git", lambda args, root, **k: result(0, str(root), "")
    )
    assert wp._repo_root_inside(root, root) == root.resolve()
    monkeypatch.setattr(
        wp, "_run_git", lambda args, root, **k: result(0, str(root.parent), "")
    )
    assert wp._repo_root_inside(root, root) is None

    with pytest.raises(wp.InvalidGitFolderError):
        wp._git_folder("../outside", root)
    with pytest.raises(FileNotFoundError):
        wp._git_folder("missing", root)
    (root / "file.txt").write_text("x", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        wp._git_folder("file.txt", root)
    monkeypatch.setattr(wp, "_run_git", lambda args, root, **k: result(1, "", ""))
    with pytest.raises(RuntimeError, match="not a Git repository"):
        wp._require_git_repo(root)


def test_workspace_git_repo_operations(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.email", "t@example.test"], check=True
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.name", "Tester"], check=True
    )

    assert wp.list_git_repos(root=tmp_path / "missing")["repos"] == []
    repos = wp.list_git_repos(root=repo)
    assert repos["repos"][0] == {"path": ""}
    assert repos["folders"][0] == {"path": ""}

    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    status = wp.git_status(root=repo)
    assert status["is_repo"] is True
    assert {item["path"] for item in status["files"]} == {"a.txt"}

    staged = wp.git_stage("a.txt", root=repo)
    assert staged == {"ok": True, "path": "a.txt"}
    diff = wp.git_file_diff("a.txt", staged=True, root=repo)
    assert "one" in diff["diff"]
    (repo / "untracked.txt").write_text("SECRET\n", encoding="utf-8")
    untracked = wp.git_file_diff("untracked.txt", root=repo)
    assert "SECRET" in untracked["diff"]
    assert wp.git_unstage("a.txt", root=repo) == {"ok": True, "path": "a.txt"}
    assert wp.git_stage(None, root=repo)["path"] == ""
    unstaged = wp.git_unstage(None, root=repo)
    assert unstaged == {"ok": True, "path": ""}
    assert wp.git_stage("a.txt", root=repo)["ok"] is True

    branch_info = wp.git_list_branches(root=repo)
    assert branch_info["current"] in {"main", "master"}
    assert branch_info["detached"] is False
    current = branch_info["current"]
    assert wp.git_switch_branch(current, root=repo) == {"ok": True, "branch": current}
    with pytest.raises(ValueError, match="valid branch name"):
        wp.git_switch_branch("", root=repo)
    with pytest.raises(ValueError, match="does not exist"):
        wp.git_switch_branch("missing", root=repo)

    committed = wp.git_commit("Initial commit", root=repo)
    assert committed["ok"] is True
    assert committed["commit"]
    with pytest.raises(ValueError, match="message is required"):
        wp.git_commit("  ", root=repo)
    with pytest.raises(ValueError, match="invalid or too long"):
        wp.git_commit("bad\x00", root=repo)
    subprocess.run(["git", "-C", str(repo), "branch", "other"], check=True)
    assert wp.git_switch_branch("other", root=repo) == {"ok": True, "branch": "other"}

    assert wp._path_argument(None, repo) is None
    assert wp._path_argument(".", repo) is None
    assert wp._path_argument("a.txt", repo) == "a.txt"
    assert wp._is_untracked("a.txt", repo) is False
    assert wp._is_untracked("new.txt", repo) is True

    (repo / "new.txt").write_text("new\n", encoding="utf-8")
    assert wp.git_file_diff("new.txt", root=repo)["diff"].count("new") >= 1
    with pytest.raises(ValueError, match="file path is required"):
        wp.git_file_diff("", root=repo)

    # Parse status edge records with a mocked git call.
    monkeypatch.setattr(
        wp,
        "_require_git_repo",
        lambda project_root, folder=None: (repo, ""),
    )
    monkeypatch.setattr(wp, "_repo_root_inside", lambda target, project_root: repo)
    status_output = (
        "## main...origin/main\0"
        "?? new.txt\0"
        " M changed.txt\0"
        "R  renamed.txt\0old.txt\0"
        "bad\0"
        "!! ignored.txt\0"
        "../bad.txt\0"
        "A  .env\0"
    )
    monkeypatch.setattr(
        wp,
        "_run_git",
        lambda args, root, **k: subprocess.CompletedProcess(
            ["git"], 0, status_output, ""
        ),
    )
    parsed = wp.git_status(root=repo)
    by_path = {item["path"]: item for item in parsed["files"]}
    assert by_path["new.txt"]["untracked"] is True
    assert by_path["changed.txt"]["unstaged"] is True
    assert by_path["renamed.txt"]["old_path"] == "old.txt"
    assert ".env" not in by_path

    rename_unsafe = "R  new2.txt\0../old.txt\0"
    monkeypatch.setattr(
        wp,
        "_run_git",
        lambda args, root, **k: subprocess.CompletedProcess(
            ["git"], 0, rename_unsafe, ""
        ),
    )
    parsed = wp.git_status(root=repo)
    assert parsed["files"][0]["old_path"] is None

    monkeypatch.setattr(
        wp,
        "_run_git",
        lambda args, root, **k: subprocess.CompletedProcess(["git"], 1, "", ""),
    )
    with pytest.raises(RuntimeError, match="git status failed"):
        wp.git_status(root=repo)
    with pytest.raises(RuntimeError, match="git branches failed"):
        wp.git_list_branches(root=repo)

    monkeypatch.setattr(
        wp,
        "_run_git",
        lambda args, root, **k: subprocess.CompletedProcess(
            ["git"], 1, "", "switch failed"
        ),
    )
    with pytest.raises(RuntimeError, match="switch failed"):
        wp.git_switch_branch("other", root=repo)
    with pytest.raises(RuntimeError, match="switch failed"):
        wp.git_file_diff("a.txt", staged=True, root=repo)
    monkeypatch.setattr(wp, "_is_untracked", lambda relative, root: False)
    with pytest.raises(RuntimeError, match="switch failed"):
        wp.git_file_diff("a.txt", root=repo)
    with pytest.raises(RuntimeError, match="switch failed"):
        wp.git_stage("a.txt", root=repo)
    with pytest.raises(RuntimeError, match="switch failed"):
        wp.git_commit("msg", root=repo)

    monkeypatch.setattr(
        wp,
        "_run_git",
        lambda args, root, **k: subprocess.CompletedProcess(
            ["git"], 1, "", "Please tell me who you are"
        ),
    )
    real_unstage_blocked = wp._unstage_blocked_entries
    monkeypatch.setattr(wp, "_unstage_blocked_entries", lambda repo_root: None)
    with pytest.raises(RuntimeError, match="user name and email"):
        wp.git_commit("msg", root=repo)
    monkeypatch.setattr(wp, "_unstage_blocked_entries", real_unstage_blocked)

    # Checkout fallback and failure branches.
    calls = []

    def switch_fallback(args, root, **k):
        calls.append(args)
        if args[0] == "switch":
            return subprocess.CompletedProcess(
                ["git"], 1, "", "git: 'switch' is not a git command"
            )
        return subprocess.CompletedProcess(["git"], 0, "", "")

    monkeypatch.setattr(wp, "_run_git", switch_fallback)
    monkeypatch.setattr(
        wp,
        "git_list_branches",
        lambda **kwargs: {
            "current": "main",
            "branches": [{"name": "main", "current": True}, {"name": "other"}],
        },
    )
    assert wp.git_switch_branch("other", root=repo)["branch"] == "other"
    assert calls[-1][0] == "checkout"

    # Unstage fallback chain and failure.
    def unstage_calls(responses):
        iterator = iter(responses)
        return lambda args, root, **k: next(iterator)

    monkeypatch.setattr(
        wp,
        "_run_git",
        unstage_calls(
            [
                subprocess.CompletedProcess(["git"], 1, "", "no restore"),
                subprocess.CompletedProcess(["git"], 1, "", "no reset"),
                subprocess.CompletedProcess(["git"], 0, "", ""),
            ]
        ),
    )
    wp._unstage_paths(repo, "a.txt")
    monkeypatch.setattr(
        wp,
        "_run_git",
        unstage_calls(
            [
                subprocess.CompletedProcess(["git"], 1, "", "no restore"),
                subprocess.CompletedProcess(["git"], 1, "", "no reset"),
                subprocess.CompletedProcess(["git"], 1, "", ""),
            ]
        ),
    )
    with pytest.raises(RuntimeError, match="unstage failed"):
        wp._unstage_paths(repo, "a.txt")

    captured = []

    def blocked_entries(args, root, **k):
        if args[0] == "diff":
            return subprocess.CompletedProcess(["git"], 0, ".env\0a.txt\0", "")
        captured.append(args)
        return subprocess.CompletedProcess(["git"], 0, "", "")

    monkeypatch.setattr(wp, "_run_git", blocked_entries)
    wp._unstage_blocked_entries(repo)
    assert any(".env" in args for args in captured)

    monkeypatch.setattr(
        wp,
        "_run_git",
        lambda args, root, **k: subprocess.CompletedProcess(["git"], 1, "", ""),
    )
    with pytest.raises(RuntimeError, match="git diff failed"):
        wp._unstage_blocked_entries(repo)
    monkeypatch.setattr(wp, "_unstage_blocked_entries", lambda repo_root: None)
    with pytest.raises(RuntimeError, match="git commit failed"):
        wp.git_commit("msg", root=repo)

    # Commit with unavailable rev-parse and mocked success.
    def commit_success(args, root, **k):
        if args[0] == "commit":
            return subprocess.CompletedProcess(["git"], 0, "", "")
        return subprocess.CompletedProcess(["git"], 1, "", "")

    monkeypatch.setattr(wp, "_unstage_blocked_entries", lambda repo_root: None)
    monkeypatch.setattr(wp, "_run_git", commit_success)
    result = wp.git_commit("msg", root=repo)
    assert result == {"ok": True, "commit": "", "message": "msg"}

    # Diff truncation and untracked failure.
    monkeypatch.setattr(wp, "_is_untracked", lambda relative, root: True)
    monkeypatch.setattr(
        wp,
        "_run_git",
        lambda args, root, **k: subprocess.CompletedProcess(
            ["git"], 1, "diff --git a b\nlong", ""
        ),
    )
    monkeypatch.setattr(wp, "MAX_DIFF_CHARS", 5)
    diff = wp.git_file_diff("a.txt", root=repo)
    assert diff["truncated"] is True
    assert diff["diff"] == "diff "
    monkeypatch.setattr(
        wp,
        "_run_git",
        lambda args, root, **k: subprocess.CompletedProcess(["git"], 2, "", "bad"),
    )
    with pytest.raises(RuntimeError, match="bad"):
        wp.git_file_diff("a.txt", root=repo)

    # Git folder validation error path in switch.
    monkeypatch.setattr(wp, "MAX_REPO_SCAN_VISITS", 0)
    assert wp.list_git_repos(root=repo)["truncated"] is True
    monkeypatch.setattr(wp, "MAX_REPO_SCAN_VISITS", 5000)
    (repo / "sub").mkdir()
    (repo / "sub" / ".git").mkdir()
    (repo / "link").symlink_to(repo / "sub")
    listed = wp.list_git_repos(root=repo)
    assert {"path": "sub"} in listed["folders"]


def _write_queue(data):
    Path(tq.TASK_QUEUE_FILE).write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture()
def queue(tmp_path, monkeypatch):
    path = tmp_path / "queue.json"
    monkeypatch.setattr(tq, "TASK_QUEUE_FILE", str(path))
    published = []
    monkeypatch.setattr(
        tq, "publish_live_change", lambda topic: published.append(topic)
    )
    return {"path": path, "published": published}


def test_task_cleaners_and_load_write(queue):
    cid = "12345678-1234-1234-1234-123456789abc"
    assert tq._clean_attachment(None) is None
    assert tq._clean_attachment({}) is None
    assert tq._clean_attachment({"bad": object()}) is None
    assert tq._clean_attachment({"name": "a.txt", "size": 1}) == {
        "name": "a.txt",
        "size": 1,
    }
    assert tq._clean_skills("bad") == []
    assert tq._clean_skills([" a ", "a", "", 5, "x" * 200]) == ["a", "5", "x" * 100]
    assert tq._clean_task("bad") is None
    assert tq._clean_task({"text": "   "}) is None
    task = tq._clean_task({"id": "i", "text": " hi ", "failed": True, "skills": ["s"]})
    assert task == {
        "id": "i",
        "text": " hi ",
        "attachment": None,
        "skills": ["s"],
        "failed": True,
    }
    assert tq._clean_running("bad") is None
    assert tq._clean_running({"text": "x"}) is None
    assert tq._clean_running({"turn_id": "t", "text": ""}) is None
    running = tq._clean_running(
        {
            "turn_id": "turn",
            "text": "run",
            "failed": True,
            "started_at": "bad",
            "cancel_action": "skip",
        }
    )
    assert running["started_at"] == 0.0
    assert running["cancel_action"] == "skip"
    assert "failed" not in running
    assert (
        tq._clean_running({"turn_id": "t", "text": "x", "cancel_action": "bad"}).get(
            "cancel_action"
        )
        is None
    )

    assert tq._load_unlocked() == {}
    queue["path"].write_text("{bad", encoding="utf-8")
    assert tq._load_unlocked() == {}
    queue["path"].write_text("[1]", encoding="utf-8")
    assert tq._load_unlocked() == {}

    _write_queue(
        {
            "bad-id": {"items": [{"text": "x"}]},
            cid: {
                "items": [
                    {"text": "ok"},
                    "bad",
                    {"text": ""},
                ],
                "running": {"turn_id": "t", "text": "running"},
                "paused": True,
                "approval_hold_until": 50,
                "updated_at": "bad",
            },
            "87654321-4321-4321-4321-210987654321": {
                "items": [],
                "running": None,
                "paused": True,
            },
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa": "bad",
        }
    )
    loaded = tq._load_unlocked()
    assert list(loaded) == [cid]
    assert loaded[cid]["paused"] is True
    assert loaded[cid]["running"]["turn_id"] == "t"
    assert loaded[cid]["updated_at"] == 0.0

    assert tq._state(None) == {"items": [], "paused": False, "running": None}
    entry = {"items": [{"id": "a"}], "paused": True, "running": {"turn_id": "t"}}
    state = tq._state(entry)
    assert state["paused"] is True and state["running"] == {"turn_id": "t"}

    tq._write_unlocked(
        {
            cid: {
                "items": [{"id": "a"}],
                "running": None,
                "paused": True,
                "approval_hold_until": 99,
            },
            "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb": {
                "items": [],
                "running": None,
            },
        }
    )
    saved = json.loads(queue["path"].read_text(encoding="utf-8"))
    assert list(saved) == [cid]
    assert saved[cid]["approval_hold_until"] == 99
    assert queue["published"] == ["queue"]


def test_task_queue_mutations_and_holds(queue):
    cid = "12345678-1234-1234-1234-123456789abc"
    other = "87654321-4321-4321-4321-210987654321"
    assert tq.task_queue_state("bad")["items"] == []
    with pytest.raises(ValueError, match="invalid conversation"):
        tq.enqueue_task("bad", {"text": "x"})
    with pytest.raises(ValueError, match="invalid task"):
        tq.enqueue_task(cid, {"text": ""})

    state = tq.enqueue_task(cid, {"text": "first", "failed": True}, now=10)
    first_id = state["items"][0]["id"]
    assert "failed" not in state["items"][0]
    assert tq.list_queue_conversation_ids() == [cid]
    second = tq.enqueue_task(cid, {"text": "second"}, now=11)
    second_id = second["items"][1]["id"]

    assert tq.edit_task(cid, first_id, "  ") is None
    assert tq.edit_task("bad", first_id, "x") is None
    assert tq.edit_task(cid, "missing", "x") is None
    assert tq.edit_task(cid, first_id, " edited ")["items"][0]["text"] == "edited"

    assert tq.move_task("bad", first_id, 1) is None
    assert tq.move_task(cid, "missing", 1) is None
    assert tq.move_task(cid, first_id, -1)["items"][0]["id"] == first_id
    assert tq.move_task(cid, first_id, 1)["items"][0]["id"] == second_id
    assert tq.move_task(cid, first_id, 0)["items"][0]["id"] == second_id
    assert tq.move_task(cid, first_id, -1)["items"][0]["id"] == first_id

    with pytest.raises(ValueError, match="invalid queue index"):
        tq.move_task_to_index(cid, first_id, True)
    with pytest.raises(ValueError, match="invalid queue index"):
        tq.move_task_to_index(cid, first_id, -1)
    assert tq.move_task_to_index("bad", first_id, 0) is None
    assert tq.move_task_to_index(cid, "missing", 0) is None
    with pytest.raises(ValueError, match="invalid queue index"):
        tq.move_task_to_index(cid, first_id, 5)
    assert tq.move_task_to_index(cid, first_id, 0)["items"][0]["id"] == first_id
    assert tq.move_task_to_index(cid, first_id, 1)["items"][1]["id"] == first_id

    assert tq.set_paused(cid, True, now=20)["paused"] is True
    assert tq.list_queue_conversation_ids() == []
    assert tq.set_paused(other, True)["paused"] is False
    assert tq.set_paused(cid, False)["paused"] is False

    # Approval holds.
    assert tq.approval_hold_active(cid, now=10) is False
    assert tq.set_approval_hold("bad") is False
    assert tq.set_approval_hold(other) is False
    assert tq.set_approval_hold(cid, now=100, seconds=0.1) is True
    assert tq.approval_hold_active(cid, now=100.5) is True
    assert tq.approval_hold_active(cid, now=102) is False
    assert tq.clear_approval_hold(other) is False
    assert tq.clear_approval_hold(cid) is True
    assert tq.clear_approval_hold(cid) is False

    # Remove and retry.
    assert tq.remove_task("bad", first_id) is None
    assert tq.remove_task(cid, "missing") is None
    assert tq.retry_task("bad", first_id) is None
    assert tq.retry_task(cid, first_id) is None
    assert tq.retry_task(cid, "missing") is None

    tq.replace_waiting(cid, [{"text": "waiting"}], False, now=30)
    popped = tq.pop_next_task(cid, "turn-1", now=31)
    assert popped["turn_id"] == "turn-1"
    assert popped["started_at"] == 31.0
    assert tq.pop_next_task(cid, "turn-2", now=32) is None
    assert tq.approval_hold_active(cid, now=0) is False

    assert tq.request_cancel_running(cid, "bad") == ""
    assert tq.request_cancel_running(other, "stop") == ""
    assert tq.request_cancel_running(cid, "stop") == "turn-1"
    assert tq.cancel_action_for_running(cid, "turn-1") == "stop"
    assert tq.cancel_action_for_running(cid, "wrong") == ""
    assert tq.cancel_action_for_running("bad", "turn-1") == ""
    assert tq.complete_running("bad", "turn-1")["running"] is None
    assert tq.complete_running(cid, "wrong")["running"]["turn_id"] == "turn-1"
    assert tq.complete_running(cid, "turn-1")["running"] is None

    # Fail a running task puts it back as failed.
    tq.replace_waiting(cid, [{"text": "next"}], False, now=40)
    tq.pop_next_task(cid, "turn-3", now=41)
    failed_state = tq.fail_running(cid, "turn-3")
    assert failed_state["items"][0]["failed"] is True
    assert failed_state["running"] is None
    retried = tq.retry_task(cid, failed_state["items"][0]["id"])
    assert retried["items"][0]["text"] == "next"
    assert "failed" not in retried["items"][0]

    # Fail truncates a full queue to make room.
    for index in range(tq.TASK_QUEUE_LIMIT - 1):
        tq.enqueue_task(cid, {"text": f"fill {index}"})
    tq.pop_next_task(cid, "turn-full", now=50)
    full = tq.fail_running(cid, "turn-full")
    assert len(full["items"]) == tq.TASK_QUEUE_LIMIT

    # Pop refuses paused, failed-first, empty.
    assert tq.pop_next_task("bad", "t", 1) is None
    tq.set_paused(cid, True)
    assert tq.pop_next_task(cid, "t", 1) is None
    tq.set_paused(cid, False)
    _write_queue(
        {
            cid: {
                "items": [{"id": "f", "text": "failed", "failed": True}],
                "running": None,
                "paused": False,
            }
        }
    )
    assert tq.pop_next_task(cid, "t", 1) is None

    # clear_waiting / clear_conversation / replace_waiting validations.
    assert tq.clear_waiting("bad")["items"] == []
    cleared = tq.clear_waiting(cid)
    assert cleared == {"items": [], "paused": False, "running": None}
    tq.clear_conversation("bad")
    tq.clear_conversation(cid)
    assert tq.task_queue_state(cid)["items"] == []

    with pytest.raises(ValueError, match="invalid conversation"):
        tq.replace_waiting("bad", [], False)
    with pytest.raises(ValueError, match="invalid tasks"):
        tq.replace_waiting(cid, "bad", False)
    replaced = tq.replace_waiting(cid, [{"text": ""}, {"text": "one"}], True, now=60)
    assert replaced["paused"] is True
    assert len(replaced["items"]) == 1
    monkeypatch_limit = tq.TASK_QUEUE_LIMIT
    tq.TASK_QUEUE_LIMIT = 1
    try:
        limited = tq.replace_waiting(cid, [{"text": "a"}, {"text": "b"}], False)
        assert len(limited["items"]) == 1
    finally:
        tq.TASK_QUEUE_LIMIT = monkeypatch_limit

    # Empty queue cannot pop; running blocks pause clearing until completion.
    empty = tq.replace_waiting(cid, [], False)
    assert empty["items"] == []

    # Task queue full error.
    tq.replace_waiting(cid, [], False)
    for index in range(tq.TASK_QUEUE_LIMIT):
        tq.enqueue_task(cid, {"text": f"item {index}"})
    with pytest.raises(tq.TaskQueueFull):
        tq.enqueue_task(cid, {"text": "overflow"})

    # Failed retry ignores a task without failed flag already covered above.

    # Running with items paused keeps paused on completion.
    tq.replace_waiting(cid, [{"text": "a"}, {"text": "b"}], True, now=70)
    tq.set_paused(cid, False)
    tq.pop_next_task(cid, "turn-4", now=71)
    tq.set_paused(cid, True)
    tq.enqueue_task(cid, {"text": "queued"})
    completed = tq.complete_running(cid, "turn-4")
    assert completed["paused"] is True

    # Removing last item while running keeps pause only if work remains.
    tq.replace_waiting(cid, [{"text": "solo"}], True, now=80)
    tq.set_paused(cid, False)
    tq.pop_next_task(cid, "turn-5", now=81)
    tq.set_paused(cid, True)
    removed = tq.remove_task(
        cid, tq.enqueue_task(cid, {"text": "temp"})["items"][0]["id"]
    )
    assert removed["paused"] is True


def test_task_queue_recover_stale(queue):
    cid = "12345678-1234-1234-1234-123456789abc"
    assert tq._matching_running({}, "t") is None
    assert tq._matching_running({"running": "bad"}, "t") is None
    assert tq._matching_running({"running": {"turn_id": "x"}}, "t") is None
    assert tq._matching_running({"running": {"turn_id": "t"}}, "t") == {"turn_id": "t"}

    tq.recover_stale_running()
    assert not queue["path"].exists()

    _write_queue(
        {
            cid: {
                "items": [{"id": "a", "text": "queued"}],
                "running": {"turn_id": "turn", "text": "crashed"},
            },
            "87654321-4321-4321-4321-210987654321": {
                "items": [{"id": "b", "text": "still"}],
                "running": "bad",
            },
        }
    )
    tq.recover_stale_running()
    saved = json.loads(queue["path"].read_text(encoding="utf-8"))
    assert saved[cid]["running"] is None
    assert saved[cid]["items"][0]["failed"] is True
    assert saved[cid]["items"][0]["text"] == "crashed"
    assert saved["87654321-4321-4321-4321-210987654321"]["running"] is None

    # Running stored with invalid task text is dropped during recovery.
    _write_queue(
        {
            cid: {
                "items": [],
                "running": {"turn_id": "turn", "text": "valid"},
            }
        }
    )
    tq.recover_stale_running()
    saved = json.loads(queue["path"].read_text(encoding="utf-8"))
    assert len(saved[cid]["items"]) == 1

    # Full queue recovery trims to the limit.
    _write_queue(
        {
            cid: {
                "items": [
                    {"id": str(i), "text": "x"} for i in range(tq.TASK_QUEUE_LIMIT)
                ],
                "running": {"turn_id": "turn", "text": "crashed"},
            }
        }
    )
    tq.recover_stale_running()
    saved = json.loads(queue["path"].read_text(encoding="utf-8"))
    assert len(saved[cid]["items"]) == tq.TASK_QUEUE_LIMIT
    assert saved[cid]["items"][0]["failed"] is True
