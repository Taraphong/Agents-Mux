"""Pairing keys, rate limits and device sessions in core.auth."""

import json
import stat
from datetime import timedelta

import pytest
from flask import Flask

from core import auth


@pytest.fixture(autouse=True)
def isolated_auth(tmp_path, monkeypatch):
    """Point the auth store at a temporary file and clear rate-limit state."""
    monkeypatch.setattr(auth, "AUTH_FILE", tmp_path / "auth.json")
    auth.AUTH_PAIRING_FAILURES.clear()
    yield
    auth.AUTH_PAIRING_FAILURES.clear()


def future_stamp(days: int = 1) -> str:
    return auth.auth_timestamp(auth.auth_now() + timedelta(days=days))


def past_stamp(days: int = 1) -> str:
    return auth.auth_timestamp(auth.auth_now() - timedelta(days=days))


def test_load_auth_state_returns_empty_state_for_a_missing_file():
    assert auth.load_auth_state() == {
        "version": 1,
        "pairing_keys": [],
        "sessions": [],
    }


def test_load_auth_state_tolerates_broken_json():
    auth.AUTH_FILE.write_text("{not json", encoding="utf-8")
    assert auth.load_auth_state() == auth.empty_auth_state()


def test_load_auth_state_tolerates_a_non_dict_document():
    auth.AUTH_FILE.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    assert auth.load_auth_state() == auth.empty_auth_state()


def test_load_auth_state_keeps_only_dict_items_in_known_lists():
    auth.AUTH_FILE.write_text(
        json.dumps(
            {
                "version": 1,
                "pairing_keys": [{"id": "a"}, "bad", 5],
                "sessions": {"not": "a list"},
                "extra": True,
            }
        ),
        encoding="utf-8",
    )
    state = auth.load_auth_state()
    assert state["pairing_keys"] == [{"id": "a"}]
    assert state["sessions"] == []
    assert "extra" not in state


def test_load_auth_state_handles_a_non_list_field():
    auth.AUTH_FILE.write_text(
        json.dumps({"pairing_keys": "nope", "sessions": [{"id": "s"}, 1]}),
        encoding="utf-8",
    )
    state = auth.load_auth_state()
    assert state["pairing_keys"] == []
    assert state["sessions"] == [{"id": "s"}]


def test_save_auth_state_creates_parents_with_owner_only_permissions(tmp_path):
    target = tmp_path / "nested" / "auth.json"
    auth.AUTH_FILE = target

    auth.save_auth_state({"version": 1, "pairing_keys": [], "sessions": [{"id": "x"}]})

    assert target.is_file()
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert json.loads(target.read_text(encoding="utf-8")) == {
        "version": 1,
        "pairing_keys": [],
        "sessions": [{"id": "x"}],
    }
    assert not target.with_suffix(".tmp").exists()


def test_hash_auth_token_is_deterministic_sha256():
    first = auth.hash_auth_token("secret-token")
    assert first == auth.hash_auth_token("secret-token")
    assert first != auth.hash_auth_token("other-token")
    assert len(first) == 64


def test_no_store_marks_the_response_cache_free():
    app = Flask(__name__)
    with app.test_request_context("/"):
        response = app.response_class("ok")
        assert auth.no_store(response) is response
    assert response.headers["Cache-Control"] == "no-store"


def test_auth_timestamps_and_expiry():
    now = auth.auth_now()
    assert auth.auth_expired(
        {"expires_at": auth.auth_timestamp(now - timedelta(seconds=1))}, now
    )
    assert not auth.auth_expired(
        {"expires_at": auth.auth_timestamp(now + timedelta(minutes=1))}, now
    )
    assert auth.auth_expired({"expires_at": "not-a-date"}, now)
    assert auth.auth_expired({"expires_at": ""}, now)
    assert auth.auth_expired({}, now)


