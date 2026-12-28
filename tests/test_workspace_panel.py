"""Tests for the right sidebar file listing and git helpers."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from flask import Flask

import routes.workspace as workspace_routes
from core import workspace_panel as panel
from core.messages import status_message
from routes.workspace import workspace_bp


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


def test_listing_shows_hidden_files_but_keeps_secrets_blocked(
    tmp_path: Path,
) -> None:
    (tmp_path / ".gitignore").write_text("*.log\n", encoding="utf-8")
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "ci.yml").write_text("on: push\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (tmp_path / ".app-auth.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[core]\n", encoding="utf-8")

    listing = panel.list_workspace_files("", root=tmp_path)
    names = [entry["name"] for entry in listing["entries"]]
    assert names == [".github", ".gitignore"]
    nested = panel.list_workspace_files(".github", root=tmp_path)
    assert [entry["path"] for entry in nested["entries"]] == [".github/ci.yml"]
    assert panel.read_workspace_file(".gitignore", root=tmp_path)["content"] == (
        "*.log\n"
    )
    for blocked in (".env", ".app-auth.json", ".git"):
        with pytest.raises(ValueError):
            panel.list_workspace_files(blocked, root=tmp_path)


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


@pytest.fixture()
def api(repo: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(panel, "PROJECT_ROOT", repo)
    monkeypatch.setattr(workspace_routes, "log_event", lambda *_args, **_kwargs: None)
    application = Flask(__name__)
    application.register_blueprint(workspace_bp)
    return application.test_client(), repo


def test_api_lists_project_files_and_rejects_outside_paths(api) -> None:
    http, repo = api
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")

    root = http.get("/api/workspace/files")
    assert root.status_code == 200
    names = {entry["name"] for entry in root.get_json()["entries"]}
    assert {"README.md", "src", "workspace", ".gitignore"} <= names
    assert ".env" not in names

    nested = http.get("/api/workspace/files?path=src")
    assert nested.status_code == 200
    body = nested.get_json()
    assert body["path"] == "src"
    assert [entry["path"] for entry in body["entries"]] == ["src/app.py"]

    invalid = status_message("en", "workspace_path_invalid")
    for unsafe in ("..", "src/../../etc", "/etc", "~/.ssh", ".git", ".env"):
        response = http.get(f"/api/workspace/files?path={unsafe}")
        assert response.status_code == 400, unsafe
        assert response.get_json()["error"] == invalid

    missing = http.get("/api/workspace/files?path=missing")
    assert missing.status_code == 404
    assert missing.get_json()["error"] == status_message(
        "en", "workspace_path_not_found"
    )

    not_dir = http.get("/api/workspace/files?path=README.md")
    assert not_dir.status_code == 400
    assert not_dir.get_json()["error"] == invalid


def test_api_git_diff_stage_unstage_and_commit_flow(api) -> None:
    http, repo = api
    before = http.get("/api/workspace/git/status")
    assert before.status_code == 200
    assert before.get_json()["is_repo"] is True
    assert before.get_json()["files"] == []

    (repo / "src" / "app.py").write_text("print('changed')\n", encoding="utf-8")
    (repo / "new.txt").write_text("fresh\n", encoding="utf-8")
    assert http.get("/api/workspace/git/status").status_code == 200

    status = http.get("/api/workspace/git/status").get_json()
    files = {item["path"]: item for item in status["files"]}
    assert files["src/app.py"]["unstaged"] is True
    assert files["new.txt"]["untracked"] is True

    diff = http.get("/api/workspace/git/diff?path=src/app.py")
    assert diff.status_code == 200
    assert "changed" in diff.get_json()["diff"]
    untracked = http.get("/api/workspace/git/diff?path=new.txt")
    assert untracked.status_code == 200
    assert "fresh" in untracked.get_json()["diff"]

    staged = http.post("/api/workspace/git/stage", json={"path": "src/app.py"})
    assert staged.status_code == 200
    assert staged.get_json()["ok"] is True
    status = http.get("/api/workspace/git/status").get_json()
    files = {item["path"]: item for item in status["files"]}
    assert files["src/app.py"]["staged"] is True
    cached_diff = http.get("/api/workspace/git/diff?path=src/app.py&staged=1")
    assert cached_diff.status_code == 200
    assert "changed" in cached_diff.get_json()["diff"]

    unstaged = http.post("/api/workspace/git/unstage", json={"path": "src/app.py"})
    assert unstaged.status_code == 200
    assert unstaged.get_json()["ok"] is True
    status = http.get("/api/workspace/git/status").get_json()
    files = {item["path"]: item for item in status["files"]}
    assert files["src/app.py"]["staged"] is False

    stage_all = http.post("/api/workspace/git/stage", json={})
    assert stage_all.status_code == 200
    status = http.get("/api/workspace/git/status").get_json()
    assert all(item["staged"] for item in status["files"])

    unstage_all = http.post("/api/workspace/git/unstage", json={})
    assert unstage_all.status_code == 200
    assert not any(
        item["staged"]
        for item in http.get("/api/workspace/git/status").get_json()["files"]
    )
    assert http.post("/api/workspace/git/stage", json={}).status_code == 200

    for payload in ({}, {"message": "   "}, {"message": 42}):
        response = http.post("/api/workspace/git/commit", json=payload)
        assert response.status_code == 400
        assert response.get_json()["error"] == status_message(
            "en", "workspace_git_message_required"
        )

    committed = http.post(
        "/api/workspace/git/commit", json={"message": "API test commit"}
    )
    assert committed.status_code == 200
    body = committed.get_json()
    assert body["ok"] is True
    assert body["commit"]
    assert body["message"] == "API test commit"
    assert http.get("/api/workspace/git/status").get_json()["files"] == []
    log = subprocess.run(
        ["git", "-C", str(repo), "log", "-1", "--pretty=%s"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert log.stdout.strip() == "API test commit"


def test_git_folder_selection_uses_nested_repository(
    repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    nested = repo / "workspace" / "nested"
    nested.mkdir(parents=True)
    git(nested, "init", "-q")
    git(nested, "config", "user.email", "sidebar@test.invalid")
    git(nested, "config", "user.name", "Sidebar Test")
    (nested / "file.txt").write_text("first\n", encoding="utf-8")
    git(nested, "add", "-A")
    git(nested, "commit", "-q", "-m", "Nested init")

    repos = panel.list_git_repos(root=repo)
    assert [item["path"] for item in repos["repos"]] == ["", "workspace/nested"]
    assert {"", "src", "workspace", "workspace/nested"} <= {
        item["path"] for item in repos["folders"]
    }
    assert repos["truncated"] is False

    status = panel.git_status(root=repo, folder="workspace/nested")
    assert status["is_repo"] is True
    assert status["branch"]
    assert status["folder"] == "workspace/nested"

    (nested / "file.txt").write_text("second\n", encoding="utf-8")
    files = {
        item["path"]: item
        for item in panel.git_status(root=repo, folder="workspace/nested")["files"]
    }
    assert files["file.txt"]["unstaged"] is True
    diff = panel.git_file_diff("file.txt", root=repo, folder="workspace/nested")
    assert "second" in diff["diff"]

    panel.git_stage("file.txt", root=repo, folder="workspace/nested")
    committed = panel.git_commit("Nested change", root=repo, folder="workspace/nested")
    assert committed["commit"]
    assert panel.git_status(root=repo, folder="workspace/nested")["files"] == []
    branches = panel.git_list_branches(root=repo, folder="workspace/nested")
    assert branches["current"]

    plain = tmp_path_factory.mktemp("plain")
    (plain / "notes").mkdir()
    assert panel.git_status(root=plain, folder="notes")["is_repo"] is False
    with pytest.raises(RuntimeError):
        panel.git_stage(None, root=plain, folder="notes")
    plain_listing = panel.list_git_repos(root=plain)
    assert plain_listing["repos"] == []
    assert [item["path"] for item in plain_listing["folders"]] == ["", "notes"]
    for bad in ("../outside", ".git", "workspace/../.."):
        with pytest.raises(ValueError):
            panel.git_status(root=repo, folder=bad)
    with pytest.raises(FileNotFoundError):
        panel.git_status(root=repo, folder="workspace/missing")
    with pytest.raises(NotADirectoryError):
        panel.git_status(root=repo, folder="README.md")


def test_secret_names_are_hidden_case_insensitively_and_env_example_is_readable(
    tmp_path: Path,
) -> None:
    (tmp_path / "README.md").write_text("readme\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("KEY=value\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "Certs").mkdir()
    (tmp_path / "Certs" / "note.txt").write_text("secret\n", encoding="utf-8")
    blocked_files = (
        ".ENV",
        ".Env.Local",
        ".env.production",
        "id_rsa",
        "ID_RSA.pub",
        "id_ed25519",
        ".git-credentials",
        ".NETRC",
        ".npmrc",
        ".pypirc",
        "cert.p12",
        "cert.PFX",
        "cert.pem",
        "cert.KEY",
        "AGENTS.md",
    )
    for name in blocked_files:
        (tmp_path / name).write_text("dummy\n", encoding="utf-8")

    names = {
        entry["name"]
        for entry in panel.list_workspace_files("", root=tmp_path)["entries"]
    }
    assert names == {"README.md", ".env.example", "src"}
    assert [
        entry["path"]
        for entry in panel.search_workspace_files("env", root=tmp_path)["entries"]
    ] == [".env.example"]
    assert panel.search_workspace_files("rsa", root=tmp_path)["entries"] == []
    assert panel.search_workspace_files("cert", root=tmp_path)["entries"] == []
    assert panel.search_workspace_files("agents", root=tmp_path)["entries"] == []
    assert panel.read_workspace_file(".env.example", root=tmp_path)["content"] == (
        "KEY=value\n"
    )
    for name in blocked_files + (".env", "Certs", "Certs/note.txt"):
        with pytest.raises(ValueError):
            panel.read_workspace_file(name, root=tmp_path)
        with pytest.raises(ValueError):
            panel.list_workspace_files(name, root=tmp_path)


def test_stage_all_and_commit_skip_hidden_files(repo: Path) -> None:
    for name in (".env", ".git-credentials", "AGENTS.md", "Certs"):
        if name == "Certs":
            (repo / name).mkdir()
            (repo / name / "note.txt").write_text("dummy\n", encoding="utf-8")
        else:
            (repo / name).write_text("dummy\n", encoding="utf-8")
    (repo / "src" / "app.py").write_text("print('changed')\n", encoding="utf-8")
    (repo / "new.txt").write_text("fresh\n", encoding="utf-8")

    status = panel.git_status(root=repo)
    assert {item["path"] for item in status["files"]} == {
        "src/app.py",
        "new.txt",
    }

    panel.git_stage(None, root=repo)
    cached = subprocess.run(
        ["git", "-C", str(repo), "diff", "--cached", "--name-only", "-z"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split("\0")
    assert {path for path in cached if path} == {"src/app.py", "new.txt"}

    committed = panel.git_commit("Visible changes only", root=repo)
    assert committed["commit"]
    committed_files = subprocess.run(
        ["git", "-C", str(repo), "show", "--name-only", "--pretty=", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    assert set(committed_files) == {"src/app.py", "new.txt"}
    tracked = subprocess.run(
        ["git", "-C", str(repo), "ls-files"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    for name in (".env", ".git-credentials", "AGENTS.md", "Certs/note.txt"):
        assert name not in tracked
    assert panel.git_status(root=repo)["files"] == []


def test_commit_excludes_hidden_files_already_staged(repo: Path) -> None:
    git(repo, "config", "user.email", "sidebar@test.invalid")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (repo / ".NETRC").write_text("machine example\n", encoding="utf-8")
    git(repo, "add", ".env", ".NETRC")
    (repo / "new.txt").write_text("fresh\n", encoding="utf-8")
    panel.git_stage(None, root=repo)

    head_before = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    committed = panel.git_commit("Only visible work", root=repo)
    assert committed["commit"]
    assert committed["commit"] != head_before
    committed_files = subprocess.run(
        ["git", "-C", str(repo), "show", "--name-only", "--pretty=", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    assert committed_files == ["new.txt"]
    status = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "-z"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split("\0")
    assert "?? .env" in status
    assert "?? .NETRC" in status
    with pytest.raises(RuntimeError):
        panel.git_commit("Nothing visible", root=repo)


def test_git_folder_listing_keeps_scanning_after_folder_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a", "b", "c"):
        (tmp_path / name).mkdir()
    nested = tmp_path / "c" / "repo"
    nested.mkdir()
    git(nested, "init", "-q")

    monkeypatch.setattr(panel, "MAX_GIT_FOLDERS", 2)
    listing = panel.list_git_repos(root=tmp_path)

    assert len(listing["folders"]) == 2
    assert "c/repo" in {item["path"] for item in listing["repos"]}


def test_git_folder_listing_does_not_descend_into_repositories(
    tmp_path: Path,
) -> None:
    outer = tmp_path / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)
    git(outer, "init", "-q")
    git(inner, "init", "-q")

    listing = panel.list_git_repos(root=tmp_path)

    repos = {item["path"] for item in listing["repos"]}
    folders = {item["path"] for item in listing["folders"]}
    assert "outer" in repos
    assert "outer/inner" not in repos
    assert "outer" in folders
    assert "outer/inner" not in folders


def test_api_lists_repos_and_uses_selected_git_folder(api) -> None:
    http, repo = api
    nested = repo / "workspace" / "nested"
    nested.mkdir(parents=True)
    git(nested, "init", "-q")
    git(nested, "config", "user.email", "sidebar@test.invalid")
    git(nested, "config", "user.name", "Sidebar Test")
    (nested / "note.txt").write_text("one\n", encoding="utf-8")
    git(nested, "add", "-A")
    git(nested, "commit", "-q", "-m", "Nested init")

    repos = http.get("/api/workspace/git/repos")
    assert repos.status_code == 200
    assert [item["path"] for item in repos.get_json()["repos"]] == [
        "",
        "workspace/nested",
    ]
    assert "" in {item["path"] for item in repos.get_json()["folders"]}
    assert "workspace/nested" in {item["path"] for item in repos.get_json()["folders"]}

    status = http.get("/api/workspace/git/status?folder=workspace/nested")
    assert status.status_code == 200
    assert status.get_json()["is_repo"] is True
    assert status.get_json()["folder"] == "workspace/nested"

    (nested / "note.txt").write_text("two\n", encoding="utf-8")
    diff = http.get("/api/workspace/git/diff?path=note.txt&folder=workspace/nested")
    assert diff.status_code == 200
    assert "two" in diff.get_json()["diff"]

    staged = http.post(
        "/api/workspace/git/stage",
        json={"path": "note.txt", "folder": "workspace/nested"},
    )
    assert staged.status_code == 200
    branches = http.get("/api/workspace/git/branches?folder=workspace/nested")
    assert branches.status_code == 200
    assert branches.get_json()["current"]

    committed = http.post(
        "/api/workspace/git/commit",
        json={"message": "Folder commit", "folder": "workspace/nested"},
    )
    assert committed.status_code == 200
    assert committed.get_json()["commit"]
    log = subprocess.run(
        ["git", "-C", str(nested), "log", "-1", "--pretty=%s"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert log.stdout.strip() == "Folder commit"

    invalid = status_message("en", "workspace_path_invalid")
    for bad in ("../outside", ".git"):
        response = http.get(f"/api/workspace/git/status?folder={bad}")
        assert response.status_code == 400, bad
        assert response.get_json()["error"] == invalid
    missing = http.get("/api/workspace/git/status?folder=workspace/missing")
    assert missing.status_code == 404
    assert missing.get_json()["error"] == status_message(
        "en", "workspace_path_not_found"
    )


def test_git_lists_and_switches_branches(
    repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    initial = panel.git_list_branches(root=repo)
    current = initial["current"]
    assert current
    assert any(
        item["name"] == current and item["current"] for item in initial["branches"]
    )

    git(repo, "branch", "feature/sidebar")
    listed = panel.git_list_branches(root=repo)
    assert "feature/sidebar" in {item["name"] for item in listed["branches"]}
    assert listed["current"] == current

    switched = panel.git_switch_branch("feature/sidebar", root=repo)
    assert switched == {"ok": True, "branch": "feature/sidebar"}
    assert panel.git_list_branches(root=repo)["current"] == "feature/sidebar"
    assert panel.git_status(root=repo)["branch"] == "feature/sidebar"
    assert panel.git_switch_branch("feature/sidebar", root=repo)["ok"] is True

    for bad in ("", "missing", "--detach", "../main"):
        with pytest.raises(ValueError):
            panel.git_switch_branch(bad, root=repo)
    non_repo = tmp_path_factory.mktemp("non-repo")
    with pytest.raises(RuntimeError):
        panel.git_list_branches(root=non_repo)


def test_api_lists_and_switches_branches(api) -> None:
    http, repo = api
    initial = http.get("/api/workspace/git/branches")
    assert initial.status_code == 200
    current = initial.get_json()["current"]
    assert current
    assert current in {item["name"] for item in initial.get_json()["branches"]}

    git(repo, "branch", "feature/api")
    listed = http.get("/api/workspace/git/branches").get_json()
    assert "feature/api" in {item["name"] for item in listed["branches"]}

    switched = http.post("/api/workspace/git/checkout", json={"branch": "feature/api"})
    assert switched.status_code == 200
    assert switched.get_json() == {"ok": True, "branch": "feature/api"}
    assert http.get("/api/workspace/git/status").get_json()["branch"] == ("feature/api")
    assert "feature/api" in {
        item["name"]
        for item in http.get("/api/workspace/git/branches").get_json()["branches"]
    }

    required = status_message("en", "workspace_git_branch_required")
    for payload in ({}, {"branch": ""}, {"branch": "   "}, {"branch": 42}):
        response = http.post("/api/workspace/git/checkout", json=payload)
        assert response.status_code == 400
        assert response.get_json()["error"] == required

    invalid = status_message("en", "workspace_git_branch_invalid")
    for branch in ("missing", "--detach"):
        response = http.post("/api/workspace/git/checkout", json={"branch": branch})
        assert response.status_code == 400
        assert response.get_json()["error"] == invalid


def test_api_rejects_unsafe_git_paths(api) -> None:
    http, repo = api
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    invalid = status_message("en", "workspace_path_invalid")

    for path in ("../outside.txt", "/etc/passwd", ".env"):
        diff = http.get(f"/api/workspace/git/diff?path={path}")
        assert diff.status_code == 400, path
        assert diff.get_json()["error"] == invalid

        stage = http.post("/api/workspace/git/stage", json={"path": path})
        assert stage.status_code == 400, path
        assert stage.get_json()["error"] == invalid

        unstage = http.post("/api/workspace/git/unstage", json={"path": path})
        assert unstage.status_code == 400, path
        assert unstage.get_json()["error"] == invalid


def test_read_file_returns_text_and_handles_binary_and_size_limit(
    tmp_path: Path,
) -> None:
    (tmp_path / "note.txt").write_text("hello\nworld\n", encoding="utf-8")
    (tmp_path / "image.bin").write_bytes(b"\x89PNG\x00\x01\x02")
    (tmp_path / "big.txt").write_text(
        "a" * (panel.MAX_FILE_BYTES + 10), encoding="utf-8"
    )
    (tmp_path / "folder").mkdir()
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")

    result = panel.read_workspace_file("note.txt", root=tmp_path)
    assert result["path"] == "note.txt"
    assert result["content"] == "hello\nworld\n"
    assert result["binary"] is False
    assert result["truncated"] is False

    binary = panel.read_workspace_file("image.bin", root=tmp_path)
    assert binary["binary"] is True
    assert binary["content"] == ""

    truncated = panel.read_workspace_file("big.txt", root=tmp_path)
    assert truncated["truncated"] is True
    assert len(truncated["content"]) == panel.MAX_FILE_BYTES

    with pytest.raises(IsADirectoryError):
        panel.read_workspace_file("folder", root=tmp_path)
    with pytest.raises(FileNotFoundError):
        panel.read_workspace_file("missing.txt", root=tmp_path)
    for bad in ("", ".", "../outside.txt", "/etc/passwd", ".env"):
        with pytest.raises(ValueError):
            panel.read_workspace_file(bad, root=tmp_path)


def test_search_matches_names_and_hides_secrets_and_runtime_state(
    tmp_path: Path,
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "WorkspaceFilter.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "src" / "notes.txt").write_text("notes\n", encoding="utf-8")
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "ci.yml").write_text("on: push\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("*.log\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (tmp_path / ".app-auth.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "workspace.log").write_text("log\n", encoding="utf-8")
    (tmp_path / "certs").mkdir()
    (tmp_path / "certs" / "workspace.pem").write_text("secret\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "workspace-config").write_text("git\n", encoding="utf-8")
    (tmp_path / "src" / "workspace-link.txt").symlink_to(tmp_path / "src" / "notes.txt")

    result = panel.search_workspace_files("WORKSPACE", root=tmp_path)
    paths = [entry["path"] for entry in result["entries"]]
    assert paths == ["src/WorkspaceFilter.py"]
    assert result["truncated"] is False

    hidden = panel.search_workspace_files("ci", root=tmp_path)
    assert [entry["path"] for entry in hidden["entries"]] == [".github/ci.yml"]
    assert (
        panel.search_workspace_files(".gitignore", root=tmp_path)["entries"][0]["path"]
        == ".gitignore"
    )
    assert panel.search_workspace_files(".env", root=tmp_path)["entries"] == []
    assert panel.search_workspace_files("", root=tmp_path)["entries"] == []

    limited = panel.search_workspace_files("work", root=tmp_path, limit=1)
    assert len(limited["entries"]) == 1
    assert limited["truncated"] is True
    with pytest.raises(ValueError):
        panel.search_workspace_files("x" * 201, root=tmp_path)


def test_search_stops_when_visit_budget_is_reached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for index in range(10):
        folder = tmp_path / f"match-dir-{index}"
        folder.mkdir()
        (folder / f"match-file-{index}.txt").write_text("x\n", encoding="utf-8")

    monkeypatch.setattr(panel, "MAX_SEARCH_VISITS", 4)
    result = panel.search_workspace_files("match", root=tmp_path)

    assert result["truncated"] is True
    assert result["entries"]
    assert len(result["entries"]) < 10
    assert any(entry["path"].startswith("match-") for entry in result["entries"])


def test_api_searches_files_and_hides_blocked_paths(api) -> None:
    http, repo = api
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
    (repo / "src" / "workspace_search.py").write_text("x = 1\n", encoding="utf-8")

    response = http.get("/api/workspace/search?q=note")
    assert response.status_code == 200
    body = response.get_json()
    assert body["query"] == "note"
    assert [entry["path"] for entry in body["entries"]] == ["workspace/note.txt"]

    hidden = http.get("/api/workspace/search?q=gitignore")
    assert hidden.status_code == 200
    assert [entry["path"] for entry in hidden.get_json()["entries"]] == [".gitignore"]
    assert http.get("/api/workspace/search?q=env").get_json()["entries"] == []
    assert http.get("/api/workspace/search").get_json()["entries"] == []

    too_long = http.get(f"/api/workspace/search?q={'x' * 201}")
    assert too_long.status_code == 400
    assert too_long.get_json()["error"] == status_message(
        "en", "workspace_search_invalid"
    )


def test_api_reads_file_content_and_rejects_bad_paths(api) -> None:
    http, repo = api
    (repo / "image.bin").write_bytes(b"\x00\x01")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")

    response = http.get("/api/workspace/file?path=workspace/note.txt")
    assert response.status_code == 200
    body = response.get_json()
    assert body["path"] == "workspace/note.txt"
    assert body["content"] == "note\n"
    assert body["binary"] is False
    assert body["truncated"] is False

    binary = http.get("/api/workspace/file?path=image.bin")
    assert binary.status_code == 200
    assert binary.get_json()["binary"] is True

    missing = http.get("/api/workspace/file?path=missing.txt")
    assert missing.status_code == 404
    assert missing.get_json()["error"] == status_message(
        "en", "workspace_path_not_found"
    )

    invalid = status_message("en", "workspace_path_invalid")
    for path in ("", ".", "../outside.txt", "/etc/passwd", ".env", "src"):
        response = http.get(f"/api/workspace/file?path={path}")
        assert response.status_code == 400, path
        assert response.get_json()["error"] == invalid


def test_workspace_routes_are_registered_on_full_app(monkeypatch) -> None:
    monkeypatch.setenv("AI_WEB_ENABLE_SCHEDULER", "0")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    import app as app_module

    rules = {rule.rule for rule in app_module.app.url_map.iter_rules()}
    assert {
        "/api/workspace/files",
        "/api/workspace/search",
        "/api/workspace/file",
        "/api/workspace/git/repos",
        "/api/workspace/git/status",
        "/api/workspace/git/branches",
        "/api/workspace/git/checkout",
        "/api/workspace/git/diff",
        "/api/workspace/git/stage",
        "/api/workspace/git/unstage",
        "/api/workspace/git/commit",
    } <= rules
