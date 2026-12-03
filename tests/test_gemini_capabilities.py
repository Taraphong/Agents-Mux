"""Gemini capability probe: ready means a real call answered.

ListModels advertises models the API then refuses (``aqa`` lists
``generateAnswer`` while that route answers 404), so a catalog entry alone must
never mark a model available. The probe also keeps inconclusive answers (rate
limit, timeout, network) apart from a refusal instead of dropping those models.
"""

import pytest

import core.providers
from core.providers import (
    GEMINI_PROBE_READY,
    GEMINI_PROBE_UNAVAILABLE,
    GEMINI_PROBE_UNVERIFIED,
    gemini_capabilities,
    gemini_probe_group,
)

SETTINGS = {"provider": "gemini", "api_keys": {"gemini": "g" * 20}}


@pytest.fixture(autouse=True)
def clear_capability_cache():
    core.providers.GEMINI_CAPABILITY_CACHE.clear()
    yield
    core.providers.GEMINI_CAPABILITY_CACHE.clear()


def catalog():
    return [
        {
            "name": "models/gemini-2.5-flash",
            "supportedGenerationMethods": ["generateContent"],
        },
        {"name": "models/aqa", "supportedGenerationMethods": ["generateAnswer"]},
        {
            "name": "models/gemini-embedding-001",
            "supportedGenerationMethods": ["embedContent"],
        },
        {"name": "models/lyria-3.5", "supportedGenerationMethods": ["generateContent"]},
    ]


@pytest.fixture()
def probed(monkeypatch):
    """Serve the catalog above and let a test decide each probe's answer."""
    answers = {}

    def fake_probe(name, group, methods, settings, key):
        return answers.get(name, GEMINI_PROBE_READY)

    monkeypatch.setattr(
        core.providers, "gemini_model_metadata", lambda settings: catalog()
    )
    monkeypatch.setattr(
        core.providers,
        "gemini_agent_presets",
        lambda settings: (["antigravity"], False),
    )
    monkeypatch.setattr(core.providers, "gemini_probe_model", fake_probe)
    monkeypatch.setattr(
        core.providers, "gemini_live_probe", lambda settings, key: GEMINI_PROBE_READY
    )
    return answers


def test_model_with_a_failing_call_is_not_listed_as_ready(probed):
    probed["aqa"] = GEMINI_PROBE_UNAVAILABLE

    report = gemini_capabilities(SETTINGS, "en", force=True)

    other = report["groups"]["other"]
    assert "aqa" not in other["models"]
    assert other["models"] == ["gemini-embedding-001", "lyria-3.5"]
    assert other["count"] == 2
    # The catalog still advertised three models; the report keeps that apart.
    assert other["catalog_count"] == 3
    assert other["unverified"] == []


def test_inconclusive_models_are_reported_separately_not_dropped(probed):
    probed["aqa"] = GEMINI_PROBE_UNVERIFIED

    report = gemini_capabilities(SETTINGS, "en", force=True)

    other = report["groups"]["other"]
    assert "aqa" not in other["models"]
    assert other["unverified"] == ["aqa"]
    assert other["unverified_count"] == 1
    # The rest still answered, so the group stays usable.
    assert other["ready"] is True


def test_group_with_only_inconclusive_models_is_not_ready(probed):
    for name in ("gemini-2.5-flash", "lyria-3.5"):
        probed[name] = GEMINI_PROBE_UNVERIFIED

    report = gemini_capabilities(SETTINGS, "en", force=True)

    multimodal = report["groups"]["multimodal"]
    assert multimodal["ready"] is False
    assert multimodal["models"] == []
    # lyria is a media model, so it is not text-probed here.
    assert multimodal["unverified"] == ["gemini-2.5-flash"]


def test_group_is_unavailable_when_every_call_is_refused(probed):
    for name in ("gemini-2.5-flash", "gemini-embedding-001", "lyria-3.5", "aqa"):
        probed[name] = GEMINI_PROBE_UNAVAILABLE

    report = gemini_capabilities(SETTINGS, "en", force=True)

    assert report["ready"] is True
    for group in ("multimodal", "other"):
        assert report["groups"][group]["ready"] is False
        assert report["groups"][group]["count"] == 0
        assert report["groups"][group]["unverified"] == []


def test_live_group_is_verified_with_a_real_session_bootstrap(monkeypatch):
    calls = []

    def fake_post(path, settings, key, payload, timeout):
        calls.append(path)
        return type("R", (), {"status_code": 200})()

    monkeypatch.setattr(core.providers, "gemini_post", fake_post)

    result = gemini_probe_group("live", ["gemini-3.8-live"], {}, SETTINGS, "k")

    assert result == {"ready": ["gemini-3.8-live"], "unverified": []}
    assert calls == ["/auth_tokens"]


def test_live_group_reports_a_rate_limit_as_unverified(monkeypatch):
    def fake_post(path, settings, key, payload, timeout):
        error = core.providers.requests.HTTPError("HTTP 429")
        error.response = type("R", (), {"status_code": 429})()
        raise error

    monkeypatch.setattr(core.providers, "gemini_post", fake_post)
    monkeypatch.setattr(core.providers.time, "sleep", lambda seconds: None)

    result = gemini_probe_group("live", ["gemini-3.8-live"], {}, SETTINGS, "k")

    assert result == {"ready": [], "unverified": ["gemini-3.8-live"]}


