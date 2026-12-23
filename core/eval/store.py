"""Local, file-backed eval result store with retention and atomic writes."""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from core.config import PROJECT_ROOT
from core.eval.runner import compare_runs
from core.filelock import file_lock


INDEX_FILE_NAME = "index.json"
RETENTION_LIMIT = 50
RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
_STORE_LOCK = threading.RLock()


@contextmanager
def _store_lock(directory: Path) -> Iterator[None]:
    """Serialize index/retention updates across threads and processes."""
    with _STORE_LOCK:
        directory.mkdir(parents=True, exist_ok=True)
        with file_lock(directory / f".{INDEX_FILE_NAME}.lock"):
            yield


def _dir(value: str | Path) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


RESULTS_DIR = _dir(os.getenv("AI_WEB_EVAL_RESULTS_DIR", "logs/evals"))


def _resolve(results_dir: str | Path | None) -> Path:
    return Path(results_dir if results_dir is not None else RESULTS_DIR).resolve()


def validate_run_id(run_id: Any) -> str:
    if not isinstance(run_id, str) or not RUN_ID_PATTERN.match(run_id):
        raise ValueError("Invalid evaluation run id")
    return run_id


def run_path(run_id: str, results_dir: str | Path | None = None) -> Path:
    directory = _resolve(results_dir)
    safe_id = validate_run_id(run_id)
    path = (directory / f"{safe_id}.json").resolve()
    if path.parent != directory:
        raise ValueError("Invalid evaluation run path")
    return path


def _atomic_write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        descriptor = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)


def _summary(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": result.get("run_id"),
        "suite_id": result.get("suite_id"),
        "suite_name": result.get("suite_name"),
        "created_at": result.get("created_at"),
        "status": result.get("status"),
        "provider": result.get("provider"),
        "model": result.get("model"),
        "passed": result.get("passed", 0),
        "failed": result.get("failed", 0),
        "errored": result.get("errored", 0),
        "cases_run": result.get("cases_run", 0),
    }


def _read_index(directory: Path) -> list[dict[str, Any]]:
    path = directory / INDEX_FILE_NAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return _rebuild_index(directory)
    if not isinstance(raw, list):
        return _rebuild_index(directory)
    rows = [
        dict(item)
        for item in raw
        if isinstance(item, dict)
        and isinstance(item.get("run_id"), str)
        and RUN_ID_PATTERN.match(item["run_id"])
    ]
    return rows


def _rebuild_index(directory: Path) -> list[dict[str, Any]]:
    if not directory.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for path in directory.glob("*.json"):
        if path.name == INDEX_FILE_NAME or not RUN_ID_PATTERN.match(path.stem):
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(raw, dict) and raw.get("run_id") == path.stem:
            rows.append(_summary(raw))
    rows.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
    return rows


def list_runs(results_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Return run summaries newest first."""
    directory = _resolve(results_dir)
    return _read_index(directory)


def load_run(run_id: str, results_dir: str | Path | None = None) -> dict[str, Any]:
    """Load one stored run by id."""
    safe_id = validate_run_id(run_id)
    path = run_path(safe_id, results_dir)
    if not path.is_file():
        raise FileNotFoundError(f"Evaluation run not found: {safe_id}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read the evaluation run: {exc}") from None
    if not isinstance(raw, dict) or raw.get("run_id") != safe_id:
        raise ValueError("The evaluation run file is not valid")
    return raw


def latest_run(
    suite_id: str, results_dir: str | Path | None = None
) -> dict[str, Any] | None:
    """Return the newest stored run for one suite, or None."""
    for row in list_runs(results_dir):
        if row.get("suite_id") != suite_id:
            continue
        try:
            return load_run(str(row["run_id"]), results_dir)
        except (OSError, ValueError):
            continue
    return None


def save_run(
    result: dict[str, Any],
    results_dir: str | Path | None = None,
    retention: int = RETENTION_LIMIT,
) -> dict[str, Any]:
    """Attach a comparison to the last run, save it, and enforce retention."""
    directory = _resolve(results_dir)
    safe_id = validate_run_id(result.get("run_id"))
    if not isinstance(retention, int) or isinstance(retention, bool) or retention < 1:
        raise ValueError("retention must be at least 1")
    with _store_lock(directory):
        previous = latest_run(str(result.get("suite_id") or ""), directory)
        if previous and previous.get("run_id") != safe_id:
            result["comparison"] = compare_runs(result, previous)
        elif result.get("comparison") is None:
            result["comparison"] = compare_runs(result, None)
        _atomic_write(run_path(safe_id, directory), result)
        rows = [row for row in _read_index(directory) if row.get("run_id") != safe_id]
        rows.insert(0, _summary(result))
        rows.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
        kept = rows[:retention]
        removed = rows[retention:]
        for row in removed:
            old_id = row.get("run_id")
            if isinstance(old_id, str) and RUN_ID_PATTERN.match(old_id):
                old_path = directory / f"{old_id}.json"
                try:
                    if old_path.resolve().parent == directory:
                        old_path.unlink(missing_ok=True)
                except OSError:
                    pass
        _atomic_write(directory / INDEX_FILE_NAME, kept)
    return result
