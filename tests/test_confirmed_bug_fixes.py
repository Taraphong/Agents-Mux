"""Regression tests for the confirmed-bug sweep.

Each test pins one defect found by audit and reproduced before the fix:
rate-table resets, pairing-limit races/evictions, duplicated .env keys,
binary-mode lock handles, protected-root listings, symlink command tokens,
PEM markers straddling a capture cut, non-atomic skill writes, a corrupt
memory database breaking the status report, and unrated upstream probes.
"""

import io
import os
import time

import pytest
from flask import Flask

import core.tools as tools
from core import auth, tls
from core.filelock import file_lock
from core.ratelimit import API_RATE_LIMITS, api_rate_limited
from core.redaction import mask_url_credentials, redact_secrets
from routes.index import index_bp
import routes.index as index_routes


# ---------------------------------------------------------------------------
# core/ratelimit.py: a full table must not reset every client's budget
# ---------------------------------------------------------------------------


@pytest.fixture()
def rate_table():
    API_RATE_LIMITS.clear()
    yield API_RATE_LIMITS
    API_RATE_LIMITS.clear()


def test_rate_limit_table_overflow_keeps_the_victim_budget(rate_table):
    assert api_rate_limited("chat", "victim", 2) is False
    assert api_rate_limited("chat", "victim", 2) is False
    assert api_rate_limited("chat", "victim", 2) is True

    now = time.time()
    for index in range(2005):
        rate_table[f"chat|other{index}"] = [now]

    # The victim is over budget and stays over budget after the overflow.
    assert api_rate_limited("chat", "victim", 2) is True


def test_rate_limit_table_overflow_drops_expired_entries(rate_table):
    stale = time.time() - 3600
    for index in range(2005):
        rate_table[f"chat|stale{index}"] = [stale]

    assert api_rate_limited("chat", "fresh", 2) is False
    assert len(rate_table) <= 2002


# ---------------------------------------------------------------------------
# core/auth.py pairing limiter: atomic counting, no eviction reset
# ---------------------------------------------------------------------------


@pytest.fixture()
def pairing_table():
    auth.AUTH_PAIRING_FAILURES.clear()
    yield auth.AUTH_PAIRING_FAILURES
    auth.AUTH_PAIRING_FAILURES.clear()


def test_pairing_attempts_are_counted_before_the_key_is_checked(pairing_table):
    results = [auth.record_pairing_attempt("203.0.113.9") for _ in range(9)]

    assert results[:8] == [True] * 8
    assert results[8] is False

    auth.clear_pairing_failures("203.0.113.9")
    assert auth.record_pairing_attempt("203.0.113.9") is True


def test_pairing_table_full_denies_new_clients_without_evicting(pairing_table):
    now = time.time()
    for index in range(auth.AUTH_PAIRING_FAILURE_LIMIT):
        pairing_table[f"198.51.100.{index}"] = [now] * 8

    assert auth.record_pairing_attempt("203.0.113.99") is False
    # The tracked clients keep their counters: nobody was evicted to make room.
    assert pairing_table["198.51.100.0"] == [now] * 8
    assert auth.pairing_attempt_allowed("198.51.100.0") is False


# ---------------------------------------------------------------------------
# core/tls.py: duplicated managed keys in .env must not survive a rewrite
# ---------------------------------------------------------------------------


