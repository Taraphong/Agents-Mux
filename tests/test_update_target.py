"""Choosing the release or branch the updater installs.

The page sends one of three sources and a validated name; update.sh receives
it as --tag or --branch, and the GitHub list only feeds the page.
"""

import threading

import pytest

import core.update_job as update_job
import core.update_sources as update_sources_module


@pytest.fixture(autouse=True)
def _clean_update_job():
    update_job.UPDATE_JOB.clear()
    yield
    update_job.UPDATE_JOB.clear()


class _FakeProcess:
    pid = 4321

    def poll(self):
        return None

    def wait(self):
        return 0


def _prepare_start(monkeypatch, tmp_path):
    started = []
    status = {}

    def fake_popen(args, **_kwargs):
        started.append(args)
        return _FakeProcess()

    monkeypatch.setattr(update_job, "UPDATE_SCRIPT", tmp_path / "update.sh")
    monkeypatch.setattr(update_job, "UPDATE_LOG_FILE", tmp_path / "update.log")
    monkeypatch.setattr(update_job, "update_script_ready", lambda: True)
    monkeypatch.setattr(
        update_job, "update_job_snapshot", lambda: {"running": False, "job": {}}
    )
    monkeypatch.setattr(update_job.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(update_job, "load_update_status", lambda: dict(status))
    monkeypatch.setattr(
        update_job, "save_update_status", lambda payload: status.update(payload)
    )
    # The watcher thread only records the exit status, which the test does
    # not read, so it must not start during a test.
    monkeypatch.setattr(
        threading,
        "Thread",
        lambda *_args, **_kwargs: type(
            "FakeThread", (), {"start": lambda _self: None}
        )(),
    )
    return started, status


def _clear_sources_cache():
    update_sources_module._SOURCES_CACHE.clear()
    update_sources_module._SOURCES_FETCHED_AT = 0.0


def test_normalize_update_target_accepts_the_three_sources():
    assert update_job.normalize_update_target("latest", "") == {
        "source": "latest",
        "value": "",
    }
    # A repository without a published release still works: an absent source
    # means the page default, the main branch.
    assert update_job.normalize_update_target("", "") == {
        "source": "branch",
        "value": "main",
    }
    assert update_job.normalize_update_target("tag", " v1.2.3 ") == {
        "source": "tag",
        "value": "v1.2.3",
    }
    assert update_job.normalize_update_target("branch", "feature/login") == {
        "source": "branch",
        "value": "feature/login",
    }


@pytest.mark.parametrize(
    "source,value",
    [
        ("tag", ""),
        ("tag", "--dry-run"),
        ("tag", "v1.2.3 --branch main"),
        ("tag", "v1.2.3;rm -rf"),
        ("branch", "main..evil"),
        ("branch", "release/"),
        ("branch", "bad branch"),
        ("url", "https://example.invalid/source.tar.gz"),
    ],
)
def test_normalize_update_target_rejects_bad_names(source, value):
    with pytest.raises(update_job.UpdateJobError) as error:
        update_job.normalize_update_target(source, value)
    assert error.value.kind == "invalid_target"


def test_start_update_job_checks_the_chosen_tag(tmp_path, monkeypatch):
    started, status = _prepare_start(monkeypatch, tmp_path)
    update_job.start_update_job("check", target={"source": "tag", "value": "v1.2.3"})
    assert started[0][1:] == ["--tag", "v1.2.3", "--dry-run", "--no-restart"]
    assert status["source"] == "tag"
    assert status["target"] == "v1.2.3"


def test_start_update_job_installs_the_chosen_branch(tmp_path, monkeypatch):
    started, status = _prepare_start(monkeypatch, tmp_path)
    update_job.start_update_job("apply", target={"source": "branch", "value": "dev"})
    assert started[0][1:] == ["--branch", "dev"]
    assert status["source"] == "branch"
    assert status["target"] == "dev"


def test_start_update_job_defaults_to_the_main_branch(tmp_path, monkeypatch):
    started, status = _prepare_start(monkeypatch, tmp_path)
    update_job.start_update_job("check")
    assert started[0][1:] == ["--branch", "main", "--dry-run", "--no-restart"]
    assert status["source"] == "branch"
    assert status["target"] == "main"


def test_start_update_job_can_still_install_the_latest_release(tmp_path, monkeypatch):
    started, status = _prepare_start(monkeypatch, tmp_path)
    update_job.start_update_job("apply", target={"source": "latest", "value": ""})
    assert started[0][1:] == []
    assert status["source"] == "latest"
    assert status["target"] == ""


def test_persisted_update_target_falls_back_to_the_main_branch(monkeypatch):
    monkeypatch.setattr(
        update_job,
        "load_update_status",
        lambda: {"source": "branch", "target": "bad branch"},
    )
    assert update_job.persisted_update_target() == {
        "source": "branch",
        "value": "main",
    }
    monkeypatch.setattr(
        update_job,
        "load_update_status",
        lambda: {"source": "tag", "target": "v2.0.0"},
    )
    assert update_job.persisted_update_target() == {
        "source": "tag",
        "value": "v2.0.0",
    }


def test_update_check_state_keeps_the_checked_source():
    snapshot = {
        "running": False,
        "job": {
            "mode": "check",
            "finished_at": "2026-01-01 10:00:00",
            "ok": True,
            "source": "branch",
            "target": "dev",
        },
    }
    state = update_job.update_check_state(snapshot, "UPDATE_CHANGED=0")
    assert state["source"] == "branch"
    assert state["target"] == "dev"


def test_persisted_update_target_ignores_a_saved_latest_release(monkeypatch):
    # The page default is the main branch: restoring a saved "latest release"
    # would make every check fail on a repository without a release.
    monkeypatch.setattr(
        update_job,
        "load_update_status",
        lambda: {"source": "latest", "target": ""},
    )
    assert update_job.persisted_update_target() == {
        "source": "branch",
        "value": "main",
    }


def test_maybe_run_auto_check_ignores_a_saved_latest_release(monkeypatch):
    calls = []
    monkeypatch.setattr(
        update_job,
        "update_auto_settings",
        lambda: {"auto_check": True, "idle_minutes": 30},
    )
    monkeypatch.setattr(update_job, "update_idle_seconds", lambda: 31 * 60)
    monkeypatch.setattr(
        update_job, "update_job_snapshot", lambda: {"running": False, "job": {}}
    )
    monkeypatch.setattr(
        update_job,
        "load_update_status",
        lambda: {"source": "latest", "target": ""},
    )
    monkeypatch.setattr(
        update_job, "start_update_job", lambda *args, **kwargs: calls.append(kwargs)
    )
    monkeypatch.setattr(update_job, "_LAST_AUTO_CHECK", 0.0)
    assert update_job.maybe_run_auto_check() is True
    assert calls[0]["target"] == {"source": "branch", "value": "main"}


def test_maybe_run_auto_check_reuses_a_saved_branch(monkeypatch):
    calls = []
    monkeypatch.setattr(
        update_job,
        "update_auto_settings",
        lambda: {"auto_check": True, "idle_minutes": 30},
    )
    monkeypatch.setattr(update_job, "update_idle_seconds", lambda: 31 * 60)
    monkeypatch.setattr(
        update_job, "update_job_snapshot", lambda: {"running": False, "job": {}}
    )
    monkeypatch.setattr(
        update_job,
        "load_update_status",
        lambda: {"source": "branch", "target": "dev"},
    )
    monkeypatch.setattr(
        update_job, "start_update_job", lambda *args, **kwargs: calls.append(kwargs)
    )
    monkeypatch.setattr(update_job, "_LAST_AUTO_CHECK", 0.0)
    assert update_job.maybe_run_auto_check() is True
    assert calls[0]["target"] == {"source": "branch", "value": "dev"}


def test_maybe_run_auto_check_reuses_the_saved_target(monkeypatch):
    calls = []
    monkeypatch.setattr(
        update_job,
        "update_auto_settings",
        lambda: {"auto_check": True, "idle_minutes": 30},
    )
    monkeypatch.setattr(update_job, "update_idle_seconds", lambda: 31 * 60)
    monkeypatch.setattr(
        update_job, "update_job_snapshot", lambda: {"running": False, "job": {}}
    )
    monkeypatch.setattr(
        update_job,
        "persisted_update_target",
        lambda: {"source": "branch", "value": "dev"},
    )
    monkeypatch.setattr(
        update_job, "start_update_job", lambda *args, **kwargs: calls.append(kwargs)
    )
    monkeypatch.setattr(update_job, "_LAST_AUTO_CHECK", 0.0)
    assert update_job.maybe_run_auto_check() is True
    assert calls[0]["target"] == {"source": "branch", "value": "dev"}


def test_update_sources_lists_releases_and_branches(monkeypatch):
    calls = []

    def fake_get(path):
        calls.append(path)
        if path.startswith("/releases"):
            return [
                {"tag_name": "v2.0.0", "name": "v2", "prerelease": False},
                {"tag_name": "v1.0.0"},
                {"tag_name": "v1.0.0"},
                {"tag_name": ""},
            ]
        return [{"name": "dev"}, {"name": "main"}, {"name": "main"}]

    monkeypatch.setattr(update_sources_module, "_github_get", fake_get)
    _clear_sources_cache()
    data = update_sources_module.update_sources(refresh=True)
    _clear_sources_cache()
    assert data["ok"] is True
    # Only the tag and branch names are read, without duplicates.
    assert data["releases"] == ["v2.0.0", "v1.0.0"]
    # The page defaults to this branch, so it leads the list.
    assert data["branches"] == ["main", "dev"]
    # Main is already listed, so it is not requested again.
    assert "/branches/main" not in calls


def test_update_sources_offers_the_default_branch_outside_the_page(monkeypatch):
    calls = []

    def fake_get(path):
        calls.append(path)
        if path.startswith("/releases"):
            return []
        if path == "/branches/main":
            return {"name": "main"}
        return [{"name": "dev"}, {"name": "feature"}]

    monkeypatch.setattr(update_sources_module, "_github_get", fake_get)
    _clear_sources_cache()
    data = update_sources_module.update_sources(refresh=True)
    _clear_sources_cache()
    # A repository with more than one page of branches still offers the
    # default branch the page starts from.
    assert data["branches"] == ["main", "dev", "feature"]
    assert "/branches/main" in calls


def test_update_sources_keeps_the_last_list_after_a_failure(monkeypatch):
    def ok_get(path):
        if path.startswith("/releases"):
            return [{"tag_name": "v1.0.0"}]
        return [{"name": "main"}]

    monkeypatch.setattr(update_sources_module, "_github_get", ok_get)
    monkeypatch.setattr(update_sources_module, "log_event", lambda *_a, **_k: None)
    _clear_sources_cache()
    update_sources_module.update_sources(refresh=True)

    def failing_get(_path):
        raise RuntimeError("offline")

    monkeypatch.setattr(update_sources_module, "_github_get", failing_get)
    data = update_sources_module.update_sources(refresh=True)
    _clear_sources_cache()
    assert data["ok"] is False
    assert data["releases"] == ["v1.0.0"]
    assert data["branches"] == ["main"]


def test_update_sources_reports_a_failed_lookup(monkeypatch):
    def failing_get(_path):
        raise RuntimeError("offline")

    monkeypatch.setattr(update_sources_module, "_github_get", failing_get)
    _clear_sources_cache()
    data = update_sources_module.update_sources(refresh=True)
    _clear_sources_cache()
    assert data["ok"] is False
    assert data["releases"] == []
    assert data["branches"] == []
