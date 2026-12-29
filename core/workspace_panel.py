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
# Names are stored in casefold form so matching ignores letter case on every
# filesystem. The template .env.example holds no secrets and stays readable.
ENV_EXAMPLE_NAME = ".env.example"
BLOCKED_NAMES = {
    ".coverage",
    ".deps-pending",
    ".git-credentials",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "agents.md",
}
# ".env" itself is blocked by the ".env" suffix below; ".env." catches files
# such as .env.local while the .env.example template stays allowed.
BLOCKED_PREFIXES = (
    ".app-",
    ".env.",
    "scheduled-jobs.json",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
)
BLOCKED_SUFFIXES = (
    ".pem",
    ".key",
    ".log",
    ".p12",
    ".pfx",
    ".crt",
    ".cer",
    ".env",
)
MAX_DIFF_CHARS = 120_000
MAX_FILE_BYTES = 200_000
MAX_SEARCH_RESULTS = 100
MAX_SEARCH_VISITS = 50_000
MAX_REPO_SCAN_VISITS = 5_000
MAX_REPO_SCAN_DEPTH = 6
MAX_GIT_REPOS = 50
MAX_GIT_FOLDERS = 200
GIT_TIMEOUT_SECONDS = 15


class GitUnavailableError(RuntimeError):
    """Raised when the git command is missing or cannot be started."""


class InvalidGitFolderError(ValueError):
    """Raised when the chosen git folder is outside the project or blocked."""


def _project_root(root: Path | None) -> Path:
    return Path(PROJECT_ROOT if root is None else root).resolve()


def _blocked_name(name: str) -> bool:
    folded = name.casefold()
    if folded == ENV_EXAMPLE_NAME:
        return False
    return (
        folded in BLOCKED_NAMES
        or folded.endswith(BLOCKED_SUFFIXES)
        or folded.startswith(BLOCKED_PREFIXES)
    )


def _blocked_part(part: str) -> bool:
    return part.casefold() in BLOCKED_PARTS or _blocked_name(part)


def _blocked_relative_path(path: str) -> bool:
    """Report whether any part of a repository-relative path is hidden."""
    parts = [
        part for part in path.replace("\\", "/").split("/") if part not in {"", "."}
    ]
    return any(_blocked_part(part) for part in parts)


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
    if any(_blocked_part(part) for part in parts):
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
            if _blocked_part(name):
                continue
            if entry.is_symlink():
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
            if _blocked_part(name) or candidate.is_symlink():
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
            if _blocked_part(name) or candidate.is_symlink():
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


def _repo_root_inside(target: Path, project_root: Path) -> Path | None:
    """Return the repository top level that holds target, or None when target
    is not in a work tree or that repository is outside the project folder."""
    result = _run_git(["rev-parse", "--show-toplevel"], target)
    if result.returncode != 0:
        return None
    raw = result.stdout.strip()
    if not raw:
        return None
    repo_text = os.path.normpath(os.path.realpath(raw))
    project_text = os.path.normpath(os.path.realpath(str(project_root)))
    if repo_text != project_text and not repo_text.startswith(project_text + os.sep):
        return None
    return Path(repo_text)


def _git_folder(folder: Any, project_root: Path) -> tuple[str, Path]:
    """Resolve the chosen project-relative git folder."""
    try:
        relative, absolute = _resolve_relative(folder, project_root)
    except ValueError as exc:
        raise InvalidGitFolderError(str(exc)) from exc
    if not absolute.exists():
        raise FileNotFoundError(relative or ".")
    if not absolute.is_dir():
        raise NotADirectoryError(relative)
    return relative, absolute


def _require_git_repo(project_root: Path, folder: Any = None) -> tuple[Path, str]:
    """Return the repository top level and chosen folder for git actions."""
    relative, absolute = _git_folder(folder, project_root)
    repo_root = _repo_root_inside(absolute, project_root)
    if repo_root is None:
        raise RuntimeError("The project folder is not a Git repository")
    return repo_root, relative


def _safe_status_path(path: str) -> bool:
    if not path or path.startswith(("/", "~")) or "\x00" in path:
        return False
    parts = [
        part for part in path.replace("\\", "/").split("/") if part not in {"", "."}
    ]
    if not parts or any(part == ".." for part in parts):
        return False
    return not _blocked_relative_path(path)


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


