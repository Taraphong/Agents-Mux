"""Safe project file listing and small git helpers for the right sidebar.

Only paths inside the project folder are listed, and machine-local secrets and
runtime state are always hidden. Git commands run without a shell and only
operate on validated project-relative paths.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from core.config import PROJECT_ROOT

# Folders that hold runtime state, secrets, caches or dependencies.
BLOCKED_PARTS = {
    ".git",
    ".venv",
    "venv",
    ".virtualenv",
    "env",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "certs",
    "history",
    "logs",
    "memory",
    ".cloud-attachments",
    ".kilo",
    ".freebuff",
}
BLOCKED_NAMES = {
    ".env",
    ".coverage",
    "AGENTS.md",
}
BLOCKED_PREFIXES = (".app-", ".env.", "scheduled-jobs.json")
MAX_DIFF_CHARS = 120_000
MAX_FILE_BYTES = 200_000
MAX_SEARCH_RESULTS = 100
MAX_SEARCH_VISITS = 50_000
GIT_TIMEOUT_SECONDS = 15


class GitUnavailableError(RuntimeError):
    """Raised when the git command is missing or cannot be started."""


def _project_root(root: Path | None) -> Path:
    return Path(PROJECT_ROOT if root is None else root).resolve()


def _blocked_name(name: str) -> bool:
    return (
        name in BLOCKED_NAMES
        or name.endswith((".pem", ".key", ".log"))
        or name.startswith(BLOCKED_PREFIXES)
    )


def _resolve_relative(raw: Any, root: Path) -> tuple[str, Path]:
    """Validate a project-relative path and return (posix path, absolute path)."""
    text = "" if raw is None else str(raw).strip()
    if text in {"", "."}:
        return "", root
    if "\x00" in text:
        raise ValueError("Invalid path")
    text = text.replace("\\", "/")
    if text.startswith(("/", "~")):
        raise ValueError("Only paths inside the project folder are allowed")
    parts = [part for part in text.split("/") if part not in {"", "."}]
    if not parts:
        return "", root
    if any(part == ".." for part in parts):
        raise ValueError("Only paths inside the project folder are allowed")
    if any(part in BLOCKED_PARTS or _blocked_name(part) for part in parts):
        raise ValueError("Access to files or folders holding secrets is not allowed")
    root_text = os.path.normpath(os.path.realpath(str(root)))
    candidate_text = os.path.normpath(os.path.realpath(os.path.join(root_text, *parts)))
    if candidate_text != root_text and not candidate_text.startswith(
        root_text + os.sep
    ):
        raise ValueError("Only paths inside the project folder are allowed")
    return "/".join(parts), Path(candidate_text)


def list_workspace_files(
    relative_path: str = "", root: Path | None = None
) -> dict[str, Any]:
    """List one project folder, showing hidden entries but hiding secrets,
    runtime state and symlinks."""
    project_root = _project_root(root)
    relative, directory = _resolve_relative(relative_path, project_root)
    if not directory.exists():
        raise FileNotFoundError(relative or ".")
    if not directory.is_dir():
        raise NotADirectoryError(relative)
    entries: list[dict[str, Any]] = []
    with os.scandir(directory) as scanner:
        for entry in scanner:
            name = entry.name
            if _blocked_name(name):
                continue
            if name in BLOCKED_PARTS or entry.is_symlink():
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                size = None if is_dir else entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
            entries.append(
                {
                    "name": name,
                    "path": f"{relative}/{name}" if relative else name,
                    "kind": "directory" if is_dir else "file",
                    "size": size,
                }
            )
    entries.sort(key=lambda item: (item["kind"] != "directory", item["name"].lower()))
    parent = ""
    if relative:
        parent = relative.rsplit("/", 1)[0] if "/" in relative else ""
    return {
        "path": relative,
        "parent": parent,
        "entries": entries,
    }


def search_workspace_files(
    query: str, root: Path | None = None, limit: int | None = None
) -> dict[str, Any]:
    """Find files and folders by name, skipping secrets and runtime state."""
    text = "" if query is None else str(query).strip()
    if not text:
        return {"query": "", "entries": [], "truncated": False}
    if "\x00" in text or len(text) > 200:
        raise ValueError("The search query is invalid or too long")
    project_root = _project_root(root)
    if not project_root.is_dir():
        raise FileNotFoundError(".")
    max_results = MAX_SEARCH_RESULTS if limit is None else max(1, int(limit))
    needle = text.casefold()
    entries: list[dict[str, Any]] = []
    truncated = False
    visited = 0
    for current, dirnames, filenames in os.walk(
        project_root, topdown=True, followlinks=False
    ):
        visited += 1
        if visited > MAX_SEARCH_VISITS:
            truncated = True
            break
        current_path = Path(current)
        kept_dirs: list[str] = []
        for name in dirnames:
            visited += 1
            if visited > MAX_SEARCH_VISITS:
                truncated = True
                break
            candidate = current_path / name
            if name in BLOCKED_PARTS or _blocked_name(name) or candidate.is_symlink():
                continue
            kept_dirs.append(name)
            if needle in name.casefold():
                entries.append(
                    {
                        "name": name,
                        "path": candidate.relative_to(project_root).as_posix(),
                        "kind": "directory",
                        "size": None,
                    }
                )
                if len(entries) >= max_results:
                    truncated = True
                    break
        dirnames[:] = kept_dirs
        if truncated:
            break
        for name in filenames:
            visited += 1
            if visited > MAX_SEARCH_VISITS:
                truncated = True
                break
            candidate = current_path / name
            if name in BLOCKED_PARTS or _blocked_name(name) or candidate.is_symlink():
                continue
            if needle not in name.casefold():
                continue
            try:
                size = candidate.stat(follow_symlinks=False).st_size
            except OSError:
                continue
            entries.append(
                {
                    "name": name,
                    "path": candidate.relative_to(project_root).as_posix(),
                    "kind": "file",
                    "size": size,
                }
            )
            if len(entries) >= max_results:
                truncated = True
                break
        if truncated:
            break
    entries.sort(
        key=lambda item: (
            item["kind"] != "directory",
            item["name"].lower(),
            item["path"].lower(),
        )
    )
    return {"query": text, "entries": entries, "truncated": truncated}


def read_workspace_file(relative_path: str, root: Path | None = None) -> dict[str, Any]:
    """Read one project text file, hiding binary contents and capping size."""
    project_root = _project_root(root)
    relative, absolute = _resolve_relative(relative_path, project_root)
    if not relative:
        raise ValueError("A file path is required")
    if not absolute.exists():
        raise FileNotFoundError(relative)
    if absolute.is_dir():
        raise IsADirectoryError(relative)
    if not absolute.is_file():
        raise ValueError("Only regular files can be read")
    with absolute.open("rb") as handle:
        raw = handle.read(MAX_FILE_BYTES + 1)
    size = absolute.stat().st_size
    truncated = len(raw) > MAX_FILE_BYTES
    if truncated:
        raw = raw[:MAX_FILE_BYTES]
    binary = b"\x00" in raw[:8192]
    content = "" if binary else raw.decode("utf-8", errors="replace")
    return {
        "path": relative,
        "content": content,
        "size": size,
        "binary": binary,
        "truncated": truncated,
    }


def _run_git(
    args: list[str], root: Path, *, timeout: int = GIT_TIMEOUT_SECONDS
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitUnavailableError("git is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Git command timed out") from exc


def _require_repo(root: Path) -> None:
    result = _run_git(["rev-parse", "--is-inside-work-tree"], root)
    if result.returncode != 0 or result.stdout.strip() != "true":
        raise RuntimeError("The project folder is not a Git repository")


def _is_repo(root: Path) -> bool:
    result = _run_git(["rev-parse", "--is-inside-work-tree"], root)
    return result.returncode == 0 and result.stdout.strip() == "true"


def _safe_status_path(path: str) -> bool:
    if not path or path.startswith(("/", "~")) or "\x00" in path:
        return False
    parts = [
        part for part in path.replace("\\", "/").split("/") if part not in {"", "."}
    ]
    if not parts or any(part == ".." for part in parts):
        return False
    return not any(part in BLOCKED_PARTS or _blocked_name(part) for part in parts)


def _parse_branch(line: str) -> tuple[str, bool]:
    text = line[3:].strip()
    if text.startswith("No commits yet on "):
        return text.removeprefix("No commits yet on "), False
    if text.startswith("Initial commit on "):
        return text.removeprefix("Initial commit on "), False
    if text.startswith("HEAD (no branch)"):
        return "HEAD", True
    match = text.split("...", 1)[0].strip()
    return match or "HEAD", False


def git_status(root: Path | None = None) -> dict[str, Any]:
    """Return the branch and changed files from git status."""
    project_root = _project_root(root)
    if not _is_repo(project_root):
        return {"is_repo": False, "branch": "", "detached": False, "files": []}
    result = _run_git(
        ["status", "--porcelain=v1", "-z", "--branch", "--untracked-files=all"],
        project_root,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git status failed")
    branch = ""
    detached = False
    files: list[dict[str, Any]] = []
    records = result.stdout.split("\0")
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if not record:
            continue
        if record.startswith("## "):
            branch, detached = _parse_branch(record)
            continue
        if len(record) < 4:
            continue
        index_status = record[0]
        worktree_status = record[1]
        path = record[3:]
        old_path = None
        if index_status in "RC" or worktree_status in "RC":
            if index < len(records):
                old_path = records[index]
                index += 1
        if not _safe_status_path(path):
            continue
        if old_path and not _safe_status_path(old_path):
            old_path = None
        untracked = index_status == "?" and worktree_status == "?"
        staged = not untracked and index_status not in {" ", "?"}
        unstaged = untracked or worktree_status not in {" ", "?"}
        files.append(
            {
                "path": path,
                "old_path": old_path,
                "index": index_status,
                "worktree": worktree_status,
                "code": "??" if untracked else (index_status + worktree_status).strip(),
                "staged": staged,
                "unstaged": unstaged,
                "untracked": untracked,
            }
        )
    return {
        "is_repo": True,
        "branch": branch,
        "detached": detached,
        "files": files,
    }


def git_list_branches(root: Path | None = None) -> dict[str, Any]:
    """Return local branches and the current branch."""
    project_root = _project_root(root)
    _require_repo(project_root)
    result = _run_git(
        ["for-each-ref", "--format=%(refname:short)", "refs/heads"],
        project_root,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git branches failed")
    names = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    current_result = _run_git(["symbolic-ref", "--short", "-q", "HEAD"], project_root)
    current = current_result.stdout.strip() if current_result.returncode == 0 else ""
    if current and current not in names:
        names.append(current)
    branches = [
        {"name": name, "current": name == current}
        for name in sorted(names, key=str.lower)
    ]
    return {"current": current, "detached": not current, "branches": branches}


def git_switch_branch(branch: Any, root: Path | None = None) -> dict[str, Any]:
    """Switch to an existing local branch."""
    project_root = _project_root(root)
    _require_repo(project_root)
    text = "" if branch is None else str(branch).strip()
    if not text or len(text) > 200 or "\x00" in text or text.startswith("-"):
        raise ValueError("A valid branch name is required")
    listing = git_list_branches(root=project_root)
    if text not in {item["name"] for item in listing["branches"]}:
        raise ValueError("The branch does not exist")
    if listing["current"] == text:
        return {"ok": True, "branch": text}
    result = _run_git(["switch", text], project_root)
    if (
        result.returncode != 0
        and "is not a git command" in (result.stderr or "").lower()
    ):
        result = _run_git(["checkout", text], project_root)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(detail or "git switch failed")
    return {"ok": True, "branch": text}


def _is_untracked(relative: str, root: Path) -> bool:
    result = _run_git(["ls-files", "--error-unmatch", "--", relative], root)
    return result.returncode != 0


def git_file_diff(
    relative_path: str, staged: bool = False, root: Path | None = None
) -> dict[str, Any]:
    """Return the unified diff for one changed project file."""
    project_root = _project_root(root)
    _require_repo(project_root)
    relative, absolute = _resolve_relative(relative_path, project_root)
    if not relative:
        raise ValueError("A file path is required")
    if not absolute.exists() and not staged:
        # A deleted file still has a diff against HEAD.
        pass
    diff_text = ""
    if staged:
        result = _run_git(
            ["diff", "--cached", "--no-color", "--", relative], project_root
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "git diff failed")
        diff_text = result.stdout
    elif _is_untracked(relative, project_root):
        result = _run_git(
            ["diff", "--no-index", "--no-color", "--", os.devnull, relative],
            project_root,
        )
        if result.returncode not in {0, 1}:
            raise RuntimeError(result.stderr.strip() or "git diff failed")
        diff_text = result.stdout
    else:
        result = _run_git(["diff", "--no-color", "--", relative], project_root)
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "git diff failed")
        diff_text = result.stdout
    truncated = len(diff_text) > MAX_DIFF_CHARS
    if truncated:
        diff_text = diff_text[:MAX_DIFF_CHARS]
    return {
        "path": relative,
        "staged": staged,
        "diff": diff_text,
        "truncated": truncated,
    }


def _path_argument(relative_path: Any, root: Path) -> str | None:
    if relative_path is None or str(relative_path).strip() in {"", "."}:
        return None
    relative, _absolute = _resolve_relative(relative_path, root)
    return relative or None


def git_stage(relative_path: Any = None, root: Path | None = None) -> dict[str, Any]:
    """Stage one file or every change in the repository."""
    project_root = _project_root(root)
    _require_repo(project_root)
    relative = _path_argument(relative_path, project_root)
    args = ["add", "-A"] if relative is None else ["add", "-A", "--", relative]
    result = _run_git(args, project_root)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git add failed")
    return {"ok": True, "path": relative or ""}


def git_unstage(relative_path: Any = None, root: Path | None = None) -> dict[str, Any]:
    """Unstage one file or every staged change."""
    project_root = _project_root(root)
    _require_repo(project_root)
    relative = _path_argument(relative_path, project_root)
    target = relative if relative is not None else "."
    result = _run_git(["restore", "--staged", "--", target], project_root)
    if result.returncode != 0:
        result = _run_git(["reset", "-q", "--", target], project_root)
    if result.returncode != 0:
        # A repository without an initial commit has no HEAD to reset from.
        result = _run_git(["rm", "--cached", "-r", "-q", "--", target], project_root)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git unstage failed")
    return {"ok": True, "path": relative or ""}


def git_commit(message: Any, root: Path | None = None) -> dict[str, Any]:
    """Create a commit with the given message in the project repository."""
    project_root = _project_root(root)
    _require_repo(project_root)
    text = "" if message is None else str(message).strip()
    if not text:
        raise ValueError("A commit message is required")
    if "\x00" in text or len(text) > 2000:
        raise ValueError("The commit message is invalid or too long")
    result = _run_git(["commit", "-m", text], project_root)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        if (
            "Please tell me who you are" in detail
            or "unable to auto-detect email" in detail
        ):
            raise RuntimeError("Git user name and email are not configured")
        raise RuntimeError(detail or "git commit failed")
    rev = _run_git(["rev-parse", "--short", "HEAD"], project_root)
    commit = rev.stdout.strip() if rev.returncode == 0 else ""
    return {"ok": True, "commit": commit, "message": text}
