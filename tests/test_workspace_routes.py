"""Workspace sidebar routes: success shapes and error mapping."""

import pytest
from flask import Flask

from core.messages import status_message
from core.workspace_panel import (
    GitUnavailableError,
    InvalidGitFolderError,
)
from routes import workspace as workspace_routes


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import core.log

    monkeypatch.setattr(core.log, "LOG_FILE", tmp_path / "app.log")
    app = Flask(__name__)
    app.register_blueprint(workspace_routes.workspace_bp)
    return app.test_client()


def patch_route(monkeypatch, name, outcome):
    calls = []

    def fake(*args, **kwargs):
        calls.append((args, kwargs))
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(workspace_routes, name, fake)
    return calls


def assert_error(response, status, key):
    assert response.status_code == status
    assert response.get_json() == {"error": status_message("en", key)}


@pytest.mark.parametrize(
    ("exc", "status", "key"),
    [
        (ValueError("bad"), 400, "workspace_path_invalid"),
        (FileNotFoundError("gone"), 404, "workspace_path_not_found"),
        (NotADirectoryError("file"), 400, "workspace_path_invalid"),
        (OSError("disk"), 500, "workspace_read_failed"),
    ],
)
def test_workspace_files_error_mapping(client, monkeypatch, exc, status, key):
    patch_route(monkeypatch, "list_workspace_files", exc)
    assert_error(
        client.get("/api/workspace/files", query_string={"path": "src"}), status, key
    )


def test_workspace_files_success(client, monkeypatch):
    calls = patch_route(
        monkeypatch, "list_workspace_files", {"items": [], "path": "src"}
    )
    response = client.get("/api/workspace/files", query_string={"path": "src"})
    assert response.status_code == 200
    assert response.get_json() == {"items": [], "path": "src"}
    assert calls[0][0] == ("src",)


@pytest.mark.parametrize(
    ("exc", "status", "key"),
    [
        (ValueError("bad"), 400, "workspace_search_invalid"),
        (FileNotFoundError("gone"), 404, "workspace_path_not_found"),
        (OSError("disk"), 500, "workspace_read_failed"),
    ],
)
def test_workspace_search_error_mapping(client, monkeypatch, exc, status, key):
    patch_route(monkeypatch, "search_workspace_files", exc)
    assert_error(
        client.get("/api/workspace/search", query_string={"q": "app"}), status, key
    )


def test_workspace_search_success(client, monkeypatch):
    calls = patch_route(monkeypatch, "search_workspace_files", {"items": ["app.py"]})
    response = client.get("/api/workspace/search", query_string={"q": "app"})
    assert response.status_code == 200
    assert response.get_json() == {"items": ["app.py"]}
    assert calls[0][0] == ("app",)


@pytest.mark.parametrize(
    ("exc", "status", "key"),
    [
        (ValueError("bad"), 400, "workspace_path_invalid"),
        (IsADirectoryError("dir"), 400, "workspace_path_invalid"),
        (FileNotFoundError("gone"), 404, "workspace_path_not_found"),
        (OSError("disk"), 500, "workspace_file_read_failed"),
    ],
)
def test_workspace_file_error_mapping(client, monkeypatch, exc, status, key):
    patch_route(monkeypatch, "read_workspace_file", exc)
    assert_error(
        client.get("/api/workspace/file", query_string={"path": "app.py"}), status, key
    )


def test_workspace_file_success(client, monkeypatch):
    patch_route(monkeypatch, "read_workspace_file", {"content": "print('hi')"})
    response = client.get("/api/workspace/file", query_string={"path": "app.py"})
    assert response.status_code == 200
    assert response.get_json() == {"content": "print('hi')"}


@pytest.mark.parametrize(
    ("exc", "status", "key"),
    [
        (GitUnavailableError("no git"), 503, "workspace_git_unavailable"),
        (RuntimeError("failed"), 500, "workspace_git_failed"),
    ],
)
def test_workspace_git_repos_error_mapping(client, monkeypatch, exc, status, key):
    patch_route(monkeypatch, "list_git_repos", exc)
    assert_error(client.get("/api/workspace/git/repos"), status, key)


def test_workspace_git_repos_success(client, monkeypatch):
    patch_route(monkeypatch, "list_git_repos", {"repos": ["/project"]})
    response = client.get("/api/workspace/git/repos")
    assert response.status_code == 200
    assert response.get_json() == {"repos": ["/project"]}


