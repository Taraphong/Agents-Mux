"""Cross-process file locking in core.filelock."""

import pytest

from core import filelock


def test_binary_mode_keeps_binary_and_adds_it_otherwise():
    assert filelock._binary_mode("a+") == "a+b"
    assert filelock._binary_mode("r+b") == "r+b"
    assert filelock._binary_mode("w") == "wb"


def test_file_lock_creates_the_file_and_yields_a_binary_handle(tmp_path):
    path = tmp_path / "lock.txt"
    with filelock.file_lock(path) as handle:
        assert path.exists()
        assert "b" in handle.mode
        handle.write(b"data")
    assert path.read_bytes() == b"data"


def test_file_lock_releases_after_an_exception(tmp_path):
    path = tmp_path / "lock.txt"
    with pytest.raises(RuntimeError):
        with filelock.file_lock(path):
            raise RuntimeError("boom")

    first = filelock.FileLock(path)
    first.acquire(blocking=False)
    first.close()

    with filelock.file_lock(path, blocking=False):
        pass


def test_file_lock_non_blocking_raises_when_another_process_holds_it(tmp_path):
    path = tmp_path / "lock.txt"
    with filelock.file_lock(path):
        with pytest.raises(BlockingIOError):
            with filelock.file_lock(path, blocking=False):
                pass
    with filelock.file_lock(path, blocking=False, exclusive=False):
        pass


def test_file_lock_supports_shared_locks(tmp_path):
    path = tmp_path / "shared.txt"
    path.write_text("", encoding="utf-8")
    with filelock.file_lock(path, mode="r", exclusive=False) as first:
        assert "b" in first.mode
        with filelock.file_lock(path, mode="r", exclusive=False):
            pass
        with pytest.raises(BlockingIOError):
            with filelock.file_lock(path, mode="r", exclusive=True, blocking=False):
                pass


def test_file_lock_opens_text_mode_as_binary(tmp_path):
    path = tmp_path / "lock.txt"
    with filelock.file_lock(path, mode="w+", encoding="utf-8") as handle:
        assert "b" in handle.mode
        assert "w" in handle.mode or "r" in handle.mode
        handle.write(b"binary")


def test_file_lock_unlock_error_still_closes_the_handle(tmp_path, monkeypatch):
    path = tmp_path / "lock.txt"
    closed = []

    def explode(_handle):
        raise OSError("unlock failed")

    monkeypatch.setattr(filelock, "_unlock", explode)
    with pytest.raises(OSError):
        with filelock.file_lock(path) as handle:
            original_close = handle.close

            def tracking_close():
                closed.append(True)
                original_close()

            handle.close = tracking_close

    assert closed == [True]


def test_file_lock_windows_helpers_raise_blocking_errors(monkeypatch):
    if not hasattr(filelock, "msvcrt"):
        pytest.skip("Windows-only lock helpers")
    monkeypatch.setattr(
        filelock.msvcrt,
        "locking",
        lambda *_args: (_ for _ in ()).throw(OSError("busy")),
    )
    handle = object()
    with pytest.raises(BlockingIOError):
        filelock._lock(handle, blocking=True)
    with pytest.raises(BlockingIOError):
        filelock._lock(handle, blocking=False)
    filelock._unlock(handle)


def test_file_lock_windows_success_path(monkeypatch):
    if not hasattr(filelock, "msvcrt"):
        pytest.skip("Windows-only lock helpers")
    calls = []
    monkeypatch.setattr(
        filelock.msvcrt, "locking", lambda fd, mode, length: calls.append(mode)
    )

    class FakeHandle:
        def fileno(self):
            return 7

    filelock._lock(FakeHandle(), blocking=True)
    filelock._lock(FakeHandle(), exclusive=False, blocking=False)
    filelock._unlock(FakeHandle())
    assert calls == [
        filelock.msvcrt.LK_LOCK,
        filelock.msvcrt.LK_NBLCK,
        filelock.msvcrt.LK_UNLCK,
    ]


def test_file_lock_object_acquire_release_and_close(tmp_path):
    path = tmp_path / "object.lock"
    lock = filelock.FileLock(path)
    assert lock.handle is None
    lock.release()
    lock.close()

    lock.acquire(blocking=False)
    assert lock.handle is not None
    assert path.exists()
    lock.release()
    lock.acquire(blocking=False, exclusive=False)
    lock.close()
    assert lock.handle is None
    lock.close()


def test_file_lock_object_context_manager_and_conflict(tmp_path):
    path = tmp_path / "object.lock"
    with filelock.FileLock(path) as held:
        assert held.handle is not None
        other = filelock.FileLock(path)
        with pytest.raises(BlockingIOError):
            other.acquire(blocking=False)
        other.close()

    with filelock.FileLock(path) as again:
        assert again.handle is not None
    assert path.exists()


def test_file_lock_object_reuses_an_open_handle(tmp_path):
    path = tmp_path / "object.lock"
    lock = filelock.FileLock(path)
    lock.acquire(blocking=False)
    first = lock.handle
    lock.release()
    lock.acquire(blocking=False)
    assert lock.handle is first
    lock.close()
