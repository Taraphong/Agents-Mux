"""Status, environment and watcher paths in core.update_job."""

import threading
from datetime import datetime

import pytest

import core.update_job as update_job


@pytest.fixture(autouse=True)
def clean_update_state(monkeypatch, tmp_path):
    update_job.UPDATE_JOB.clear()
    monkeypatch.setattr(update_job, "UPDATE_LOG_FILE", tmp_path / "update.log")
    monkeypatch.setattr(
        update_job, "UPDATE_STATUS_FILE", tmp_path / "update-status.json"
    )
    yield
    update_job.UPDATE_JOB.clear()


def test_update_build_info_reads_app_py_and_tolerates_a_missing_one(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(update_job, "PROJECT_ROOT", tmp_path)
    assert update_job.update_build_info() == {"app_updated_at": "", "app_size": 0}

    (tmp_path / "app.py").write_text("print('hi')", encoding="utf-8")
    info = update_job.update_build_info()
    assert info["app_size"] == len("print('hi')")
    assert info["app_updated_at"]


def test_update_script_ready_requires_an_executable_file(tmp_path, monkeypatch):
    script = tmp_path / "update.sh"
    monkeypatch.setattr(update_job, "UPDATE_SCRIPT", script)
    assert update_job.update_script_ready() is False

    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o644)
    assert update_job.update_script_ready() is False

    script.chmod(0o755)
    assert update_job.update_script_ready() is True


def test_update_log_tail_handles_missing_and_long_logs(monkeypatch):
    assert update_job.update_log_tail() == ("", False)

    update_job.UPDATE_LOG_FILE.write_text(
        "\n".join(f"line {index}" for index in range(5)), encoding="utf-8"
    )
    monkeypatch.setattr(update_job, "UPDATE_LOG_TAIL_LINES", 2)
    tail, truncated = update_job.update_log_tail()
    assert tail == "line 3\nline 4"
    assert truncated is True


def test_save_and_load_update_status_round_trip():
    update_job.save_update_status({"mode": "check", "source": "branch"})
    assert update_job.load_update_status() == {
        "mode": "check",
        "source": "branch",
    }
    update_job.UPDATE_STATUS_FILE.write_text("[]", encoding="utf-8")
    assert update_job.load_update_status() == {}
    update_job.UPDATE_STATUS_FILE.write_text("{broken", encoding="utf-8")
    assert update_job.load_update_status() == {}
    update_job.UPDATE_STATUS_FILE.unlink()
    assert update_job.load_update_status() == {}


def test_save_update_status_ignores_write_errors(tmp_path, monkeypatch):
    blocker = tmp_path / "blocker"
    blocker.write_text("file", encoding="utf-8")
    monkeypatch.setattr(update_job, "UPDATE_STATUS_FILE", blocker / "status.json")
    assert update_job.save_update_status({"mode": "check"}) is None
    monkeypatch.setattr(
        update_job.os, "replace", lambda *_a: (_ for _ in ()).throw(OSError("disk"))
    )
    monkeypatch.setattr(update_job, "UPDATE_STATUS_FILE", tmp_path / "status.json")
    assert update_job.save_update_status({"mode": "check"}) is None


def test_process_is_alive_handles_pids_and_permissions(monkeypatch):
    assert update_job.process_is_alive("not-a-pid") is False
    assert update_job.process_is_alive(None) is False

    def raise_lookup(_pid, _sig):
        raise ProcessLookupError()

    monkeypatch.setattr(update_job.os, "kill", raise_lookup)
    assert update_job.process_is_alive(123) is False

    def raise_permission(_pid, _sig):
        raise PermissionError()

    monkeypatch.setattr(update_job.os, "kill", raise_permission)
    assert update_job.process_is_alive(123) is True

    monkeypatch.setattr(update_job.os, "kill", lambda _pid, _sig: None)
    assert update_job.process_is_alive(123) is True


def test_update_log_finished_at_reads_the_log_mtime():
    assert update_job.update_log_finished_at() == ""
    update_job.UPDATE_LOG_FILE.write_text("done\n", encoding="utf-8")
    assert update_job.update_log_finished_at()


def test_update_log_succeeded_returns_none_without_verdicts():
    assert update_job.update_log_succeeded("nothing here") is None


def test_update_check_result_reads_markers():
    assert update_job.update_check_result("no marker") is None
    assert update_job.update_check_result("UPDATE_CHANGED=abc") is None
    assert update_job.update_check_result("  UPDATE_CHANGED= 7 ") == 7