def test_prune_auth_state_drops_expired_records():
    now = auth.auth_now()
    state = {
        "version": 1,
        "pairing_keys": [
            {"id": "keep", "expires_at": future_stamp()},
            {"id": "drop", "expires_at": past_stamp()},
        ],
        "sessions": [
            {"id": "skeep", "expires_at": future_stamp()},
            {"id": "sdrop", "expires_at": past_stamp()},
        ],
    }

    auth.prune_auth_state(state, now)

    assert [item["id"] for item in state["pairing_keys"]] == ["keep"]
    assert [item["id"] for item in state["sessions"]] == ["skeep"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("abcd-efgh-jklm", "ABCDEFGHJKLM"),
        ("  ab cd ef gh jk lm  ", "ABCDEFGHJKLM"),
        (None, ""),
        ("", ""),
        ("short", ""),
        ("toolongkeyvalue", ""),
        ("ABCD-EFGH-JKLM!", "ABCDEFGHJKLM"),
        ("ABCD-EFGH-JKL!", ""),
    ],
)
def test_normalize_pairing_key(raw, expected):
    assert auth.normalize_pairing_key(raw) == expected


def test_format_pairing_key_groups_in_fours():
    assert auth.format_pairing_key("ABCDEFGHJKLM") == "ABCD-EFGH-JKLM"
    assert auth.format_pairing_key("") == ""


def test_generate_pairing_key_stores_only_the_hash_and_returns_the_formatted_key():
    record = auth.generate_pairing_key("  My Phone  ")

    normalized = auth.normalize_pairing_key(record["key"])
    assert len(normalized) == auth.AUTH_KEY_LENGTH
    assert record["key"] == auth.format_pairing_key(normalized)
    assert record["ttl_minutes"] == auth.AUTH_PAIRING_TTL_MINUTES

    state = auth.load_auth_state()
    assert len(state["pairing_keys"]) == 1
    stored = state["pairing_keys"][0]
    assert stored["id"] == record["id"]
    assert stored["label"] == "My Phone"
    assert stored["hash"] == auth.hash_auth_token(normalized)
    assert stored["hash"] != normalized
    assert record["key"] not in auth.AUTH_FILE.read_text(encoding="utf-8")


def test_generate_pairing_key_truncates_a_long_label():
    record = auth.generate_pairing_key("x" * 100)
    state = auth.load_auth_state()
    stored = next(item for item in state["pairing_keys"] if item["id"] == record["id"])
    assert len(stored["label"]) == 60


def test_generate_pairing_key_retries_until_the_hash_is_unique(monkeypatch):
    now = auth.auth_now()
    state = auth.load_auth_state()
    state["pairing_keys"].append(
        {"id": "old", "hash": "colliding-digest", "expires_at": future_stamp()}
    )
    auth.save_auth_state(state)
    real_hash = auth.hash_auth_token
    calls = []

    def fake_hash(value):
        calls.append(value)
        if len(calls) == 1:
            return "colliding-digest"
        return real_hash(value)

    monkeypatch.setattr(auth, "hash_auth_token", fake_hash)
    record = auth.generate_pairing_key("dup")

    assert len(calls) == 2
    state = auth.load_auth_state()
    hashes = [item["hash"] for item in state["pairing_keys"]]
    assert hashes.count(record["id"] and "colliding-digest") == 1
    assert auth.hash_auth_token(auth.normalize_pairing_key(record["key"])) in hashes
    assert now <= auth.auth_now()


def test_consume_pairing_key_is_single_use():
    record = auth.generate_pairing_key("once")

    assert auth.consume_pairing_key(record["key"]) is True
    assert auth.consume_pairing_key(record["key"]) is False
    assert auth.load_auth_state()["pairing_keys"] == []


def test_consume_pairing_key_rejects_short_or_unknown_keys():
    auth.generate_pairing_key("known")
    assert auth.consume_pairing_key("") is False
    assert auth.consume_pairing_key(None) is False
    assert auth.consume_pairing_key("ABCD-EFGH-JKLM") is False
    assert len(auth.load_auth_state()["pairing_keys"]) == 1


def test_consume_pairing_key_rejects_expired_keys_and_prunes_them():
    record = auth.generate_pairing_key("expired")
    state = auth.load_auth_state()
    state["pairing_keys"][0]["expires_at"] = past_stamp()
    auth.save_auth_state(state)

    assert auth.consume_pairing_key(record["key"]) is False
    assert auth.load_auth_state()["pairing_keys"] == []


def test_consume_pairing_key_leaves_other_keys_in_place():
    first = auth.generate_pairing_key("first")
    second = auth.generate_pairing_key("second")

    assert auth.consume_pairing_key(first["key"]) is True
    remaining = auth.load_auth_state()["pairing_keys"]
    assert [item["id"] for item in remaining] == [second["id"]]
    assert auth.consume_pairing_key(second["key"]) is True


