"""Routes for the right sidebar: project file listing and git actions."""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.log import log_event
from core.messages import request_language, status_message
from core.workspace_panel import (
    GitUnavailableError,
    InvalidGitFolderError,
    git_commit,
    git_file_diff,
    git_list_branches,
    git_stage,
    git_status,
    git_switch_branch,
    git_unstage,
    list_git_repos,
    list_workspace_files,
    read_workspace_file,
    search_workspace_files,
)

workspace_bp = Blueprint("workspace", __name__)


def _error(key: str, status: int) -> tuple[object, int]:
    return jsonify({"error": status_message(request_language(), key)}), status


def _parse_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


@workspace_bp.get("/api/workspace/files")
def workspace_files():
    """List files and folders in one project path."""
    try:
        listing = list_workspace_files(request.args.get("path", ""))
    except ValueError:
        return _error("workspace_path_invalid", 400)
    except FileNotFoundError:
        return _error("workspace_path_not_found", 404)
    except NotADirectoryError:
        return _error("workspace_path_invalid", 400)
    except OSError:
        return _error("workspace_read_failed", 500)
    return jsonify(listing)


@workspace_bp.get("/api/workspace/search")
def workspace_search():
    """Search project file names while keeping secrets hidden."""
    try:
        return jsonify(search_workspace_files(request.args.get("q", "")))
    except ValueError:
        return _error("workspace_search_invalid", 400)
    except FileNotFoundError:
        return _error("workspace_path_not_found", 404)
    except OSError:
        return _error("workspace_read_failed", 500)


@workspace_bp.get("/api/workspace/file")
def workspace_file():
    """Return the contents of one project text file."""
    try:
        return jsonify(read_workspace_file(request.args.get("path", "")))
    except (ValueError, IsADirectoryError):
        return _error("workspace_path_invalid", 400)
    except FileNotFoundError:
        return _error("workspace_path_not_found", 404)
    except OSError:
        return _error("workspace_file_read_failed", 500)


@workspace_bp.get("/api/workspace/git/repos")
def workspace_git_repos():
    """List project folders and the ones that are Git repositories."""
    try:
        return jsonify(list_git_repos())
    except GitUnavailableError:
        return _error("workspace_git_unavailable", 503)
    except RuntimeError:
        return _error("workspace_git_failed", 500)


@workspace_bp.get("/api/workspace/git/status")
def workspace_git_status():
    """Return git branch and changed files for the chosen folder."""
    try:
        return jsonify(git_status(folder=request.args.get("folder", "")))
    except (InvalidGitFolderError, NotADirectoryError):
        return _error("workspace_path_invalid", 400)
    except FileNotFoundError:
        return _error("workspace_path_not_found", 404)
    except GitUnavailableError:
        return _error("workspace_git_unavailable", 503)
    except RuntimeError:
        return _error("workspace_git_failed", 500)


@workspace_bp.get("/api/workspace/git/branches")
def workspace_git_branches():
    """Return local branches and the current branch for the chosen folder."""
    try:
        return jsonify(git_list_branches(folder=request.args.get("folder", "")))
    except (InvalidGitFolderError, NotADirectoryError):
        return _error("workspace_path_invalid", 400)
    except FileNotFoundError:
        return _error("workspace_path_not_found", 404)
    except GitUnavailableError:
        return _error("workspace_git_unavailable", 503)
    except RuntimeError:
        return _error("workspace_git_failed", 500)


