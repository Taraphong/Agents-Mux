"""Tests for the right sidebar file listing and git helpers."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from core import workspace_panel as panel


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "sidebar@test.invalid")
    git(tmp_path, "config", "user.name", "Sidebar Test")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    (tmp_path / "workspace").mkdir()
    (tmp_path / "workspace" / "note.txt").write_text("note\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "Initial commit")
    return tmp_path


def test_listing_hides_secrets_runtime_state_and_symlinks(tmp_path: Path) -> None:
    (tmp_path / "visible.txt").write_text("ok\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (tmp_path / ".app-settings.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "certs").mkdir()
    (tmp_path / "certs" / "key.pem").write_text("secret\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("rules\n", encoding="utf-8")
    (tmp_path / "alias.txt").symlink_to(tmp_path / "visible.txt")

    listing = panel.list_workspace_files("", root=tmp_path)
    names = [entry["name"] for entry in listing["entries"]]
    assert names == ["visible.txt"]
    assert listing["entries"][0]["kind"] == "file"
    assert listing["entries"][0]["size"] == 3


def test_listing_navigates_folders_and_rejects_escape(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("x = 1\n", encoding="utf-8")

    root_listing = panel.list_workspace_files("", root=tmp_path)
    assert root_listing["entries"][0]["kind"] == "directory"

    nested = panel.list_workspace_files("src", root=tmp_path)
    assert nested["path"] == "src"
    assert nested["parent"] == ""
    assert [entry["path"] for entry in nested["entries"]] == ["src/main.py"]

    for bad in ("../", "src/../../etc", "/etc", "~/.ssh", ".git", ".env"):
        with pytest.raises(ValueError):
            panel.list_workspace_files(bad, root=tmp_path)
    with pytest.raises(FileNotFoundError):
        panel.list_workspace_files("missing", root=tmp_path)


def test_git_status_stage_diff_unstage_and_commit(repo: Path) -> None:
    before = panel.git_status(root=repo)
    assert before["is_repo"] is True
    assert before["files"] == []

    (repo / "src" / "app.py").write_text("print('changed')\n", encoding="utf-8")
    (repo / "new.txt").write_text("fresh\n", encoding="utf-8")

    status = panel.git_status(root=repo)
    files = {item["path"]: item for item in status["files"]}
    assert files["src/app.py"]["unstaged"] is True
    assert files["src/app.py"]["staged"] is False
    assert files["new.txt"]["untracked"] is True

    diff = panel.git_file_diff("src/app.py", root=repo)
    assert "changed" in diff["diff"]
    untracked_diff = panel.git_file_diff("new.txt", root=repo)
    assert "fresh" in untracked_diff["diff"]

    panel.git_stage("src/app.py", root=repo)
    staged = {item["path"]: item for item in panel.git_status(root=repo)["files"]}
    assert staged["src/app.py"]["staged"] is True
    assert (
        "changed" in panel.git_file_diff("src/app.py", staged=True, root=repo)["diff"]
    )

    panel.git_unstage("src/app.py", root=repo)
    unstaged = {item["path"]: item for item in panel.git_status(root=repo)["files"]}
    assert unstaged["src/app.py"]["staged"] is False

    panel.git_stage(None, root=repo)
    with pytest.raises(ValueError):
        panel.git_commit("  ", root=repo)
    committed = panel.git_commit("Update app and add new file", root=repo)
    assert committed["commit"]
    assert panel.git_status(root=repo)["files"] == []


def test_git_helpers_reject_missing_repo_and_unsafe_paths(tmp_path: Path) -> None:
    assert panel.git_status(root=tmp_path)["is_repo"] is False
    with pytest.raises(RuntimeError):
        panel.git_stage("x.txt", root=tmp_path)

    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        panel.git_stage(".env", root=repo)
    with pytest.raises(ValueError):
        panel.git_file_diff("../outside.txt", root=repo)