def list_git_repos(root: Path | None = None) -> dict[str, Any]:
    """List the project folders and the ones that are Git repositories."""
    project_root = _project_root(root)
    repos: list[dict[str, str]] = []
    folders: list[dict[str, str]] = []
    truncated = False
    if not project_root.is_dir():
        return {"repos": repos, "folders": folders, "truncated": truncated}
    if _repo_root_inside(project_root, project_root) is not None:
        repos.append({"path": ""})
    folders.append({"path": ""})
    visited = 0
    for current, dirnames, _filenames in os.walk(
        project_root, topdown=True, followlinks=False
    ):
        current_path = Path(current)
        depth = len(current_path.relative_to(project_root).parts)
        kept_dirs: list[str] = []
        for name in dirnames:
            visited += 1
            if visited > MAX_REPO_SCAN_VISITS or len(repos) >= MAX_GIT_REPOS:
                truncated = True
                break
            candidate = current_path / name
            if _blocked_part(name) or candidate.is_symlink():
                continue
            if not candidate.is_dir():
                continue
            relative = candidate.relative_to(project_root).as_posix()
            if len(folders) < MAX_GIT_FOLDERS:
                folders.append({"path": relative})
            if os.path.lexists(candidate / ".git"):
                if _repo_root_inside(candidate, project_root) is not None:
                    repos.append({"path": relative})
                    continue
            if depth + 1 < MAX_REPO_SCAN_DEPTH:
                kept_dirs.append(name)
        dirnames[:] = kept_dirs
        if truncated:
            break
    repos[1:] = sorted(repos[1:], key=lambda item: item["path"].lower())
    folders[1:] = sorted(folders[1:], key=lambda item: item["path"].lower())
    return {"repos": repos, "folders": folders, "truncated": truncated}


def git_status(root: Path | None = None, folder: Any = None) -> dict[str, Any]:
    """Return the branch and changed files from git status."""
    project_root = _project_root(root)
    relative, absolute = _git_folder(folder, project_root)
    repo_root = _repo_root_inside(absolute, project_root)
    if repo_root is None:
        return {
            "is_repo": False,
            "branch": "",
            "detached": False,
            "files": [],
            "folder": relative,
        }
    result = _run_git(
        ["status", "--porcelain=v1", "-z", "--branch", "--untracked-files=all"],
        repo_root,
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
        "folder": relative,
    }


def git_list_branches(root: Path | None = None, folder: Any = None) -> dict[str, Any]:
    """Return local branches and the current branch."""
    project_root = _project_root(root)
    repo_root, _relative = _require_git_repo(project_root, folder)
    result = _run_git(
        ["for-each-ref", "--format=%(refname:short)", "refs/heads"],
        repo_root,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git branches failed")
    names = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    current_result = _run_git(["symbolic-ref", "--short", "-q", "HEAD"], repo_root)
    current = current_result.stdout.strip() if current_result.returncode == 0 else ""
    if current and current not in names:
        names.append(current)
    branches = [
        {"name": name, "current": name == current}
        for name in sorted(names, key=str.lower)
    ]
    return {"current": current, "detached": not current, "branches": branches}


def git_switch_branch(
    branch: Any, root: Path | None = None, folder: Any = None
) -> dict[str, Any]:
    """Switch to an existing local branch."""
    project_root = _project_root(root)
    repo_root, relative = _require_git_repo(project_root, folder)
    text = "" if branch is None else str(branch).strip()
    if not text or len(text) > 200 or "\x00" in text or text.startswith("-"):
        raise ValueError("A valid branch name is required")
    listing = git_list_branches(root=project_root, folder=relative)
    if text not in {item["name"] for item in listing["branches"]}:
        raise ValueError("The branch does not exist")
    if listing["current"] == text:
        return {"ok": True, "branch": text}
    result = _run_git(["switch", text], repo_root)
    if (
        result.returncode != 0
        and "is not a git command" in (result.stderr or "").lower()
    ):
        result = _run_git(["checkout", text], repo_root)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(detail or "git switch failed")
    return {"ok": True, "branch": text}


def _is_untracked(relative: str, root: Path) -> bool:
    result = _run_git(["ls-files", "--error-unmatch", "--", relative], root)
    return result.returncode != 0


def git_file_diff(
    relative_path: str,
    staged: bool = False,
    root: Path | None = None,
    folder: Any = None,
) -> dict[str, Any]:
    """Return the unified diff for one changed project file."""
    project_root = _project_root(root)
    repo_root, _folder = _require_git_repo(project_root, folder)
    relative, absolute = _resolve_relative(relative_path, repo_root)
    if not relative:
        raise ValueError("A file path is required")
    if not absolute.exists() and not staged:
        # A deleted file still has a diff against HEAD.
        pass
    diff_text = ""
    if staged:
        result = _run_git(["diff", "--cached", "--no-color", "--", relative], repo_root)
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "git diff failed")
        diff_text = result.stdout
    elif _is_untracked(relative, repo_root):
        result = _run_git(
            ["diff", "--no-index", "--no-color", "--", os.devnull, relative],
            repo_root,
        )
        if result.returncode not in {0, 1}:
            raise RuntimeError(result.stderr.strip() or "git diff failed")
        diff_text = result.stdout
    else:
        result = _run_git(["diff", "--no-color", "--", relative], repo_root)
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


