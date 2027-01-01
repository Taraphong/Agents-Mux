"""Cross-platform file locking.

Provides a unified API for advisory file locks that works on both Unix (fcntl)
and Windows (msvcrt). The lock is associated with an open file handle and is
released when the handle is closed or explicitly unlocked.
"""

import os
import sys
from contextlib import contextmanager
from typing import IO, Iterator

if sys.platform == "win32":  # pragma: no cover - platform-specific branch
    import msvcrt

    def _lock(handle: IO[bytes], exclusive: bool = True, blocking: bool = True) -> None:
        """Lock the file handle on Windows."""
        # msvcrt.locking uses byte offset and length; lock the entire file
        # LK_NBLCK = non-blocking lock, LK_LOCK = blocking lock
        # LK_UNLCK = unlock
        if blocking:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            except OSError as exc:
                raise BlockingIOError("File is locked by another process") from exc
        else:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise BlockingIOError("File is locked by another process") from exc

    def _unlock(handle: IO[bytes]) -> None:
        """Unlock the file handle on Windows."""
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            # Ignore unlock errors - the handle may already be closed
            pass

else:
    import fcntl

    def _lock(handle: IO[bytes], exclusive: bool = True, blocking: bool = True) -> None:
        """Lock the file handle on Unix."""
        flags = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        if not blocking:
            flags |= fcntl.LOCK_NB
        fcntl.flock(handle.fileno(), flags)

    def _unlock(handle: IO[bytes]) -> None:
        """Unlock the file handle on Unix."""
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _binary_mode(mode: str) -> str:
    """Return the binary form of *mode* ("a+" -> "a+b", "r+b" stays "r+b")."""
    return mode if "b" in mode else mode + "b"


@contextmanager
def file_lock(
    path: str | os.PathLike,
    mode: str = "a+",
    encoding: str = "utf-8",
    exclusive: bool = True,
    blocking: bool = True,
) -> Iterator[IO[bytes]]:
    """Acquire a cross-process file lock.

    Args:
        path: Path to the lock file.
        mode: File open mode (default "a+" for append/read).
        encoding: Text encoding (used only for text mode, lock uses binary handle).
        exclusive: Whether to acquire an exclusive (write) lock.
        blocking: Whether to block until the lock is acquired (default True).

    Yields:
        The open file handle (binary mode for locking operations).

    Raises:
        BlockingIOError: If the lock cannot be acquired (non-blocking mode).
        OSError: If the file cannot be opened.
    """
    # Open in binary mode for locking; the caller can use the handle for I/O
    handle = open(path, _binary_mode(mode))
    try:
        _lock(handle, exclusive, blocking)
        yield handle
    finally:
        try:
            _unlock(handle)
        finally:
            handle.close()


class FileLock:
    """A reusable file lock object.

    Unlike file_lock(), this holds the handle open across lock/unlock cycles.
    Use when you need to acquire/release the lock multiple times without
    closing the file.
    """

    def __init__(
        self, path: str | os.PathLike, mode: str = "a+", encoding: str = "utf-8"
    ):
        self._path = path
        self._mode = mode
        self._encoding = encoding
        self._handle: IO[bytes] | None = None

    def acquire(self, exclusive: bool = True, blocking: bool = True) -> None:
        """Acquire the lock, opening the file if needed."""
        if self._handle is None:
            self._handle = open(self._path, _binary_mode(self._mode))
        _lock(self._handle, exclusive, blocking)

    def release(self) -> None:
        """Release the lock (but keep the handle open)."""
        if self._handle is not None:
            _unlock(self._handle)

    def close(self) -> None:
        """Release the lock and close the handle."""
        if self._handle is not None:
            try:
                _unlock(self._handle)
            finally:
                self._handle.close()
                self._handle = None

    def __enter__(self) -> "FileLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    @property
    def handle(self) -> IO[bytes] | None:
        """Return the underlying file handle."""
        return self._handle
