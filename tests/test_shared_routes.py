"""Response builders in routes.shared."""

import pytest
import requests
from flask import Flask

from core import log as core_log
from core.messages import status_message
from core.settings_update import SettingsUpdateError
from routes import shared


@pytest.fixture()
def app(tmp_path, monkeypatch):
    pylog = tmp_path / "app.log"
    monkeypatch.setattr(core_log, "LOG_FILE", pylog)
    return Flask(__name__)


def test_error_response_logs_redacted_detail_and_returns_generic_message(app):
    secret = "super-secret-query-value"
    with app.test_request_context("/"):
        response, status = shared.error_response(
            "en",
            "server_busy",
            exc=RuntimeError(
                f"failed calling https://example.test/v1?api_key={secret}"
            ),
            message="build failed",
            event="test.shared.error",
            extra="field",
        )

    assert status == 500
    assert response.get_json() == {"error": status_message("en", "server_busy")}
    entry = next(
        item for item in core_log.APP_LOGS if item.get("event") == "test.shared.error"
    )
    assert entry["message"] == "build failed"
    assert entry["details"]["extra"] == "field"
    assert secret not in entry["details"]["error"]
    assert "api_key=••••••••" in entry["details"]["error"]


def test_error_response_supports_body_fields_and_status(app):
    with app.test_request_context("/"):
        response, status = shared.error_response(
            "th",
            "pairing_required",
            status=401,
            message="unauthorized",
            body={"ok": False},
        )
    assert status == 401
    assert response.get_json() == {
        "ok": False,
        "error": status_message("th", "pairing_required"),
    }


def test_error_response_without_exception_or_details_skips_the_log(app):
    before = len(core_log.APP_LOGS)
    with app.test_request_context("/"):
        response, status = shared.error_response(
            "en", "server_busy", message="not logged"
        )
    assert status == 500
    assert len(core_log.APP_LOGS) == before
    assert response.get_json() == {"error": status_message("en", "server_busy")}


def test_error_response_truncates_long_exception_detail(app):
    with app.test_request_context("/"):
        shared.error_response(
            "en",
            "server_busy",
            exc=RuntimeError("x" * 500),
            message="too long",
            event="test.shared.long",
        )
    entry = next(
        item for item in core_log.APP_LOGS if item.get("event") == "test.shared.long"
    )
    assert len(entry["details"]["error"]) == 300


def test_models_response_returns_api_models_and_remembers_names(app, monkeypatch):
    remembered = []
    monkeypatch.setattr(
        shared,
        "list_models",
        lambda provider, settings: [{"id": "m1", "name": "Model One"}],
    )
    monkeypatch.setattr(
        shared,
        "remember_model_names",
        lambda provider, names: remembered.append((provider, names)),
    )
    with app.test_request_context("/"):
        response = shared.models_response("openai", {})

    assert response.get_json() == {
        "provider": "openai",
        "models": [{"id": "m1", "name": "Model One"}],
        "source": "api",
    }
    assert remembered == [("openai", ["m1"])]


@pytest.mark.parametrize(
    "error",
    [
        requests.RequestException("network down"),
        RuntimeError("bad response"),
        KeyError("missing"),
        TypeError("wrong type"),
    ],
)
def test_models_response_falls_back_on_failures(app, monkeypatch, error):
    def fail(_provider, _settings):
        raise error

    monkeypatch.setattr(shared, "list_models", fail)
    with app.test_request_context("/"):
        response, status = shared.models_response("openai", {})

    assert status == 502
    body = response.get_json()
    assert body["source"] == "fallback"
    assert body["error"] == status_message("en", "models_fallback")
    assert body["models"] == [
        {"id": name, "name": name} for name in shared.FALLBACK_MODELS["openai"]
    ]


def _settings_update_patches(monkeypatch, settings, *, discord=False):
    calls = {"save": [], "mcp": [], "stop": 0, "start": 0, "reload": 0}

    class FakeManager:
        def settings_changed(self, current):
            calls["mcp"].append(current)

    monkeypatch.setattr(shared, "load_settings", lambda: dict(settings))
    monkeypatch.setattr(
        shared, "save_settings", lambda data: calls["save"].append(data)
    )
    monkeypatch.setattr(shared, "mcp_manager", FakeManager())
    monkeypatch.setattr(shared, "STATUS_CACHE", {"openai": {"models": ["x"]}})
    monkeypatch.setattr(shared, "key_is_configured", lambda provider, _current: True)
    monkeypatch.setattr(
        shared,
        "reload_discord_settings",
        lambda: calls.__setitem__("reload", calls["reload"] + 1) or None,
    )
    monkeypatch.setattr(
        shared,
        "start_discord_bot",
        lambda: calls.__setitem__("start", calls["start"] + 1),
    )
    monkeypatch.setattr(
        shared, "stop_discord_bot", lambda: calls.__setitem__("stop", calls["stop"] + 1)
    )
    return calls


