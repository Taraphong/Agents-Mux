"""The local SQLite index: schema, connections, metadata and capabilities.

The index holds scores, vectors and the keyword index for the Markdown vault;
there is no database server. Connections are opened and closed per use because
``with sqlite3.connect(...)`` only commits - it never closes - and a phone that
runs for weeks ends in ``too many open files``.
"""

from __future__ import annotations

import os
import sqlite3
import struct
import threading
from contextlib import contextmanager
from typing import Any, Iterable, Iterator

from .config import DATABASE_FILE, EMBED_DIM, MEMORY_DIR, VEC_EXTENSION_FILE
from .runtime import log
from .text import _redact

_VEC_LOCK = threading.Lock()
_VEC_STATE: dict[str, Any] = {"checked": False, "ready": False, "error": ""}
VECTOR_LOAD_ERROR = "sqlite-vec could not be loaded"


def _vec_error_detail(exc: Exception) -> str:
    """Return a redacted load error that names the file the engine tried.

    Windows reports "The specified module could not be found" without the
    path, so the diagnostic log would not say which extension failed.
    """
    detail = _redact(str(exc)).strip()
    path = str(VEC_EXTENSION_FILE)
    if path and path not in detail:
        detail = f"{detail} ({path})" if detail else path
    return detail[:300]


def _connect() -> sqlite3.Connection:
    """Open the index database with the pragmas a small device needs."""
    DATABASE_FILE.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(DATABASE_FILE), timeout=20)
    connection.row_factory = sqlite3.Row
    # Asking for WAL on an already-WAL file still needs a moment with the
    # write lock, so a status poll during a run stalled here; only switch when
    # the database is not in WAL yet.
    mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower()
    if mode != "wal":
        connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA busy_timeout=10000")
    try:
        os.chmod(DATABASE_FILE, 0o600)
    except OSError:
        pass
    return connection


@contextmanager
def _session() -> Iterator[sqlite3.Connection]:
    """Open a connection that commits and closes itself."""
    connection = _connect()
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def _vec_state(connection: sqlite3.Connection) -> dict[str, Any]:
    """Return whether sqlite-vec can be used on this connection.

    The capability probe is cached, but an extension is registered per
    connection: a second connection that saw only the cached flag would fail on
    ``message_vec``, so every caller loads vec0 on its own connection first.
    """
    with _VEC_LOCK:
        if not _VEC_STATE["checked"]:
            state = {"checked": True, "ready": False, "error": ""}
            if VEC_EXTENSION_FILE.exists():
                try:
                    connection.enable_load_extension(True)
                    connection.load_extension(str(VEC_EXTENSION_FILE))
                    state["ready"] = True
                except Exception as exc:  # noqa: BLE001 - capability probe
                    log(
                        "memory.vector",
                        "Could not load the sqlite-vec extension",
                        error=_vec_error_detail(exc),
                    )
                    state["error"] = VECTOR_LOAD_ERROR
                finally:
                    try:
                        connection.enable_load_extension(False)
                    except Exception:
                        pass
            else:
                state["error"] = "vec0.so not installed"
            _VEC_STATE.update(state)
        if not _VEC_STATE["ready"]:
            return dict(_VEC_STATE)
    try:
        connection.enable_load_extension(True)
        connection.load_extension(str(VEC_EXTENSION_FILE))
        return {"checked": True, "ready": True, "error": ""}
    except Exception as exc:  # noqa: BLE001 - a failed load disables vectors
        log(
            "memory.vector",
            "Could not load the sqlite-vec extension",
            error=_vec_error_detail(exc),
        )
        return {"checked": True, "ready": False, "error": VECTOR_LOAD_ERROR}
    finally:
        try:
            connection.enable_load_extension(False)
        except Exception:
            pass


