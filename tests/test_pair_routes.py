"""The pairing page and device-auth API in routes.pair."""

import json

import pytest
from flask import Flask

from core import auth
from core.config import TEMPLATES_ROOT
from core.messages import status_message


@pytest.fixture()
def pair_client(tmp_path, monkeypatch):
    """A Flask client with the pair blueprint and an isolated auth store."""
    import core.log
    from routes import pair as pair_routes

    monkeypatch.setattr(auth, "AUTH_FILE", tmp_path / "auth.json")
    monkeypatch.setattr(pair_routes, "AUTH_ENABLED", True)
    monkeypatch.setattr(core.log, "LOG_FILE", tmp_path / "app.log")
    auth.AUTH_PAIRING_FAILURES.clear()

    app = Flask(__name__, template_folder=str(TEMPLATES_ROOT))
    app.jinja_env.globals["asset_url"] = lambda page, name: (
        f"/templates/{page}/{name}?v=0"
    )
    app.register_blueprint(pair_routes.pair_bp)
    yield app.test_client()
    auth.AUTH_PAIRING_FAILURES.clear()


def set_cookie_headers(response) -> list[str]:
    return response.headers.getlist("Set-Cookie")


def login(client, token: str) -> None:
    client.set_cookie("ai-web-session", token)


def test_pair_page_renders_without_a_session(pair_client):
    response = pair_client.get("/pair")
    assert response.status_code == 200
    assert "Pairing Key" in response.get_data(as_text=True)


def test_pair_page_redirects_a_paired_device(pair_client):
    token = auth.create_auth_session("phone")
    login(pair_client, token)
    response = pair_client.get("/pair")
    assert response.status_code == 302
    assert response.headers["Location"] == "/"


def test_auth_status_reports_the_session_and_no_secret(pair_client):
    token = auth.create_auth_session("phone")
    response = pair_client.get("/api/auth/status")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.get_json()
    assert body["enabled"] is True
    assert body["authenticated"] is False
    assert body["session"] is None

    login(pair_client, token)
    response = pair_client.get("/api/auth/status")
    body = response.get_json()
    assert body["authenticated"] is True
    assert body["session"]["label"] == "phone"
    assert token not in response.get_data(as_text=True)


def test_auth_status_when_auth_is_disabled(pair_client, monkeypatch):
    from routes import pair as pair_routes

    monkeypatch.setattr(pair_routes, "AUTH_ENABLED", False)
    body = pair_client.get("/api/auth/status").get_json()
    assert body == {"enabled": False, "authenticated": True, "session": None}


def test_auth_pair_when_auth_is_disabled(pair_client, monkeypatch):
    from routes import pair as pair_routes

    monkeypatch.setattr(pair_routes, "AUTH_ENABLED", False)
    response = pair_client.post("/api/auth/pair", json={"key": "anything"})
    assert response.status_code == 200
    assert response.get_json() == {"ok": True, "redirect": "/"}
    assert auth.load_auth_state()["sessions"] == []


def test_auth_pair_rate_limits_before_checking_the_key(pair_client, monkeypatch):
    from routes import pair as pair_routes

    monkeypatch.setattr(pair_routes, "record_pairing_attempt", lambda _ip: False)
    response = pair_client.post("/api/auth/pair", json={"key": "ABCD-EFGH-JKLM"})
    assert response.status_code == 429
    assert response.get_json() == {
        "error": status_message("en", "pairing_rate_limited")
    }


def test_auth_pair_rejects_an_invalid_key(pair_client):
    response = pair_client.post("/api/auth/pair", json={"key": "BAD-KEY"})
    assert response.status_code == 401
    assert response.get_json() == {"error": status_message("en", "pairing_key_invalid")}
    assert auth.load_auth_state()["sessions"] == []


def test_auth_pair_issues_an_http_cookie_and_clears_the_secure_one(pair_client):
    record = auth.generate_pairing_key("bootstrap")

    response = pair_client.post(
        "/api/auth/pair",
        json={"key": record["key"], "label": "Phone"},
        headers={"User-Agent": "TestBrowser"},
        base_url="http://localhost",
    )

    assert response.status_code == 200
    assert response.get_json() == {"ok": True, "redirect": "/"}
    cookies = set_cookie_headers(response)
    issued = [line for line in cookies if line.startswith("ai-web-session-http=")]
    assert issued and "HttpOnly" in issued[0] and "SameSite=Lax" in issued[0]
    assert "Secure" not in issued[0]
    cleared = [line for line in cookies if line.startswith("ai-web-session=;")]
    assert cleared and "Secure" in cleared[0]

    sessions = auth.load_auth_state()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["label"] == "Phone"
    assert sessions[0]["user_agent"] == "TestBrowser"
    assert auth.load_auth_state()["pairing_keys"] == []


def test_auth_pair_over_https_uses_the_secure_cookie(pair_client):
    record = auth.generate_pairing_key("bootstrap")

    response = pair_client.post(
        "/api/auth/pair",
        json={"key": record["key"]},
        base_url="https://localhost",
    )

    assert response.status_code == 200
    cookies = set_cookie_headers(response)
    issued = [line for line in cookies if line.startswith("ai-web-session=")]
    assert issued and "HttpOnly" in issued[0] and "Secure" in issued[0]
    cleared = [line for line in cookies if line.startswith("ai-web-session-http=;")]
    assert cleared and "Secure" not in cleared[0]
    assert auth.load_auth_state()["sessions"][0]["label"] == "Connected device"


