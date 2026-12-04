"""The release tags and branches the update panel can install.

The names come from GitHub, so the page lists real releases and branches; it
also accepts a tag or branch typed by hand, which covers a draft, a fork or a
machine without network access. A short cache keeps the page from spending the
anonymous GitHub rate limit.
"""

import os
import re
import threading
import time
from typing import Any

import requests

from core.log import log_event
from core.update_job import UPDATE_DEFAULT_TARGET, UPDATE_REPO


UPDATE_LIST_TTL_SECONDS = 10 * 60
UPDATE_LIST_TIMEOUT_SECONDS = 15
UPDATE_LIST_MAX_RELEASES = 40
UPDATE_LIST_MAX_BRANCHES = 100
UPDATE_REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")

_SOURCES_LOCK = threading.Lock()
_SOURCES_CACHE: dict[str, Any] = {}
_SOURCES_FETCHED_AT = 0.0


def _github_get(path: str) -> Any:
    """GET one path of the update repository from GitHub's API."""
    if not UPDATE_REPO_PATTERN.fullmatch(UPDATE_REPO):
        raise ValueError("AI_WEB_UPDATE_REPO must look like owner/repo")
    headers = {"Accept": "application/vnd.github+json"}
    # The token update.sh uses is only sent to api.github.com, so it never
    # reaches the archive host or a redirect target.
    token = (
        os.getenv("AI_WEB_UPDATE_TOKEN", "").strip()
        or os.getenv("GITHUB_TOKEN", "").strip()
    )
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


def _names(items: Any, field: str) -> list[str]:
    """Read the unique, non-empty names out of one GitHub list answer."""
    values = [
        str(item[field]).strip()
        for item in (items if isinstance(items, list) else [])
        if isinstance(item, dict) and isinstance(item.get(field), str)
    ]
    return [value for value in dict.fromkeys(values) if value]


def _fetch_update_sources() -> dict[str, Any]:
    """Read the release tags and the branch names from GitHub."""
    releases = _names(
        _github_get(f"/releases?per_page={UPDATE_LIST_MAX_RELEASES}"), "tag_name"
    )
    branches = _names(
        _github_get(f"/branches?per_page={UPDATE_LIST_MAX_BRANCHES}"), "name"
    )
    # The page defaults to this branch, so it comes first in the list. A
    # repository with more branches than one page can leave it out, so ask
    # for that branch alone rather than hide the default from the picker.
    default = UPDATE_DEFAULT_TARGET["value"]
    if default not in branches:
        try:
            _github_get(f"/branches/{default}")
        except (requests.RequestException, RuntimeError, ValueError):
            pass  # the repository has no branch with that name
        else:
            branches.append(default)
    branches.sort(key=lambda name: (name != default, name))
    return {"ok": True, "releases": releases, "branches": branches}


def update_sources(refresh: bool = False) -> dict[str, Any]:
    """List the release tags and branches an update can install, briefly cached.

    ``refresh`` skips the cache, which the page does when the user asks for the
    list again. A failed lookup keeps the last list and reports ``ok`` false.
    """
    global _SOURCES_FETCHED_AT
    with _SOURCES_LOCK:
        cached = dict(_SOURCES_CACHE)
        fresh = bool(cached) and time.time() - _SOURCES_FETCHED_AT < (
            UPDATE_LIST_TTL_SECONDS
        )
    if fresh and not refresh:
        return cached
    try:
        data = _fetch_update_sources()
    except Exception as exc:  # noqa: BLE001 - a lookup failure must not break the page
        log_event(
            "system.update_sources_failed",
            "Could not list the update releases and branches",
            error=str(exc),
        )
        return {
            "ok": False,
            "releases": cached.get("releases", []),
            "branches": cached.get("branches", []),
        }
    with _SOURCES_LOCK:
        _SOURCES_CACHE.clear()
        _SOURCES_CACHE.update(data)
        _SOURCES_FETCHED_AT = time.time()
    return data