def ensure_storage() -> None:
    """Create the Markdown vault and the SQLite index if they do not exist.

    Re-asserting an existing schema costs a write lock, and a status poll that
    arrives while a run holds that lock used to fail with "database is locked".
    The probe below makes the call read-only once the schema is already there.
    """
    created = not MEMORY_DIR.exists()
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    if created:
        # Only tighten a folder this engine just created: changing the mode of
        # an existing vault is a change a preview must not make.
        try:
            os.chmod(MEMORY_DIR, 0o700)
        except OSError:
            pass
    if DATABASE_FILE.exists():
        try:
            with _session() as connection:
                if _get_meta(connection, "fts5_ready", "") != "":
                    return
        except sqlite3.DatabaseError:
            pass
    with _session() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS source (
                conversation_id TEXT PRIMARY KEY,
                title TEXT,
                path TEXT,
                updated_at TEXT,
                message_count INTEGER DEFAULT 0,
                ingested_at TEXT
            );
            CREATE TABLE IF NOT EXISTS message (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                idx INTEGER NOT NULL,
                role TEXT NOT NULL,
                text TEXT NOT NULL,
                norm_hash TEXT NOT NULL,
                ts TEXT,
                embedding BLOB,
                UNIQUE(conversation_id, idx, norm_hash)
            );
            CREATE TABLE IF NOT EXISTS candidate (
                id TEXT PRIMARY KEY,
                conversation_id TEXT,
                message_idx INTEGER,
                text TEXT NOT NULL,
                context TEXT,
                norm_hash TEXT NOT NULL UNIQUE,
                cluster_id TEXT,
                occurrences INTEGER DEFAULT 1,
                first_seen TEXT,
                last_seen TEXT,
                state TEXT DEFAULT 'staged',
                score REAL,
                breakdown TEXT,
                memory_id TEXT,
                embedding BLOB
            );
            CREATE TABLE IF NOT EXISTS cluster (
                id TEXT PRIMARY KEY,
                label TEXT,
                theme TEXT,
                keywords TEXT,
                size INTEGER,
                window_start TEXT,
                window_end TEXT,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS forgotten (
                text_hash TEXT PRIMARY KEY,
                forgotten_at TEXT,
                text TEXT
            );
            CREATE TABLE IF NOT EXISTS run (
                id TEXT PRIMARY KEY,
                started_at TEXT,
                finished_at TEXT,
                trigger TEXT,
                status TEXT,
                stats TEXT,
                error TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_message_conv ON message(conversation_id);
            CREATE INDEX IF NOT EXISTS idx_candidate_state ON candidate(state, last_seen);
            CREATE INDEX IF NOT EXISTS idx_candidate_cluster ON candidate(cluster_id);
            """
        )
        fts_ready = False
        try:
            connection.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS message_fts USING fts5(text)"
            )
            fts_ready = True
        except sqlite3.DatabaseError:
            fts_ready = False
        fts_value = "1" if fts_ready else "0"
        if _get_meta(connection, "fts5_ready", "") != fts_value:
            _set_meta(connection, "fts5_ready", fts_value)
        if _vec_state(connection)["ready"]:
            try:
                connection.execute(
                    f"CREATE VIRTUAL TABLE IF NOT EXISTS message_vec USING vec0(embedding float[{EMBED_DIM}])"
                )
            except sqlite3.DatabaseError as exc:
                _VEC_STATE["ready"] = False
                # This reason is reported by /api/memory/status and the run
                # result, so the sqlite message goes to the log only.
                log(
                    "memory.vector",
                    "Could not create the sqlite-vec table",
                    error=_redact(str(exc))[:200],
                )
                _VEC_STATE["error"] = VECTOR_LOAD_ERROR


def _get_meta(connection: sqlite3.Connection, key: str, default: str = "") -> str:
    """Read one metadata value."""
    row = connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def _set_meta(connection: sqlite3.Connection, key: str, value: str) -> None:
    """Persist one metadata value."""
    connection.execute(
        "INSERT INTO meta(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def capabilities() -> dict[str, Any]:
    """Report what this machine can actually do, so the UI never guesses."""
    ensure_storage()
    with _session() as connection:
        version = sqlite3.sqlite_version
        fts5 = _get_meta(connection, "fts5_ready", "0") == "1"
        vec = _vec_state(connection)
    return {
        "sqlite_version": version,
        "fts5": fts5,
        "vector": "sqlite-vec" if vec["ready"] else "python-blob",
        "vector_error": "" if vec["ready"] else vec["error"],
        "embedding": "local-hashing-256",
    }


def safe_capabilities() -> dict[str, Any]:
    """Capabilities for a response: never let a probe fail a finished run."""
    try:
        return capabilities()
    except Exception:  # noqa: BLE001 - a report must not mask a success
        return {
            "sqlite_version": sqlite3.sqlite_version,
            "fts5": False,
            "vector": "unknown",
            "vector_error": "capability probe failed",
            "embedding": "local-hashing-256",
        }


def _pack(vector: Iterable[float]) -> bytes:
    """Pack a float vector for storage in a BLOB column."""
    values = list(vector)
    return struct.pack(f"<{len(values)}f", *values)


def _unpack(blob: Any) -> list[float]:
    """Read a packed vector back, tolerating NULL and short values."""
    if not isinstance(blob, (bytes, bytearray)) or not blob:
        return []
    size = len(blob) // 4
    return list(struct.unpack(f"<{size}f", blob[: size * 4]))