def test_apply_settings_update_saves_and_stops_discord(app, monkeypatch):
    current = {"provider": "openai", "discord_enabled": False}
    calls = _settings_update_patches(monkeypatch, current)
    monkeypatch.setattr(
        shared,
        "apply_settings_payload",
        lambda loaded, body: {**loaded, "agent_name": body.get("agent_name", "AI")},
    )

    with app.test_request_context(
        "/api/settings", method="PUT", json={"agent_name": "Nova"}
    ):
        response = shared.apply_settings_update()

    assert response.status_code == 200
    assert response.get_json() == {
        "ok": True,
        "provider": "openai",
        "has_api_key": True,
    }
    assert calls["save"] == [
        {"provider": "openai", "discord_enabled": False, "agent_name": "Nova"}
    ]
    assert calls["mcp"] == calls["save"]
    assert calls["stop"] == 1
    assert calls["start"] == 0
    assert shared.STATUS_CACHE == {}


def test_apply_settings_update_restarts_discord_when_enabled(app, monkeypatch):
    current = {"provider": "openai", "discord_enabled": True}
    calls = _settings_update_patches(monkeypatch, current)
    monkeypatch.setattr(
        shared, "apply_settings_payload", lambda loaded, _body: dict(loaded)
    )

    with app.test_request_context("/api/settings", method="PUT", json={}):
        response = shared.apply_settings_update()

    assert response.status_code == 200
    assert calls["reload"] == 1
    assert calls["start"] == 1
    assert calls["stop"] == 0


def test_apply_settings_update_reports_validation_errors(app, monkeypatch):
    secret = "sk-do-not-leak"
    calls = _settings_update_patches(monkeypatch, {"provider": "openai"})

    def reject(_loaded, _body):
        raise SettingsUpdateError("connector_invalid", f"bad input {secret}")

    monkeypatch.setattr(shared, "apply_settings_payload", reject)

    with app.test_request_context("/api/settings", method="PUT", json={}):
        response, status = shared.apply_settings_update()

    assert status == 400
    assert response.get_json() == {"error": status_message("en", "connector_invalid")}
    assert secret not in response.get_data(as_text=True)
    assert calls["save"] == []


def test_apply_settings_update_formats_error_details(app, monkeypatch):
    _settings_update_patches(monkeypatch, {"provider": "openai"})

    def reject(_loaded, _body):
        raise SettingsUpdateError("update_target_invalid", "bad target", field="branch")

    monkeypatch.setattr(shared, "apply_settings_payload", reject)
    with app.test_request_context("/api/settings", method="PUT", json={}):
        response, status = shared.apply_settings_update()
    assert status == 400
    assert response.get_json() == {
        "error": status_message("en", "update_target_invalid", field="branch")
    }


def test_apply_settings_update_handles_a_missing_body(app, monkeypatch):
    calls = _settings_update_patches(monkeypatch, {"provider": "gemini"})
    seen = []

    def capture(loaded, body):
        seen.append((loaded, body))
        return dict(loaded)

    monkeypatch.setattr(shared, "apply_settings_payload", capture)
    with app.test_request_context("/api/settings", method="PUT"):
        response = shared.apply_settings_update()

    assert response.status_code == 200
    assert seen[0][1] == {}
    assert calls["save"]


class FakeGeminiResponse:
    def __init__(self, payload=None, *, bad_json=False, text=""):
        self.payload = payload
        self.bad_json = bad_json
        self.text = text

    def json(self):
        if self.bad_json:
            raise ValueError("not json")
        return self.payload


def test_gemini_error_detail_handles_empty_responses():
    assert shared.gemini_error_detail(None, "") == "unknown error"


def test_gemini_error_detail_reads_dict_errors():
    assert (
        shared.gemini_error_detail(
            FakeGeminiResponse({"error": {"message": "quota exceeded"}}), ""
        )
        == "quota exceeded"
    )
    assert (
        shared.gemini_error_detail(FakeGeminiResponse({"error": "bad key"}), "")
        == "bad key"
    )
    assert (
        shared.gemini_error_detail(FakeGeminiResponse({"message": "plain message"}), "")
        == "plain message"
    )


def test_gemini_error_detail_falls_back_to_response_text():
    assert (
        shared.gemini_error_detail(
            FakeGeminiResponse(bad_json=True, text="raw text"), ""
        )
        == "raw text"
    )
    assert (
        shared.gemini_error_detail(
            FakeGeminiResponse({"error": {"message": ""}}, text="fallback text"), ""
        )
        == "fallback text"
    )


def test_gemini_error_detail_redacts_the_api_key_before_truncating():
    key = "AIzaTESTKEY1234567890"
    detail = f"request failed for {key} " + "x" * 500
    result = shared.gemini_error_detail(
        FakeGeminiResponse({"error": {"message": detail}}), key
    )
    assert key not in result
    assert len(result) <= 400


def test_gemini_error_detail_with_blank_text_returns_unknown():
    assert (
        shared.gemini_error_detail(FakeGeminiResponse({}, text=""), "")
        == "unknown error"
    )


def test_gemini_agent_answer_collects_only_model_output():
    assert shared.gemini_agent_answer(None) == ""
    assert shared.gemini_agent_answer("not a list") == ""
    steps = [
        "not-a-dict",
        {"type": "thought", "content": "hidden"},
        {"type": "tool_call", "content": [{"text": "tool"}]},
        {"type": "model_output", "content": "first "},
        {
            "type": "model_output",
            "content": [
                {"text": "second "},
                {"text": 5},
                "ignored",
                {"other": "x"},
            ],
        },
        {"type": "model_output", "content": {"not": "a string"}},
    ]
    assert shared.gemini_agent_answer(steps) == "first second "