@workspace_bp.post("/api/workspace/git/checkout")
def workspace_git_checkout():
    """Switch the project repository to an existing local branch."""
    body = request.get_json(silent=True) or {}
    branch = body.get("branch")
    if not isinstance(branch, str) or not branch.strip():
        return _error("workspace_git_branch_required", 400)
    try:
        result = git_switch_branch(branch, folder=body.get("folder"))
    except (InvalidGitFolderError, NotADirectoryError):
        return _error("workspace_path_invalid", 400)
    except FileNotFoundError:
        return _error("workspace_path_not_found", 404)
    except ValueError:
        return _error("workspace_git_branch_invalid", 400)
    except GitUnavailableError:
        return _error("workspace_git_unavailable", 503)
    except RuntimeError as exc:
        log_event("workspace.git", "Branch switch failed", error=str(exc)[:300])
        return _error("workspace_git_checkout_failed", 400)
    log_event("workspace.git", "Switched branch", branch=result.get("branch"))
    return jsonify(result)


@workspace_bp.get("/api/workspace/git/diff")
def workspace_git_diff():
    """Return the diff for one changed file."""
    path = request.args.get("path", "")
    staged = _parse_bool(request.args.get("staged"))
    folder = request.args.get("folder", "")
    try:
        return jsonify(git_file_diff(path, staged=staged, folder=folder))
    except (InvalidGitFolderError, NotADirectoryError):
        return _error("workspace_path_invalid", 400)
    except FileNotFoundError:
        return _error("workspace_path_not_found", 404)
    except ValueError:
        return _error("workspace_path_invalid", 400)
    except GitUnavailableError:
        return _error("workspace_git_unavailable", 503)
    except RuntimeError:
        return _error("workspace_git_failed", 500)


@workspace_bp.post("/api/workspace/git/stage")
def workspace_git_stage():
    """Stage one file, or every change when no path is sent."""
    body = request.get_json(silent=True) or {}
    try:
        result = git_stage(body.get("path"), folder=body.get("folder"))
    except (InvalidGitFolderError, NotADirectoryError):
        return _error("workspace_path_invalid", 400)
    except FileNotFoundError:
        return _error("workspace_path_not_found", 404)
    except ValueError:
        return _error("workspace_path_invalid", 400)
    except GitUnavailableError:
        return _error("workspace_git_unavailable", 503)
    except RuntimeError:
        return _error("workspace_git_failed", 500)
    log_event("workspace.git", "Staged changes", path=result.get("path") or "*")
    return jsonify(result)


@workspace_bp.post("/api/workspace/git/unstage")
def workspace_git_unstage():
    """Unstage one file, or every staged change when no path is sent."""
    body = request.get_json(silent=True) or {}
    try:
        result = git_unstage(body.get("path"), folder=body.get("folder"))
    except (InvalidGitFolderError, NotADirectoryError):
        return _error("workspace_path_invalid", 400)
    except FileNotFoundError:
        return _error("workspace_path_not_found", 404)
    except ValueError:
        return _error("workspace_path_invalid", 400)
    except GitUnavailableError:
        return _error("workspace_git_unavailable", 503)
    except RuntimeError:
        return _error("workspace_git_failed", 500)
    log_event("workspace.git", "Unstaged changes", path=result.get("path") or "*")
    return jsonify(result)


@workspace_bp.post("/api/workspace/git/commit")
def workspace_git_commit_route():
    """Commit staged changes with the supplied message."""
    body = request.get_json(silent=True) or {}
    message = body.get("message")
    if not isinstance(message, str) or not message.strip():
        return _error("workspace_git_message_required", 400)
    try:
        result = git_commit(message, folder=body.get("folder"))
    except (InvalidGitFolderError, NotADirectoryError):
        return _error("workspace_path_invalid", 400)
    except FileNotFoundError:
        return _error("workspace_path_not_found", 404)
    except ValueError:
        return _error("workspace_git_message_required", 400)
    except GitUnavailableError:
        return _error("workspace_git_unavailable", 503)
    except RuntimeError as exc:
        if "user name and email" in str(exc):
            return _error("workspace_git_identity", 400)
        log_event("workspace.git", "Commit failed", error=str(exc)[:300])
        return _error("workspace_git_failed", 400)
    log_event("workspace.git", "Committed staged changes", commit=result.get("commit"))
    return jsonify(result)
