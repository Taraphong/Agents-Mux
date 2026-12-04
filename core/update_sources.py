"""The releases and branches the update panel can install.

The names come from GitHub, so the page lists real releases and branches; it
also accepts a tag or branch typed by hand, which covers a draft, a fork or a
machine without network access. A short cache keeps a page refresh from
spending the anonymous GitHub rate limit.
"""

import os
import re
import threading
import time
from typing import Any

import requests

from core.log import log_event
from core.update_job import UPDATE_REPO


UPDATE_LIST_TTL_SECONDS = 10 * 60
UPDATE_LIST_TIMEOUT_SECONDS = 15
UPDATE_LIST_MAX_RELEASES = 40
UPDATE_LIST_MAX_BRANCHES = 100
UPDATE_DEFAULT_BRANCH = "main"
UPDATE_REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")

_SOURCES_LOCK = threading.Lock()
_SOURCES_CACHE: dict[str, Any] = {}
_SOURCES_FETCHED_AT = 0.0


def update_source_token() -> str:
    """Return the GitHub token update.sh may use, or an empty string.

    Only api.github.com is requested below, so the token never reaches the
    archive host or a redirect target.
    """
    return (
        os.getenv("AI_WEB_UPDATE_TOKEN", "").strip()
        or os.getenv("GITHUB_TOKEN", "").strip()
    )


def _github_get(path: str) -> Any:
    """GET one path of the update repository from GitHub's API."""
    if not UPDATE_REPO_PATTERN.fullmatch(UPDATE_REPO):
        raise ValueError("AI_WEB_UPDATE_REPO must look like owner/repo")
    headers = {"Accept": "application/vnd.github+json"}
    token = update_source_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = requests.get(
        f"https://api.github.com/repos/{UPDATE_REPO}{path}",
        headers=headers,
        timeout=UPDATE_LIST_TIMEOUT_SECONDS,
        allow_redirects=False,
    )
    # A 3xx answer would hand the request (and the token) to another response.
    if 300 <= response.status_code < 400:
        raise RuntimeError(f"GitHub answered HTTP {response.status_code} (redirect)")
    response.raise_for_status()
    return response.json()


def _fetch_update_sources() -> dict[str, Any]:
    """Read the default branch, the releases and the branches from GitHub."""
    errors = 0
    default_branch = UPDATE_DEFAULT_BRANCH
    try:
        info = _github_get("")
        name = info.get("default_branch") if isinstance(info, dict) else None
        if isinstance(name, str) and name.strip():
            default_branch = name.strip()
    except (requests.RequestException, RuntimeError, ValueError, TypeError):
        errors += 1
    releases: list[dict[str, Any]] = []
    try:
        items = _github_get(f"/releases?per_page={UPDATE_LIST_MAX_RELEASES}")
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            tag = item.get("tag_name")
            if not isinstance(tag, str) or not tag:
                continue
            releases.append(
                {
                    "tag": tag,
                    "name": item.get("name") or tag,
                    "published_at": item.get("published_at") or "",
                    "prerelease": bool(item.get("prerelease")),
                }
            )
    except (requests.RequestException, RuntimeError, ValueError, TypeError):
        errors += 1
    branches: list[str] = []
    try:
        items = _github_get(f"/branches?per_page={UPDATE_LIST_MAX_BRANCHES}")
        names = {
            str(item["name"]).strip()
            for item in (items if isinstance(items, list) else [])
            if isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and str(item["name"]).strip()
        }
        # The page defaults to this branch, so it comes first in the list.
        branches = sorted(names, key=lambda name: (name != default_branch, name))
    except (requests.RequestException, RuntimeError, ValueError, TypeError):
        errors += 1
    return {
        # One failed call still lets the page offer the list that answered.
        "ok": errors < 3,
        "repo": UPDATE_REPO,
        "default_branch": default_branch,
        "releases": releases,
        "branches": branches,
    }


def update_sources(refresh: bool = False) -> dict[str, Any]:
    """List the releases and branches an update can install, with a short cache.

    ``refresh`` skips the cache, which the page does when the user asks for the
    list again. A failed lookup keeps the last list and reports ``ok`` false.
    """
    global _SOURCES_FETCHED_AT
    with _SOURCES_LOCK:
        cached = dict(_SOURCES_CACHE)
        fresh = bool(cached) and time.time() - _SOURCES_FETCHED_AT < (
            UPDATE_LIST_TTL_SECONDS
        )
    if cached and fresh and not refresh:
        return cached
    try:
        data = _fetch_update_sources()
    except Exception as exc:  # noqa: BLE001 - a lookup failure must not break the page
        log_event(
            "system.update_sources_failed",
            "Could not list the update releases and branches",
            error=str(exc),
        )
        fallback = dict(cached)
        fallback["ok"] = False
        return fallback
    with _SOURCES_LOCK:
        _SOURCES_CACHE.clear()
        _SOURCES_CACHE.update(data)
        _SOURCES_FETCHED_AT = time.time()
    return data