def _unstage_paths(repo_root: Path, target: str) -> None:
    """Unstage one path or the whole index, also before the first commit."""
    result = _run_git(["restore", "--staged", "--", target], repo_root)
    if result.returncode != 0:
        result = _run_git(["reset", "-q", "--", target], repo_root)
    if result.returncode != 0:
        # A repository without an initial commit has no HEAD to reset from.
        result = _run_git(["rm", "--cached", "-r", "-q", "--", target], repo_root)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git unstage failed")


def _unstage_blocked_entries(repo_root: Path) -> None:
    """Take hidden files back out of the index so bulk actions skip them."""
    result = _run_git(
        ["diff", "--cached", "--name-only", "-z", "--no-renames"], repo_root
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git diff failed")
    for path in result.stdout.split("\0"):
        if path and _blocked_relative_path(path):
            _unstage_paths(repo_root, path)


def git_stage(
    relative_path: Any = None, root: Path | None = None, folder: Any = None
) -> dict[str, Any]:
    """Stage one file or every visible change in the repository."""
    project_root = _project_root(root)
    repo_root, _folder = _require_git_repo(project_root, folder)
    relative = _path_argument(relative_path, repo_root)
    args = ["add", "-A"] if relative is None else ["add", "-A", "--", relative]
    result = _run_git(args, repo_root)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git add failed")
    if relative is None:
        # Stage all follows the same secret filter as the file list.
        _unstage_blocked_entries(repo_root)
    return {"ok": True, "path": relative or ""}


def git_unstage(
    relative_path: Any = None, root: Path | None = None, folder: Any = None
) -> dict[str, Any]:
    """Unstage one file or every staged change."""
    project_root = _project_root(root)
    repo_root, _folder = _require_git_repo(project_root, folder)
    relative = _path_argument(relative_path, repo_root)
    target = relative if relative is not None else "."
    _unstage_paths(repo_root, target)
    return {"ok": True, "path": relative or ""}


def git_commit(
    message: Any, root: Path | None = None, folder: Any = None
) -> dict[str, Any]:
    """Create a commit with the given message in the project repository."""
    project_root = _project_root(root)
    repo_root, _folder = _require_git_repo(project_root, folder)
    text = "" if message is None else str(message).strip()
    if not text:
        raise ValueError("A commit message is required")
    if "\x00" in text or len(text) > 2000:
        raise ValueError("The commit message is invalid or too long")
    # A hidden file staged outside the sidebar must not ride along in a commit.
    _unstage_blocked_entries(repo_root)
    result = _run_git(["commit", "-m", text], repo_root)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        if (
            "Please tell me who you are" in detail
            or "unable to auto-detect email" in detail
        ):
            raise RuntimeError("Git user name and email are not configured")
        raise RuntimeError(detail or "git commit failed")
    rev = _run_git(["rev-parse", "--short", "HEAD"], repo_root)
    commit = rev.stdout.strip() if rev.returncode == 0 else ""
    return {"ok": True, "commit": commit, "message": text}