def test_update_check_state_defaults_with_empty_snapshot():
    state = update_job.update_check_state({}, "UPDATE_CHANGED=2")
    assert state == {
        "finished_at": "",
        "changed": 2,
        "available": None,
        "source": "",
        "target": "",
    }
    failed = update_job.update_check_state(
        {"running": False, "job": {"mode": "check", "ok": False}}, "UPDATE_CHANGED=2"
    )
    assert failed["available"] is None


def test_update_job_snapshot_reports_the_live_process():
    class FakeProcess:
        def poll(self):
            return None

    update_job.UPDATE_JOB.update(
        {"process": FakeProcess(), "mode": "check", "source": "branch", "target": "dev"}
    )
    snapshot = update_job.update_job_snapshot()
    assert snapshot["running"] is True
    assert snapshot["job"]["mode"] == "check"
    assert snapshot["job"]["source"] == "branch"
    assert snapshot["job"]["target"] == "dev"


def test_update_job_snapshot_handles_an_empty_status():
    assert update_job.update_job_snapshot() == {
        "running": False,
        "job": {
            "mode": "",
            "started_at": "",
            "finished_at": "",
            "ok": None,
            "exit_code": None,
            "trigger": "",
            "source": "",
            "target": "",
        },
    }


def test_update_job_snapshot_reports_a_running_persisted_job(monkeypatch):
    monkeypatch.setattr(
        update_job,
        "load_update_status",
        lambda: {
            "mode": "apply",
            "pid": 99,
            "source": "branch",
            "target": "main",
            "started_at": "2026-01-01 00:00:00",
        },
    )
    monkeypatch.setattr(update_job, "process_is_alive", lambda _pid: True)
    snapshot = update_job.update_job_snapshot()
    assert snapshot["running"] is True
    assert snapshot["job"]["finished_at"] == ""
    assert snapshot["job"]["ok"] is None


def test_update_auto_settings_and_idle_seconds_use_the_real_helpers(monkeypatch):
    import core.memory
    import core.settings

    monkeypatch.setattr(
        core.settings, "load_settings", lambda: {"update": {"auto_check": False}}
    )
    assert update_job.update_auto_settings() == {
        "auto_check": False,
        "idle_minutes": 30,
    }
    monkeypatch.setattr(core.memory, "idle_seconds", lambda: 12.7)
    assert update_job.update_idle_seconds() == 12.7


def test_update_auto_state_reports_the_config_and_last_check(monkeypatch):
    monkeypatch.setattr(
        update_job,
        "update_auto_settings",
        lambda: {"auto_check": True, "idle_minutes": 45},
    )
    monkeypatch.setattr(update_job, "update_idle_seconds", lambda: 12.9)
    monkeypatch.setattr(
        update_job,
        "load_update_status",
        lambda: {"auto_checked_at": "2026-01-01 10:00:00"},
    )
    assert update_job.update_auto_state() == {
        "enabled": True,
        "idle_minutes": 45,
        "idle_seconds": 12,
        "last_auto_check_at": "2026-01-01 10:00:00",
    }


def test_watch_update_job_records_the_exit_status():
    class FakeProcess:
        def __init__(self, code):
            self.code = code

        def wait(self):
            return self.code

    update_job.watch_update_job(FakeProcess(0))
    assert update_job.UPDATE_JOB["exit_code"] == 0
    assert update_job.UPDATE_JOB["ok"] is True
    assert update_job.UPDATE_JOB["finished_at"]

    update_job.watch_update_job(FakeProcess(2))
    assert update_job.UPDATE_JOB["exit_code"] == 2
    assert update_job.UPDATE_JOB["ok"] is False


def test_start_update_job_validates_mode_and_script(tmp_path, monkeypatch):
    with pytest.raises(update_job.UpdateJobError) as error:
        update_job.start_update_job("bogus")
    assert error.value.kind == "invalid_mode"

    monkeypatch.setattr(update_job, "update_script_ready", lambda: False)
    with pytest.raises(update_job.UpdateJobError) as error:
        update_job.start_update_job("check")
    assert error.value.kind == "missing"


def test_start_update_job_refuses_a_running_job(tmp_path, monkeypatch):
    monkeypatch.setattr(update_job, "update_script_ready", lambda: True)
    monkeypatch.setattr(
        update_job, "update_job_snapshot", lambda: {"running": True, "job": {}}
    )
    with pytest.raises(update_job.UpdateJobError) as error:
        update_job.start_update_job("check")
    assert error.value.kind == "busy"

    class RunningProcess:
        pid = 7

        def poll(self):
            return None

    monkeypatch.setattr(
        update_job, "update_job_snapshot", lambda: {"running": False, "job": {}}
    )
    update_job.UPDATE_JOB["process"] = RunningProcess()
    with pytest.raises(update_job.UpdateJobError) as error:
        update_job.start_update_job("check")
    assert error.value.kind == "busy"