def test_auth_pair_clears_the_rate_limit_after_success(pair_client):
    record = auth.generate_pairing_key("bootstrap")
    pair_client.post("/api/auth/pair", json={"key": "wrong-key"})
    assert "127.0.0.1" in auth.AUTH_PAIRING_FAILURES

    response = pair_client.post("/api/auth/pair", json={"key": record["key"]})
    assert response.status_code == 200
    assert "127.0.0.1" not in auth.AUTH_PAIRING_FAILURES


def test_auth_pair_handles_a_missing_body(pair_client):
    response = pair_client.post("/api/auth/pair")
    assert response.status_code == 401


def test_auth_pair_uses_an_unknown_remote_addr(pair_client, monkeypatch):
    from routes import pair as pair_routes

    record = auth.generate_pairing_key("bootstrap")
    captured: list[str] = []
    monkeypatch.setattr(
        pair_routes, "record_pairing_attempt", lambda ip: captured.append(ip) or True
    )
    response = pair_client.post(
        "/api/auth/pair",
        json={"key": record["key"]},
        environ_overrides={"REMOTE_ADDR": None},
    )
    assert response.status_code == 200
    assert captured == ["unknown"]


def test_sessions_list_marks_current_and_online(pair_client, monkeypatch):
    token_one = auth.create_auth_session("one")
    auth.create_auth_session("two")
    sessions = auth.load_auth_state()["sessions"]
    online_id = sessions[1]["id"]

    from routes import pair as pair_routes

    monkeypatch.setattr(
        pair_routes.live, "online_sessions", lambda: frozenset({online_id})
    )
    login(pair_client, token_one)
    response = pair_client.get("/api/auth/sessions")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.get_json()
    assert body["auth_enabled"] is True
    items = {item["label"]: item for item in body["items"]}
    assert set(items) == {"one", "two"}
    assert items["one"]["current"] is True
    assert items["one"]["online"] is False
    assert items["two"]["current"] is False
    assert items["two"]["online"] is True
    serialized = json.dumps(body)
    assert "token" not in serialized
    assert token_one not in serialized


def test_sessions_list_works_without_a_current_session(pair_client):
    auth.create_auth_session("one")
    body = pair_client.get("/api/auth/sessions").get_json()
    assert body["items"][0]["current"] is False


def test_create_pairing_key_requires_auth_enabled(pair_client, monkeypatch):
    from routes import pair as pair_routes

    monkeypatch.setattr(pair_routes, "AUTH_ENABLED", False)
    response = pair_client.post("/api/auth/pairing-keys", json={"label": "x"})
    assert response.status_code == 400
    assert response.get_json() == {"error": status_message("en", "auth_disabled")}


def test_create_pairing_key_returns_a_usable_key(pair_client):
    response = pair_client.post("/api/auth/pairing-keys", json={"label": "Laptop"})
    assert response.status_code == 201
    body = response.get_json()
    assert body["ok"] is True
    assert body["key"]
    stored = auth.load_auth_state()["pairing_keys"]
    assert stored[0]["label"] == "Laptop"
    assert stored[0]["hash"] == auth.hash_auth_token(
        auth.normalize_pairing_key(body["key"])
    )


def test_create_pairing_key_handles_a_missing_body(pair_client):
    response = pair_client.post("/api/auth/pairing-keys")
    assert response.status_code == 201
    assert auth.load_auth_state()["pairing_keys"][0]["label"] == ""


def test_logout_revokes_the_cookie_session_and_clears_cookies(pair_client):
    token = auth.create_auth_session("phone")

    login(pair_client, token)
    response = pair_client.post("/api/auth/logout")

    assert response.status_code == 200
    assert response.get_json() == {"ok": True, "redirect": "/pair"}
    assert auth.load_auth_state()["sessions"] == []
    cookies = set_cookie_headers(response)
    assert any(line.startswith("ai-web-session=;") for line in cookies)
    assert any(line.startswith("ai-web-session-http=;") for line in cookies)


def test_logout_without_cookies_keeps_sessions(pair_client):
    auth.create_auth_session("phone")
    response = pair_client.post("/api/auth/logout")
    assert response.status_code == 200
    assert len(auth.load_auth_state()["sessions"]) == 1


def test_logout_with_an_unknown_cookie_does_not_write(pair_client, monkeypatch):
    auth.create_auth_session("phone")
    calls = []
    real_save = auth.save_auth_state
    monkeypatch.setattr(
        auth, "save_auth_state", lambda state: calls.append(state) or real_save(state)
    )
    login(pair_client, "unknown")
    response = pair_client.post("/api/auth/logout")
    assert response.status_code == 200
    assert calls == []


def test_revoke_session_reports_missing_devices(pair_client):
    auth.create_auth_session("phone")
    session_id = auth.load_auth_state()["sessions"][0]["id"]

    response = pair_client.delete(f"/api/auth/sessions/{session_id}")
    assert response.status_code == 200
    assert response.get_json() == {"ok": True}

    response = pair_client.delete(f"/api/auth/sessions/{session_id}")
    assert response.status_code == 404
    assert response.get_json() == {"error": status_message("en", "device_not_found")}


def test_clear_session_cookies_matches_each_cookie_flag(pair_client):
    from routes.pair import clear_session_cookies

    app = pair_client.application
    with app.test_request_context("/"):
        response = app.response_class("ok")
        clear_session_cookies(response)

    cookies = set_cookie_headers(response)
    secure_line = next(line for line in cookies if line.startswith("ai-web-session=;"))
    http_line = next(
        line for line in cookies if line.startswith("ai-web-session-http=;")
    )
    assert "Secure" in secure_line
    assert "Secure" not in http_line