def test_update_env_file_removes_every_duplicate_managed_key(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "AI_WEB_TLS_CERT=/dup/cert.pem\n"
        "AI_WEB_TLS_KEY=/dup/key.pem\n"
        "OTHER=keep-me\n"
        "AI_WEB_TLS_CERT=/orig/cert.pem\n"
        "AI_WEB_TLS_KEY=/orig/key.pem\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tls, "ENV_FILE", env_file)

    tls.update_env_file({"AI_WEB_TLS_CERT": "", "AI_WEB_TLS_KEY": ""})

    text = env_file.read_text(encoding="utf-8")
    assert "AI_WEB_TLS_CERT" not in text
    assert "AI_WEB_TLS_KEY" not in text
    assert "OTHER=keep-me" in text


def test_update_env_file_writes_a_duplicated_key_exactly_once(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "AI_WEB_TLS_CERT=/dup/cert.pem\nAI_WEB_TLS_CERT=/orig/cert.pem\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tls, "ENV_FILE", env_file)

    tls.update_env_file({"AI_WEB_TLS_CERT": "/new/cert.pem"})

    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert lines == ["AI_WEB_TLS_CERT=/new/cert.pem"]


# ---------------------------------------------------------------------------
# core/filelock.py: the yielded handle is binary as documented
# ---------------------------------------------------------------------------


def test_file_lock_handle_accepts_bytes(tmp_path):
    path = tmp_path / "held.lock"
    with file_lock(path) as handle:
        handle.write(b"locked")

    assert path.read_bytes() == b"locked"


# ---------------------------------------------------------------------------
# core/tools.py: listing and ls must stay inside the project-only boundary
# ---------------------------------------------------------------------------


@pytest.fixture()
def project_only(monkeypatch):
    monkeypatch.setattr(tools, "machine_access_enabled", lambda settings=None: False)


def test_list_files_rejects_a_protected_root(project_only):
    for path in ("../.git", "../history"):
        with pytest.raises(PermissionError):
            tools._handle_list_files({"path": path}, approved=False)


def test_list_files_still_lists_the_workspace(project_only):
    result = tools._handle_list_files({"path": "."}, approved=False)
    assert result["ok"] is True


def test_listed_workspace_paths_read_back_from_the_workspace(tmp_path, monkeypatch):
    project = tmp_path / "project"
    workspace = project / "workspace"
    (workspace / "scripts").mkdir(parents=True)
    script = workspace / "scripts" / "weather_fetcher.py"
    script.write_text("print(1)\n", encoding="utf-8")
    monkeypatch.setattr(tools, "PROJECT_ROOT", project)
    monkeypatch.setattr(
        tools,
        "PROJECT_ROOT_TEXT",
        os.path.normpath(os.path.realpath(str(project))),
    )
    monkeypatch.setattr(tools, "WORKSPACE_ROOT", workspace.relative_to(project))
    monkeypatch.setattr(tools, "machine_access_enabled", lambda settings=None: False)

    listed = tools._handle_list_files({"path": "."}, approved=False)

    assert listed["files"] == ["scripts/weather_fetcher.py"]
    read = tools._handle_read_file({"path": listed["files"][0]}, approved=False)
    assert read["ok"] is True
    assert read["path"] == "scripts/weather_fetcher.py"
    assert read["content"] == "print(1)\n"


def test_machine_access_rejects_paths_outside_the_allowlist(tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "note.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(
        tools, "load_settings", lambda: {"machine_access_allowlist": []}
    )

    with pytest.raises(PermissionError, match="allowlist"):
        tools._handle_read_file({"path": str(outside / "note.txt")}, approved=False)


def test_machine_access_accepts_an_explicit_allowlist_path(tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "note.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(
        tools,
        "load_settings",
        lambda: {"machine_access_allowlist": [str(outside)]},
    )

    result = tools._handle_read_file(
        {"path": str(outside / "note.txt")}, approved=False
    )
    assert result["content"] == "x"


@pytest.fixture()
def fake_project(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    (project / "app.py").write_text("print(1)\n", encoding="utf-8")
    monkeypatch.setattr(tools, "PROJECT_ROOT_TEXT", str(project))
    return project


def test_ls_symlink_escaping_the_project_is_rejected(fake_project, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("x", encoding="utf-8")
    (fake_project / "escape").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError):
        tools.ensure_safe_command_token("escape")


def test_ls_symlink_into_a_protected_folder_is_rejected(fake_project):
    protected = fake_project / ".git"
    protected.mkdir()
    (fake_project / "alias").symlink_to(protected, target_is_directory=True)

    with pytest.raises(ValueError):
        tools.ensure_safe_command_token("alias")


def test_ls_plain_project_paths_still_pass(fake_project):
    tools.ensure_safe_command_token("app.py")
    tools.ensure_safe_command_token("templates")
    tools.ensure_safe_command_token("HEAD~1")


# ---------------------------------------------------------------------------
# PEM masking at the capture-tail boundary
# ---------------------------------------------------------------------------


def _capture(data: bytes) -> str:
    text, _cut = tools.read_command_capture(io.BytesIO(data))
    return text


def test_pem_begin_straddling_the_tail_cut_is_masked():
    tail = tools.COMMAND_MAX_OUTPUT_BYTES
    begin = "-----BEGIN RSA PRIVATE KEY-----\n"
    end = "-----END RSA PRIVATE KEY-----\n"
    body_budget = tail - 10 - len(begin) - len(end)
    body = "SECRETKEYBODY" + ("B" * (body_budget - len("SECRETKEYBODY")))
    data = ("p" * 1000 + begin + body + end).encode()

    text = _capture(data)

    assert "SECRETKEYBODY" not in text
    assert "private key hidden" in text


def test_pem_begin_before_the_lookback_window_is_masked_via_its_end():
    begin = "-----BEGIN RSA PRIVATE KEY-----\n"
    end = "-----END RSA PRIVATE KEY-----\n"
    body = "SECRETKEYBODY" + ("B" * 150_000)
    data = ("p" * 1000 + begin + body + end).encode()

    text = _capture(data)

    assert "SECRETKEYBODY" not in text


def test_url_credentials_without_a_password_mask_the_whole_userinfo():
    assert mask_url_credentials("https://TOKEN:@example.com/v1") == (
        "https://••••••••@example.com/v1"
    )
    assert mask_url_credentials("https://user:pass@example.com/v1") == (
        "https://user:••••••••@example.com/v1"
    )


def test_secret_query_variants_are_masked():
    text = redact_secrets(
        "https://x.test/?apiKey=abc123&password=hunter2&access-token=toksecretvalue"
    )
    assert "abc123" not in text
    assert "hunter2" not in text
    assert "toksecretvalue" not in text


# ---------------------------------------------------------------------------
# core/skills.py: a bad resource must not leave a half-written skill
# ---------------------------------------------------------------------------


@pytest.fixture()
def skills_root(tmp_path, monkeypatch):
    from core import skills as module

    root = tmp_path / "skills"
    root.mkdir()
    monkeypatch.setattr(module, "SKILLS_ROOT", root)
    monkeypatch.setattr(
        module,
        "SKILLS_ROOT_TEXT",
        os.path.normpath(os.path.realpath(str(root))),
    )
    return module


def test_save_skill_validates_all_resources_before_writing(skills_root):
    with pytest.raises(ValueError):
        skills_root.save_skill(
            "half-written",
            description="looks fine",
            content="body",
            files={
                "scripts/ok.py": "print(1)\n",
                "references/bad.md": 42,
            },
        )

    directory = skills_root.skill_dir("half-written")
    assert not (directory / "scripts" / "ok.py").exists()
    assert not (directory / "SKILL.md").exists()


# ---------------------------------------------------------------------------
# /api/status, /api/models: explicit upstream probes are rate limited
# ---------------------------------------------------------------------------


def _probe_client(monkeypatch, buckets):
    def recorder(bucket):
        buckets.append(bucket)
        return None

    monkeypatch.setattr(index_routes, "rate_limit_response", recorder)
    monkeypatch.setattr(
        index_routes,
        "load_settings",
        lambda: {"provider": "gemini", "model": "saved-model"},
    )
    monkeypatch.setattr(
        index_routes,
        "provider_readiness",
        lambda settings, language, verify_model=False: {"ready": True},
    )
    monkeypatch.setattr(
        index_routes,
        "models_response",
        lambda provider, settings: {"models": []},
    )
    app = Flask(__name__)
    app.register_blueprint(index_bp)
    return app.test_client()


def test_status_probe_and_model_lists_spend_probe_budget(monkeypatch):
    buckets = []
    client = _probe_client(monkeypatch, buckets)

    client.get("/api/status?lang=en")
    assert buckets == []

    client.get("/api/status?provider=gemini&model=probed-model&lang=en")
    client.get("/api/models?provider=gemini")

    assert buckets == ["probe", "probe"]


# ---------------------------------------------------------------------------
# core/memory: a corrupt database degrades the status report, not a 500
# ---------------------------------------------------------------------------


def test_memory_status_survives_a_corrupt_database(engine):
    engine.DATABASE_FILE.write_bytes(b"this is not a sqlite database" * 10)

    report = engine.status()

    assert report["counts"] == {}
    assert report["messages"] == 0
    assert report["conversations"] == 0
    assert "vector_error" in report["capabilities"]


# ---------------------------------------------------------------------------
# services/scheduler catch-up timing sanity (slow cron search stays bounded)
# ---------------------------------------------------------------------------


def test_missed_occurrence_search_is_fast_for_a_daily_job():
    from datetime import datetime, timedelta, timezone

    from services.scheduler import _missed_occurrence

    tz = timezone(timedelta(hours=7))
    now = datetime(2026, 11, 25, 10, 0, tzinfo=tz)
    job = {
        "schedule": "0 9 * * *",
        "created_at": "2026-11-20T00:00:00+07:00",
        "last_run_key": "2026-11-24 09:00",
    }
    started = time.perf_counter()
    missed = _missed_occurrence(job, now)
    elapsed = time.perf_counter() - started

    assert missed == datetime(2026, 11, 25, 9, 0, tzinfo=tz)
    assert elapsed < 5