GIT_README_ERRORS = [
    (InvalidGitFolderError("bad"), 400, "workspace_path_invalid"),
    (NotADirectoryError("not dir"), 400, "workspace_path_invalid"),
    (FileNotFoundError("gone"), 404, "workspace_path_not_found"),
    (GitUnavailableError("no git"), 503, "workspace_git_unavailable"),
    (RuntimeError("failed"), 500, "workspace_git_failed"),
]


@pytest.mark.parametrize(("exc", "status", "key"), GIT_README_ERRORS)
def test_workspace_git_status_error_mapping(client, monkeypatch, exc, status, key):
    patch_route(monkeypatch, "git_status", exc)
    assert_error(
        client.get("/api/workspace/git/status", query_string={"folder": "sub"}),
        status,
        key,
    )


def test_workspace_git_status_success(client, monkeypatch):
    calls = patch_route(monkeypatch, "git_status", {"branch": "main", "files": []})
    response = client.get("/api/workspace/git/status", query_string={"folder": "sub"})
    assert response.status_code == 200
    assert response.get_json() == {"branch": "main", "files": []}
    assert calls[0][1] == {"folder": "sub"}


@pytest.mark.parametrize(("exc", "status", "key"), GIT_README_ERRORS)
def test_workspace_git_branches_error_mapping(client, monkeypatch, exc, status, key):
    patch_route(monkeypatch, "git_list_branches", exc)
    assert_error(
        client.get("/api/workspace/git/branches", query_string={"folder": "sub"}),
        status,
        key,
    )


def test_workspace_git_branches_success(client, monkeypatch):
    patch_route(
        monkeypatch,
        "git_list_branches",
        {"branches": ["main"], "current": "main"},
    )
    response = client.get("/api/workspace/git/branches", query_string={"folder": "sub"})
    assert response.status_code == 200
    assert response.get_json() == {"branches": ["main"], "current": "main"}


@pytest.mark.parametrize("payload", [{}, {"branch": ""}, {"branch": 5}])
def test_workspace_git_checkout_requires_a_branch(client, payload):
    response = client.post("/api/workspace/git/checkout", json=payload)
    assert_error(response, 400, "workspace_git_branch_required")


@pytest.mark.parametrize(
    ("exc", "status", "key"),
    [
        (InvalidGitFolderError("bad"), 400, "workspace_path_invalid"),
        (NotADirectoryError("not dir"), 400, "workspace_path_invalid"),
        (FileNotFoundError("gone"), 404, "workspace_path_not_found"),
        (ValueError("unknown branch"), 400, "workspace_git_branch_invalid"),
        (GitUnavailableError("no git"), 503, "workspace_git_unavailable"),
        (RuntimeError("dirty tree"), 400, "workspace_git_checkout_failed"),
    ],
)
def test_workspace_git_checkout_error_mapping(client, monkeypatch, exc, status, key):
    patch_route(monkeypatch, "git_switch_branch", exc)
    response = client.post(
        "/api/workspace/git/checkout", json={"branch": "feature", "folder": "sub"}
    )
    assert_error(response, status, key)


def test_workspace_git_checkout_success(client, monkeypatch):
    from core.log import APP_LOGS

    calls = patch_route(monkeypatch, "git_switch_branch", {"branch": "feature"})
    response = client.post(
        "/api/workspace/git/checkout", json={"branch": "feature", "folder": "sub"}
    )
    assert response.status_code == 200
    assert response.get_json() == {"branch": "feature"}
    assert calls[0] == (("feature",), {"folder": "sub"})
    assert any(entry.get("message") == "Switched branch" for entry in APP_LOGS)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", True),
        ("true", True),
        ("YES", True),
        ("on", True),
        ("0", False),
        ("", False),
    ],
)
def test_git_diff_parses_boolean_staged_flag(client, monkeypatch, raw, expected):
    calls = patch_route(monkeypatch, "git_file_diff", {"diff": ""})
    response = client.get(
        "/api/workspace/git/diff",
        query_string={"path": "app.py", "staged": raw, "folder": "sub"},
    )
    assert response.status_code == 200
    assert calls[0] == (("app.py",), {"staged": expected, "folder": "sub"})


