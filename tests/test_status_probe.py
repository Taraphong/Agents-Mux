"""The read-only /api/status probe refuses a model the provider does not list.

A 200 from ``/models`` only proves the key works, so a typo or a retired id was
reported ready and then failed on the first chat request. The probe asks for
that check; the saved-model status stays lenient on purpose, because a dead
model must still be able to retry and fall back to the configured model.
"""

from flask import Flask

import core.providers
import routes.index as index_routes
from core.providers import provider_readiness
from routes.index import index_bp


def gemini_settings(model: str) -> dict:
    return {
        "provider": "gemini",
        "model": model,
        "base_url": "",
        "api_keys": {"gemini": "g" * 25},
    }


def patch_models(monkeypatch, ids, *, json_error=None):
    """Answer the key check's /models request with ``ids``."""
    core.providers.STATUS_CACHE.clear()

    class FakeResponse:
        status_code = 200
        ok = True

        def json(self):
            if json_error:
                raise json_error
            return {
                "models": [
                    {
                        "name": f"models/{model_id}",
                        "supportedGenerationMethods": ["generateContent"],
                    }
                    for model_id in ids
                ]
            }

    monkeypatch.setattr(
        core.providers.requests, "get", lambda url, **kwargs: FakeResponse()
    )


def test_a_probed_model_the_provider_lists_is_ready(monkeypatch):
    patch_models(monkeypatch, ["gemini-2.5-flash", "gemini-3.5-flash-lite"])

    result = provider_readiness(
        gemini_settings("gemini-2.5-flash"), "en", verify_model=True
    )

    assert result["ready"] is True
    assert result["reason"] == ""


def test_a_probed_model_the_provider_does_not_list_is_not_ready(monkeypatch):
    patch_models(monkeypatch, ["gemini-2.5-flash"])

    result = provider_readiness(
        gemini_settings("gemini-made-up"), "en", verify_model=True
    )

    assert result["ready"] is False
    assert "gemini-made-up" in result["reason"]
    assert "not in" in result["reason"]


def test_the_probe_reason_speaks_the_requested_language(monkeypatch):
    patch_models(monkeypatch, ["gemini-2.5-flash"])

    result = provider_readiness(
        gemini_settings("gemini-made-up"), "th", verify_model=True
    )

    assert result["ready"] is False
    assert "gemini-made-up" in result["reason"]


def test_the_saved_model_status_stays_lenient(monkeypatch):
    # Send must stay usable: the chat retry and its fallback need a chance to
    # answer even when the saved model is missing from the listing.
    patch_models(monkeypatch, ["gemini-2.5-flash"])

    result = provider_readiness(gemini_settings("gemini-made-up"), "en")

    assert result["ready"] is True


def test_a_cached_status_never_answers_a_verified_probe(monkeypatch):
    patch_models(monkeypatch, ["gemini-2.5-flash"])

    assert provider_readiness(gemini_settings("gemini-made-up"), "en")["ready"] is True
    assert (
        provider_readiness(gemini_settings("gemini-made-up"), "en", verify_model=True)[
            "ready"
        ]
        is False
    )


def test_the_probe_reads_an_openai_compatible_model_list(monkeypatch):
    core.providers.STATUS_CACHE.clear()

    class FakeResponse:
        status_code = 200
        ok = True

        def json(self):
            return {"data": [{"id": "gpt-4.1-mini"}]}

    monkeypatch.setattr(
        core.providers.requests, "get", lambda url, **kwargs: FakeResponse()
    )
    settings = {
        "provider": "openai",
        "model": "gpt-4.1-mini",
        "base_url": "",
        "api_keys": {"openai": "sk-" + "x" * 24},
    }

    assert provider_readiness(settings, "en", verify_model=True)["ready"] is True
    settings["model"] = "gpt-made-up"
    assert provider_readiness(settings, "en", verify_model=True)["ready"] is False


def test_an_unreadable_model_list_keeps_the_key_result(monkeypatch):
    patch_models(monkeypatch, [], json_error=ValueError("not json"))

    result = provider_readiness(
        gemini_settings("gemini-anything"), "en", verify_model=True
    )

    assert result["ready"] is True


def test_the_status_route_probes_without_touching_saved_settings(monkeypatch):
    seen = []
    monkeypatch.setattr(
        index_routes,
        "load_settings",
        lambda: {"provider": "gemini", "model": "saved-model"},
    )
    monkeypatch.setattr(
        index_routes,
        "provider_readiness",
        lambda settings, language, verify_model=False: (
            seen.append(
                (
                    settings.get("provider"),
                    settings.get("model"),
                    language,
                    verify_model,
                )
            )
            or {
                "ready": True,
                "provider": settings.get("provider"),
                "model": settings.get("model"),
            }
        ),
    )
    app = Flask(__name__)
    app.register_blueprint(index_bp)
    client = app.test_client()

    body = client.get(
        "/api/status?provider=gemini&model=probed-model&lang=en"
    ).get_json()

    assert body["provider"] == "gemini"
    assert body["model"] == "probed-model"
    # The probe target and the verification flag reach the check; the route
    # itself only reads settings, so nothing is saved.
    assert seen == [("gemini", "probed-model", "en", True)]


def test_the_status_route_does_not_verify_the_saved_model(monkeypatch):
    seen = []
    monkeypatch.setattr(
        index_routes,
        "load_settings",
        lambda: {"provider": "gemini", "model": "saved-model"},
    )
    monkeypatch.setattr(
        index_routes,
        "provider_readiness",
        lambda settings, language, verify_model=False: (
            seen.append(verify_model) or {"ready": True}
        ),
    )
    app = Flask(__name__)
    app.register_blueprint(index_bp)

    app.test_client().get("/api/status?lang=en")

    assert seen == [False]