def test_probe_uses_each_group_method(monkeypatch):
    calls = []

    def fake_post(path, settings, key, payload, timeout):
        calls.append(path)
        status = 404 if path.endswith(":generateAnswer") else 200
        if status != 200:
            error = core.providers.requests.HTTPError(f"HTTP {status}")
            error.response = type("R", (), {"status_code": status})()
            raise error
        return type("R", (), {"status_code": status})()

    monkeypatch.setattr(core.providers, "gemini_post", fake_post)

    assert gemini_probe_group(
        "multimodal",
        ["gemini-2.5-flash"],
        {"gemini-2.5-flash": {"generateContent"}},
        SETTINGS,
        "k",
    ) == {"ready": ["gemini-2.5-flash"], "unverified": []}
    assert gemini_probe_group(
        "other",
        ["gemini-embedding-001"],
        {"gemini-embedding-001": {"embedContent"}},
        SETTINGS,
        "k",
    ) == {"ready": ["gemini-embedding-001"], "unverified": []}
    assert gemini_probe_group(
        "other", ["lyria-3.5"], {"lyria-3.5": {"generateContent"}}, SETTINGS, "k"
    ) == {"ready": ["lyria-3.5"], "unverified": []}
    assert gemini_probe_group(
        "other", ["aqa"], {"aqa": {"generateAnswer"}}, SETTINGS, "k"
    ) == {"ready": [], "unverified": []}
    assert gemini_probe_group(
        "decisions", ["gemini-decision-1"], {}, SETTINGS, "k"
    ) == {"ready": ["gemini-decision-1"], "unverified": []}

    assert calls == [
        "/models/gemini-2.5-flash:generateContent",
        "/models/gemini-embedding-001:embedContent",
        "/models/lyria-3.5:countTokens",
        "/models/aqa:generateAnswer",
        "/decisions",
    ]


def test_probe_is_bounded_and_skips_media_models(monkeypatch):
    probed = []
    monkeypatch.setattr(
        core.providers,
        "gemini_probe_model",
        lambda name, group, methods, settings, key: (
            probed.append(name) or GEMINI_PROBE_READY
        ),
    )
    names = [f"model-{index}" for index in range(30)]

    result = gemini_probe_group("multimodal", names, {}, SETTINGS, "k")
    limit = core.providers.GEMINI_PROBE_LIMITS["multimodal"]

    assert len(result["ready"]) == limit
    assert len(probed) == limit

    probed.clear()
    media = [
        "gemini-2.5-flash",
        "gemini-2.5-flash-preview-tts",
        "gemini-2.5-flash-image",
    ]
    assert gemini_probe_group("multimodal", media, {}, SETTINGS, "k")["ready"] == [
        "gemini-2.5-flash"
    ]
    assert probed == ["gemini-2.5-flash"]


def test_a_rate_limit_is_retried_once_before_a_model_is_unverified(monkeypatch):
    responses = [429, 200]

    def fake_post(path, settings, key, payload, timeout):
        status = responses.pop(0)
        if status != 200:
            error = core.providers.requests.HTTPError(f"HTTP {status}")
            error.response = type("R", (), {"status_code": status})()
            raise error
        return type("R", (), {"status_code": 200})()

    monkeypatch.setattr(core.providers, "gemini_post", fake_post)
    monkeypatch.setattr(core.providers.time, "sleep", lambda seconds: None)

    assert gemini_probe_group(
        "multimodal",
        ["gemini-2.5-flash"],
        {"gemini-2.5-flash": {"generateContent"}},
        SETTINGS,
        "k",
    ) == {"ready": ["gemini-2.5-flash"], "unverified": []}


def test_a_404_is_not_retried(monkeypatch):
    calls = []

    def fake_post(path, settings, key, payload, timeout):
        calls.append(path)
        error = core.providers.requests.HTTPError("HTTP 404")
        error.response = type("R", (), {"status_code": 404})()
        raise error

    monkeypatch.setattr(core.providers, "gemini_post", fake_post)

    assert gemini_probe_group(
        "other", ["aqa"], {"aqa": {"generateAnswer"}}, SETTINGS, "k"
    ) == {"ready": [], "unverified": []}
    assert calls == ["/models/aqa:generateAnswer"]


def test_a_network_failure_is_unverified_not_unavailable(monkeypatch):
    def exploding_post(*args, **kwargs):
        raise RuntimeError("The Gemini endpoint must use HTTPS")

    monkeypatch.setattr(core.providers, "gemini_post", exploding_post)

    assert gemini_probe_group(
        "multimodal",
        ["gemini-2.5-flash"],
        {"gemini-2.5-flash": {"generateContent"}},
        SETTINGS,
        "k",
    ) == {"ready": [], "unverified": ["gemini-2.5-flash"]}


def test_agent_presets_work_without_a_key():
    """The presets are module data, so the capability report must not need them."""
    names, verified = core.providers.gemini_agent_presets({"api_keys": {}})

    assert names == list(core.providers.GEMINI_AGENT_PRESETS)
    assert verified is False