def test_start_update_job_reports_popen_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(update_job, "update_script_ready", lambda: True)
    monkeypatch.setattr(
        update_job, "update_job_snapshot", lambda: {"running": False, "job": {}}
    )

    def explode(*_args, **_kwargs):
        raise OSError("cannot execute")

    monkeypatch.setattr(update_job.subprocess, "Popen", explode)
    with pytest.raises(update_job.UpdateJobError) as error:
        update_job.start_update_job("check")
    assert error.value.kind == "start_failed"


def test_start_update_job_records_auto_checks(monkeypatch, tmp_path):
    class FakeProcess:
        pid = 55

        def poll(self):
            return None

        def wait(self):
            return 0

    started = []
    status = {}
    monkeypatch.setattr(update_job, "update_script_ready", lambda: True)
    monkeypatch.setattr(
        update_job, "update_job_snapshot", lambda: {"running": False, "job": {}}
    )
    monkeypatch.setattr(
        update_job.subprocess,
        "Popen",
        lambda args, **_kwargs: started.append(args) or FakeProcess(),
    )
    monkeypatch.setattr(update_job, "load_update_status", lambda: dict(status))
    monkeypatch.setattr(
        update_job, "save_update_status", lambda payload: status.update(payload)
    )
    monkeypatch.setattr(
        update_job.threading,
        "Thread",
        lambda *_args, **_kwargs: type(
            "FakeThread", (), {"start": lambda _self: None}
        )(),
    )

    update_job.start_update_job("check", trigger="auto")

    assert started[0][1:] == ["--branch", "main", "--dry-run", "--no-restart"]
    assert status["auto_checked_at"] == status["started_at"]
    assert status["trigger"] == "auto"
    assert update_job.UPDATE_JOB["pid"] == 55


def test_maybe_run_auto_check_returns_false_when_start_fails(monkeypatch):
    monkeypatch.setattr(
        update_job,
        "update_auto_settings",
        lambda: {"auto_check": True, "idle_minutes": 30},
    )
    monkeypatch.setattr(update_job, "update_idle_seconds", lambda: 999999)
    monkeypatch.setattr(
        update_job, "update_job_snapshot", lambda: {"running": False, "job": {}}
    )
    monkeypatch.setattr(update_job, "_LAST_AUTO_CHECK", 0.0)

    def fail(*_args, **_kwargs):
        raise update_job.UpdateJobError("busy")

    monkeypatch.setattr(update_job, "start_update_job", fail)
    assert update_job.maybe_run_auto_check() is False


def test_update_watch_loop_runs_ticks_and_survives_errors(monkeypatch):
    sleeps = []
    ticks = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise StopIteration

    def failing_tick():
        ticks.append("tick")
        raise RuntimeError("tick failed")

    monkeypatch.setattr(update_job.time, "sleep", fake_sleep)
    monkeypatch.setattr(update_job, "maybe_run_auto_check", failing_tick)

    with pytest.raises(StopIteration):
        update_job.update_watch_loop()

    assert sleeps == [
        update_job.UPDATE_WATCH_START_DELAY_SECONDS,
        update_job.UPDATE_WATCH_INTERVAL_SECONDS,
    ]
    assert ticks == ["tick"]


def test_start_update_watcher_starts_one_thread(monkeypatch):
    monkeypatch.setattr(update_job, "_WATCHER_STARTED", False)
    started = []

    class FakeThread:
        def __init__(self, target=None, daemon=None, name=None):
            started.append({"target": target, "daemon": daemon, "name": name})

        def start(self):
            return None

    monkeypatch.setattr(update_job.threading, "Thread", FakeThread)

    update_job.start_update_watcher()
    update_job.start_update_watcher()

    assert len(started) == 1
    assert started[0]["name"] == "update-watcher"
    assert started[0]["daemon"] is True
    assert update_job._WATCHER_STARTED is True


def test_save_update_status_is_current_after_a_round_trip():
    payload = {
        "mode": "check",
        "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "pid": 123,
    }
    update_job.save_update_status(payload)
    assert update_job.load_update_status() == payload


def test_update_job_lock_is_a_plain_thread_lock():
    assert isinstance(update_job.UPDATE_JOB_LOCK, type(threading.Lock()))
