"""Routes for the right sidebar: project file listing and git actions."""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.log import log_event
from core.messages import request_language, status_message
from core.workspace_panel import (
    GitUnavailableError,
    git_commit,
    git_file_diff,
    git_stage,
    git_status,
    git_unstage,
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


@workspace_bp.get("/api/workspace/git/status")
def workspace_git_status():
    """Return git branch and changed files."""
    try:
        return jsonify(git_status())
    except GitUnavailableError:
        return _error("workspace_git_unavailable", 503)
    except RuntimeError:
        return _error("workspace_git_failed", 500)


@workspace_bp.get("/api/workspace/git/diff")
def workspace_git_diff():
    """Return the diff for one changed file."""
    path = request.args.get("path", "")
    staged = _parse_bool(request.args.get("staged"))
    try:
        return jsonify(git_file_diff(path, staged=staged))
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
        result = git_stage(body.get("path"))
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
        result = git_unstage(body.get("path"))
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
        result = git_commit(message)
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