@pytest.mark.parametrize(
    ("exc", "status", "key"),
    [
        (InvalidGitFolderError("bad"), 400, "workspace_path_invalid"),
        (NotADirectoryError("not dir"), 400, "workspace_path_invalid"),
        (FileNotFoundError("gone"), 404, "workspace_path_not_found"),
        (ValueError("bad path"), 400, "workspace_path_invalid"),
        (GitUnavailableError("no git"), 503, "workspace_git_unavailable"),
        (RuntimeError("failed"), 500, "workspace_git_failed"),
    ],
)
def test_workspace_git_diff_error_mapping(client, monkeypatch, exc, status, key):
    patch_route(monkeypatch, "git_file_diff", exc)
    assert_error(
        client.get("/api/workspace/git/diff", query_string={"path": "app.py"}),
        status,
        key,
    )


@pytest.mark.parametrize(
    "route,function_name", [("stage", "git_stage"), ("unstage", "git_unstage")]
)
@pytest.mark.parametrize(
    ("exc", "status", "key"),
    [
        (InvalidGitFolderError("bad"), 400, "workspace_path_invalid"),
        (NotADirectoryError("not dir"), 400, "workspace_path_invalid"),
        (FileNotFoundError("gone"), 404, "workspace_path_not_found"),
        (ValueError("bad path"), 400, "workspace_path_invalid"),
        (GitUnavailableError("no git"), 503, "workspace_git_unavailable"),
        (RuntimeError("failed"), 500, "workspace_git_failed"),
    ],
)
def test_workspace_git_stage_routes_error_mapping(
    client, monkeypatch, route, function_name, exc, status, key
):
    patch_route(monkeypatch, function_name, exc)
    response = client.post(f"/api/workspace/git/{route}", json={"path": "app.py"})
    assert_error(response, status, key)


@pytest.mark.parametrize(
    "route,function_name", [("stage", "git_stage"), ("unstage", "git_unstage")]
)
def test_workspace_git_stage_routes_success(client, monkeypatch, route, function_name):
    from core.log import APP_LOGS

    calls = patch_route(monkeypatch, function_name, {"path": "app.py"})
    response = client.post(
        f"/api/workspace/git/{route}", json={"path": "app.py", "folder": "sub"}
    )
    assert response.status_code == 200
    assert response.get_json() == {"path": "app.py"}
    assert calls[0] == (("app.py",), {"folder": "sub"})
    assert any(entry.get("details", {}).get("path") == "app.py" for entry in APP_LOGS)

    calls = patch_route(monkeypatch, function_name, {})
    response = client.post(f"/api/workspace/git/{route}", json={})
    assert response.status_code == 200
    assert calls[0] == ((None,), {"folder": None})
    assert any(entry.get("details", {}).get("path") == "*" for entry in APP_LOGS)


@pytest.mark.parametrize(
    "payload", [{}, {"message": ""}, {"message": "   "}, {"message": 5}]
)
def test_workspace_git_commit_requires_a_message(client, payload):
    response = client.post("/api/workspace/git/commit", json=payload)
    assert_error(response, 400, "workspace_git_message_required")


@pytest.mark.parametrize(
    ("exc", "status", "key"),
    [
        (InvalidGitFolderError("bad"), 400, "workspace_path_invalid"),
        (NotADirectoryError("not dir"), 400, "workspace_path_invalid"),
        (FileNotFoundError("gone"), 404, "workspace_path_not_found"),
        (ValueError("empty message"), 400, "workspace_git_message_required"),
        (GitUnavailableError("no git"), 503, "workspace_git_unavailable"),
        (
            RuntimeError("Please tell me who you are. user name and email"),
            400,
            "workspace_git_identity",
        ),
        (RuntimeError("nothing to commit"), 400, "workspace_git_failed"),
    ],
)
def test_workspace_git_commit_error_mapping(client, monkeypatch, exc, status, key):
    patch_route(monkeypatch, "git_commit", exc)
    response = client.post(
        "/api/workspace/git/commit", json={"message": "fix: bug", "folder": "sub"}
    )
    assert_error(response, status, key)


def test_workspace_git_commit_success(client, monkeypatch):
    from core.log import APP_LOGS

    calls = patch_route(monkeypatch, "git_commit", {"commit": "abc123"})
    response = client.post(
        "/api/workspace/git/commit", json={"message": "fix: bug", "folder": "sub"}
    )
    assert response.status_code == 200
    assert response.get_json() == {"commit": "abc123"}
    assert calls[0] == (("fix: bug",), {"folder": "sub"})
    assert any(entry.get("details", {}).get("commit") == "abc123" for entry in APP_LOGS)
