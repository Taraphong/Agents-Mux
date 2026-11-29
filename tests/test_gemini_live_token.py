"""The Live token route resolves Automatic from the catalog, not a stale setting.

The browser sends an empty ``model`` when the picker shows Automatic. The route
used to fall back to the persisted ``gemini_live_model`` even then, so a stale
saved id was reused instead of the model the catalog actually offers.
"""

from flask import Flask

import routes.index as index_routes


def make_client(monkeypatch, settings, live_default):
    app = Flask(__name__)
    app.register_blueprint(index_routes.index_bp)
    monkeypatch.setattr(index_routes, "load_settings", lambda: settings)
    monkeypatch.setattr(
        index_routes, "get_api_key", lambda provider, settings=None: "gemini-key"
    )
    monkeypatch.setattr(
        index_routes,
        "gemini_capabilities",
        lambda settings, language="en", force=False: {
            "live_default": live_default,
            "groups": {"live": {"models": [live_default]}},
        },
    )

    class FakeResponse:
        def json(self):
            return {"name": "authTokens/test-token"}

    def fake_post(path, settings, key, payload, timeout):
        return FakeResponse()

    monkeypatch.setattr(index_routes, "gemini_post", fake_post)
    return app.test_client()


def test_an_empty_model_uses_the_discovered_default(monkeypatch):
    settings = {"gemini_live_model": "gemini-stale-live", "api_keys": {"gemini": "k"}}
    client = make_client(monkeypatch, settings, "gemini-2.5-flash-live")

    body = client.post("/api/gemini/live-token", json={"model": ""}).get_json()

    assert body["model"] == "gemini-2.5-flash-live"


def test_an_omitted_model_keeps_the_saved_choice(monkeypatch):
    settings = {"gemini_live_model": "gemini-saved-live", "api_keys": {"gemini": "k"}}
    client = make_client(monkeypatch, settings, "gemini-2.5-flash-live")

    body = client.post("/api/gemini/live-token", json={}).get_json()

    assert body["model"] == "gemini-saved-live"


def test_a_submitted_model_wins(monkeypatch):
    settings = {"gemini_live_model": "gemini-saved-live", "api_keys": {"gemini": "k"}}
    client = make_client(monkeypatch, settings, "gemini-2.5-flash-live")

    body = client.post(
        "/api/gemini/live-token", json={"model": "gemini-2.0-flash-live"}
    ).get_json()

    assert body["model"] == "gemini-2.0-flash-live"