def test_pairing_attempt_limit_and_clear(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_PAIRING_MAX_FAILURES", 3)
    assert auth.pairing_attempt_allowed("1.2.3.4") is True
    for _ in range(3):
        assert auth.record_pairing_attempt("1.2.3.4") is True
    assert auth.pairing_attempt_allowed("1.2.3.4") is False
    assert auth.record_pairing_attempt("1.2.3.4") is False

    auth.clear_pairing_failures("1.2.3.4")
    assert auth.pairing_attempt_allowed("1.2.3.4") is True
    auth.clear_pairing_failures("missing-ip")


def test_pairing_attempts_age_out_of_the_window(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_PAIRING_MAX_FAILURES", 1)
    now = [1000.0]
    monkeypatch.setattr(auth.time, "time", lambda: now[0])

    assert auth.record_pairing_attempt("9.9.9.9") is True
    assert auth.pairing_attempt_allowed("9.9.9.9") is False
    now[0] += auth.AUTH_PAIRING_FAILURE_WINDOW + 1
    assert auth.pairing_attempt_allowed("9.9.9.9") is True


def test_recent_pairing_stamps_removes_empty_clients(monkeypatch):
    auth.AUTH_PAIRING_FAILURES["1.1.1.1"] = [1.0]
    monkeypatch.setattr(auth.time, "time", lambda: 10_000.0)
    with auth.AUTH_LOCK:
        assert auth._recent_pairing_stamps("1.1.1.1", 10_000.0) == []
        assert "1.1.1.1" not in auth.AUTH_PAIRING_FAILURES


def test_pairing_limit_denies_new_clients_when_the_table_is_full(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_PAIRING_FAILURE_LIMIT", 2)
    now = auth.time.time()
    auth.AUTH_PAIRING_FAILURES["existing"] = [now]

    assert auth.pairing_attempt_allowed("existing") is True
    assert auth.pairing_attempt_allowed("new-client") is True
    auth.AUTH_PAIRING_FAILURES["second"] = [now]
    assert auth.pairing_attempt_allowed("new-client") is False
    assert auth.record_pairing_attempt("new-client") is False
    assert auth.pairing_attempt_allowed("existing") is True


def test_record_pairing_failure_ignores_new_clients_when_full(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_PAIRING_FAILURE_LIMIT", 1)
    auth.AUTH_PAIRING_FAILURES["existing"] = [auth.time.time()]

    auth.record_pairing_failure("new-client")
    auth.record_pairing_failure("existing")

    assert "new-client" not in auth.AUTH_PAIRING_FAILURES
    assert len(auth.AUTH_PAIRING_FAILURES["existing"]) == 2


def test_create_session_stores_a_hash_and_defaults(monkeypatch):
    token = auth.create_auth_session("", "agent" * 100, "ip" * 100)

    state = auth.load_auth_state()
    assert len(state["sessions"]) == 1
    record = state["sessions"][0]
    assert record["token_hash"] == auth.hash_auth_token(token)
    assert token not in auth.AUTH_FILE.read_text(encoding="utf-8")
    assert record["label"] == "Connected device"
    assert len(record["user_agent"]) == 200
    assert len(record["ip"]) == 80
    assert record["last_seen_at"] == record["created_at"]


def test_create_session_truncates_label():
    auth.create_auth_session("L" * 100)
    record = auth.load_auth_state()["sessions"][0]
    assert len(record["label"]) == 60


def _request_context(app, cookie_header: str = ""):
    headers = {"Cookie": cookie_header} if cookie_header else {}
    return app.test_request_context("/", headers=headers)


def test_auth_session_tokens_reads_every_cookie_name():
    app = Flask(__name__)
    with _request_context(
        app, "ai-web-session=one; ai-web-session-http=two; other=three"
    ):
        assert auth.auth_session_tokens() == ["one", "two"]


def test_current_auth_session_returns_none_without_cookies():
    token = auth.create_auth_session("phone")
    app = Flask(__name__)
    with _request_context(app):
        assert auth.current_auth_session() is None
    with _request_context(app, f"ai-web-session={token}"):
        session = auth.current_auth_session()
    assert session is not None
    assert session["label"] == "phone"


def test_current_auth_session_accepts_the_http_cookie_name():
    token = auth.create_auth_session("phone")
    app = Flask(__name__)
    with _request_context(app, f"ai-web-session-http={token}"):
        assert auth.current_auth_session()["label"] == "phone"


def test_current_auth_session_ignores_unknown_and_expired_sessions():
    token = auth.create_auth_session("phone")
    state = auth.load_auth_state()
    state["sessions"][0]["expires_at"] = past_stamp()
    auth.save_auth_state(state)
    app = Flask(__name__)
    with _request_context(app, f"ai-web-session={token}"):
        assert auth.current_auth_session() is None
    with _request_context(app, "ai-web-session=not-a-real-token"):
        assert auth.current_auth_session() is None


def test_current_auth_session_updates_a_stale_last_seen(monkeypatch):
    token = auth.create_auth_session("phone")
    state = auth.load_auth_state()
    stale = auth.auth_timestamp(auth.auth_now() - timedelta(hours=1))
    state["sessions"][0]["last_seen_at"] = stale
    auth.save_auth_state(state)
    app = Flask(__name__)

    with _request_context(app, f"ai-web-session={token}"):
        session = auth.current_auth_session()

    assert session["last_seen_at"] != stale
    updated = auth.load_auth_state()["sessions"][0]["last_seen_at"]
    assert updated != stale
    assert updated == session["last_seen_at"]


def test_current_auth_session_does_not_write_when_recently_seen(monkeypatch):
    token = auth.create_auth_session("phone")

    def fail_save(_state):
        raise AssertionError("save_auth_state should not run for a fresh session")

    monkeypatch.setattr(auth, "save_auth_state", fail_save)
    app = Flask(__name__)
    with _request_context(app, f"ai-web-session={token}"):
        assert auth.current_auth_session()["label"] == "phone"


def test_current_auth_session_tolerates_bad_last_seen(monkeypatch):
    token = auth.create_auth_session("phone")
    state = auth.load_auth_state()
    state["sessions"][0]["last_seen_at"] = "garbage"
    auth.save_auth_state(state)
    app = Flask(__name__)
    with _request_context(app, f"ai-web-session={token}"):
        assert auth.current_auth_session() is not None
    assert auth.load_auth_state()["sessions"][0]["last_seen_at"] != "garbage"


def test_current_auth_session_tries_later_cookies():
    auth.create_auth_session("first")
    second = auth.create_auth_session("second")
    app = Flask(__name__)
    header = f"ai-web-session-http={second}; ai-web-session=unknown-token"
    with _request_context(app, header):
        session = auth.current_auth_session()
    assert session["label"] == "second"


def test_revoke_auth_session_reports_found_and_missing():
    auth.create_auth_session("one")
    auth.create_auth_session("two")
    session_id = auth.load_auth_state()["sessions"][0]["id"]

    assert auth.revoke_auth_session(session_id) is True
    assert auth.revoke_auth_session(session_id) is False
    assert len(auth.load_auth_state()["sessions"]) == 1


def test_revoke_all_auth_sessions_counts_removed_sessions():
    auth.create_auth_session("one")
    auth.create_auth_session("two")

    assert auth.revoke_all_auth_sessions() == 2
    assert auth.load_auth_state()["sessions"] == []
    assert auth.revoke_all_auth_sessions() == 0


def test_active_auth_session_count_prunes_expired_sessions():
    auth.create_auth_session("live")
    auth.create_auth_session("dead")
    state = auth.load_auth_state()
    state["sessions"][1]["expires_at"] = past_stamp()
    auth.save_auth_state(state)

    assert auth.active_auth_session_count() == 1
    assert len(auth.load_auth_state()["sessions"]) == 1


def test_bootstrap_pairing_key_creates_a_key_only_when_needed(monkeypatch):
    monkeypatch.setattr(auth, "AUTH_ENABLED", False)
    assert auth.bootstrap_pairing_key() is None

    monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    record = auth.bootstrap_pairing_key()
    assert record is not None
    assert auth.load_auth_state()["pairing_keys"][0]["label"] == "server"

    auth.create_auth_session("paired")
    assert auth.bootstrap_pairing_key() is None


def test_print_pairing_banner_writes_only_when_given_a_record(capsys):
    auth.print_pairing_banner(None)
    assert capsys.readouterr().out == ""

    auth.print_pairing_banner(
        {"key": "ABCD-EFGH-JKLM", "expires_at": "2030-01-01T00:00:00+07:00"}
    )
    out = capsys.readouterr().out
    assert "ABCD-EFGH-JKLM" in out
    assert "2030-01-01T00:00:00+07:00" in out
