"""Edge paths for provider helpers: endpoints, keys, Gemini capabilities and builders."""

import base64
import threading

import pytest
import requests

from core import providers


class FakeResponse:
    def __init__(self, status_code=200, payload=None, json_error=None):
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    @property
    def ok(self):
        return 200 <= self.status_code < 400

    def json(self):
        if self._json_error is not None:
            raise self._json_error
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("failed", response=self)


def test_endpoint_is_loopback_and_secure_endpoint(monkeypatch):
    assert providers.endpoint_is_loopback("http://localhost:8080") is True
    assert providers.endpoint_is_loopback("http://127.0.0.1:8080") is True
    assert providers.endpoint_is_loopback("http://[::1]:8080") is True
    assert providers.endpoint_is_loopback("https://example.test") is False
    assert providers.endpoint_is_loopback("http://not-an-ip") is False
    assert providers.endpoint_is_loopback("http://[broken") is False

    with pytest.raises(RuntimeError, match="Base URL is invalid"):
        providers.ensure_secure_model_endpoint("http://[broken")
    providers.ensure_secure_model_endpoint("https://api.example.test/v1")
    providers.ensure_secure_model_endpoint("http://localhost:1234/v1")
    providers.ensure_secure_model_endpoint("http://127.0.0.1:1234/v1")
    with pytest.raises(RuntimeError, match="must be http/https"):
        providers.ensure_secure_model_endpoint("ftp://example.test/v1")

    events = []
    monkeypatch.setattr(
        providers, "log_event", lambda event, message, **d: events.append((event, d))
    )
    monkeypatch.setattr(providers, "ALLOW_INSECURE_PROVIDER_HTTP", True)
    providers.ensure_secure_model_endpoint("http://192.168.1.5:8000/v1")
    assert events and events[-1][0] == "provider.insecure_http"

    monkeypatch.setattr(providers, "ALLOW_INSECURE_PROVIDER_HTTP", False)
    with pytest.raises(RuntimeError, match="Refused to send the API key"):
        providers.ensure_secure_model_endpoint("http://192.168.1.5:8000/v1")
    with pytest.raises(RuntimeError, match="unknown host"):
        providers.ensure_secure_model_endpoint("http:///v1")


def test_provider_models_get_rejects_redirects_and_errors(monkeypatch):
    monkeypatch.setattr(providers, "ensure_secure_model_endpoint", lambda url: None)
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: FakeResponse(302))
    with pytest.raises(RuntimeError, match="302"):
        providers.provider_models_get("https://x.test/models", timeout=5)

    response = FakeResponse(200, {"data": []})
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: response)
    assert providers.provider_models_get("https://x.test/models", timeout=5) is response

    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: FakeResponse(500))
    with pytest.raises(requests.HTTPError):
        providers.provider_models_get("https://x.test/models", timeout=5)


def test_list_models_for_each_provider(monkeypatch):
    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "key")
    monkeypatch.setattr(
        providers, "get_base_url", lambda provider, settings: "https://api.test"
    )

    monkeypatch.setattr(
        providers,
        "provider_models_get",
        lambda *a, **k: FakeResponse(
            200,
            {
                "models": [
                    {
                        "name": "models/gemini-x",
                        "displayName": "X",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/embed",
                        "supportedGenerationMethods": ["embedContent"],
                    },
                ]
            },
        ),
    )
    assert providers.list_models("gemini", {}) == [{"id": "gemini-x", "name": "X"}]

    monkeypatch.setattr(
        providers,
        "provider_models_get",
        lambda *a, **k: FakeResponse(
            200, {"data": [{"id": "claude-a", "display_name": "Claude A"}, {"id": ""}]}
        ),
    )
    assert providers.list_models("anthropic", {}) == [
        {"id": "claude-a", "name": "Claude A"}
    ]

    def anthropic_error(*a, **k):
        raise requests.HTTPError("failed", response=FakeResponse(401))

    monkeypatch.setattr(providers, "provider_models_get", anthropic_error)
    with pytest.raises(RuntimeError, match="Anthropic answered HTTP 401"):
        providers.list_models("anthropic", {})

    monkeypatch.setattr(
        providers,
        "provider_models_get",
        lambda *a, **k: FakeResponse(200, {"data": []}),
    )
    with pytest.raises(RuntimeError, match="no model list"):
        providers.list_models("anthropic", {})

    monkeypatch.setattr(
        providers,
        "provider_models_get",
        lambda *a, **k: FakeResponse(200, {"data": [{"id": "b"}, {"id": "a"}]}),
    )
    assert providers.list_models("openai", {}) == [
        {"id": "a", "name": "a"},
        {"id": "b", "name": "b"},
    ]

    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "")
    monkeypatch.setattr(
        providers, "keyless_loopback_provider", lambda provider, settings: False
    )
    with pytest.raises(RuntimeError, match="No API key"):
        providers.list_models("openai", {})

    monkeypatch.setattr(
        providers, "keyless_loopback_provider", lambda provider, settings: True
    )
    assert providers.list_models("openai", {}) == [
        {"id": "a", "name": "a"},
        {"id": "b", "name": "b"},
    ]

    monkeypatch.setattr(providers, "BASE_URL_REQUIRED", {"openai"})
    monkeypatch.setattr(providers, "get_base_url", lambda provider, settings: "")
    with pytest.raises(RuntimeError):
        providers.list_models("openai", {})


def test_static_and_cached_model_names(monkeypatch):
    names = providers.static_model_names(
        "openai", {"provider": "openai", "model": "custom-model"}
    )
    assert names[0] == "custom-model"
    other = providers.static_model_names(
        "anthropic", {"provider": "openai", "model": "custom-model"}
    )
    assert "custom-model" not in other

    remembered = []
    monkeypatch.setattr(
        providers,
        "remember_model_names",
        lambda provider, names: remembered.append((provider, names)),
    )
    monkeypatch.setattr(
        providers,
        "list_models",
        lambda provider, settings, timeout=0: [{"id": "m1"}, {"id": ""}],
    )
    providers.refresh_model_names("openai", {})
    assert remembered[-1] == ("openai", ["m1"])

    events = []
    monkeypatch.setattr(
        providers, "log_event", lambda event, message, **d: events.append(d)
    )
    monkeypatch.setattr(providers, "MODEL_LIST_ERROR_LOGGED", {})
    monkeypatch.setattr(providers.time, "time", lambda: 1000.0)
    monkeypatch.setattr(
        providers,
        "list_models",
        lambda provider, settings, timeout=0: (_ for _ in ()).throw(
            RuntimeError("down")
        ),
    )
    providers.refresh_model_names("openai", {})
    providers.refresh_model_names("openai", {})
    assert len(events) == 1
    assert events[0]["provider"] == "openai"


def test_refresh_throttle_and_autocomplete(monkeypatch):
    threads = []

    class FakeThread:
        def __init__(self, target=None, args=(), name="", daemon=False):
            self.target = target
            self.args = args

        def start(self):
            threads.append(self.args)

    monkeypatch.setattr(providers.threading, "Thread", FakeThread)
    monkeypatch.setattr(providers, "MODEL_LIST_REFRESH_STARTED", {})
    monkeypatch.setattr(providers, "MODEL_LIST_REFRESH_LOCK", threading.Lock())
    monkeypatch.setattr(providers.time, "time", lambda: 1000.0)
    providers.schedule_model_list_refresh("openai", {})
    providers.schedule_model_list_refresh("openai", {})
    assert len(threads) == 1
    monkeypatch.setattr(providers.time, "time", lambda: 2000.0)
    providers.schedule_model_list_refresh("openai", {})
    assert len(threads) == 2

    monkeypatch.setattr(providers, "MODEL_LIST_CACHE", {"openai": (1900.0, ["cached"])})
    monkeypatch.setattr(providers, "MODEL_LIST_CACHE_TTL", 600)
    monkeypatch.setattr(providers.time, "time", lambda: 2000.0)
    assert providers.model_names_for_autocomplete("openai", {}) == ["cached"]

    monkeypatch.setattr(providers, "MODEL_LIST_CACHE", {"openai": (1000.0, ["stale"])})
    assert providers.model_names_for_autocomplete("openai", {}) == ["stale"]

    monkeypatch.setattr(providers, "MODEL_LIST_CACHE", {})
    monkeypatch.setattr(
        providers, "static_model_names", lambda provider, settings: ["static"]
    )
    assert providers.model_names_for_autocomplete("openai", {}) == ["static"]


def test_key_helpers_and_model_list_ids(monkeypatch):
    monkeypatch.setattr(
        providers,
        "get_api_key",
        lambda provider, settings: (_ for _ in ()).throw(ValueError("bad")),
    )
    assert providers.safe_stored_api_key("openai", {}) == ""
    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "key")
    assert providers.safe_stored_api_key("openai", {}) == "key"

    assert providers.key_looks_plausible("", "openai") is False
    assert providers.key_looks_plausible("••••••••", "openai") is False
    assert providers.key_looks_plausible("has space", "openai") is False
    assert providers.key_looks_plausible("short", "gemini") is False
    assert providers.key_looks_plausible("x" * 20, "gemini") is True
    assert (
        providers.key_looks_plausible("short", "openai", "https://api.openai.com/v1")
        is False
    )
    assert (
        providers.key_looks_plausible("x" * 20, "openai", "https://api.openai.com/v1")
        is True
    )
    assert (
        providers.key_looks_plausible("short", "openai", "http://localhost:8080/v1")
        is True
    )

    assert (
        providers.model_list_ids("openai", FakeResponse(json_error=ValueError()))
        is None
    )
    assert providers.model_list_ids("openai", FakeResponse(payload=[1])) is None
    assert providers.model_list_ids("openai", FakeResponse(payload={"data": 5})) is None
    gemini = FakeResponse(
        payload={
            "models": [
                {
                    "name": "models/gemini",
                    "supportedGenerationMethods": ["generateContent"],
                },
                {
                    "name": "models/embed",
                    "supportedGenerationMethods": ["embedContent"],
                },
                "junk",
            ]
        }
    )
    assert providers.model_list_ids("gemini", gemini) == ["gemini"]
    assert providers.model_list_ids(
        "openai", FakeResponse(payload={"data": [{"id": "a"}, {"id": ""}, 5]})
    ) == ["a"]


def test_provider_key_check_branches(monkeypatch):
    monkeypatch.setattr(providers, "STATUS_CACHE", {})
    monkeypatch.setattr(providers, "STATUS_CACHE_PROBES", set())
    monkeypatch.setattr(providers, "STATUS_CACHE_CONDITION", threading.Condition())
    monkeypatch.setattr(providers, "STATUS_CACHE_TTL", 300)
    monkeypatch.setattr(providers, "STATUS_CACHE_LIMIT", 2)
    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "key")
    monkeypatch.setattr(providers.time, "time", lambda: 1000.0)
    calls = []
    monkeypatch.setattr(
        providers,
        "ensure_secure_model_endpoint",
        lambda url: calls.append(url),
    )

    monkeypatch.setattr(
        providers, "get_base_url", lambda provider, settings: "https://api.test"
    )
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: FakeResponse(401))
    unauthorized = providers.provider_key_check("openai", {"model": "m"})
    assert unauthorized["status"] == 401
    assert unauthorized["cached"] is False
    cached = providers.provider_key_check("openai", {"model": "m"})
    assert cached["cached"] is True

    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: FakeResponse(404))
    assert providers.provider_key_check("openai", {"model": "m"})["status"] == 404

    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: FakeResponse(500))
    assert providers.provider_key_check("openai", {"model": "m"})["status"] == 500

    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: FakeResponse(302))
    redirect = providers.provider_key_check("openai", {"model": "m"})
    assert redirect["ready"] is False
    assert "redirect" in redirect["reason"]

    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(
        providers.requests,
        "get",
        lambda *a, **k: FakeResponse(200, {"data": [{"id": "a"}]}),
    )
    monkeypatch.setattr(providers, "model_list_ids", lambda provider, response: ["a"])
    missing_model = providers.provider_key_check(
        "openai", {"model": "b"}, verify_model=True
    )
    assert missing_model["ready"] is False
    found_model = providers.provider_key_check(
        "openai", {"model": "a"}, verify_model=True
    )
    assert found_model["ready"] is True
    lenient = providers.provider_key_check("openai", {"model": "b"})
    assert lenient["ready"] is True

    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(
        providers,
        "ensure_secure_model_endpoint",
        lambda url: (_ for _ in ()).throw(RuntimeError("insecure endpoint")),
    )
    insecure = providers.provider_key_check("openai", {"model": "m"})
    assert insecure["ready"] is False
    assert "insecure endpoint" in insecure["reason"]
    monkeypatch.setattr(providers, "ensure_secure_model_endpoint", lambda url: None)

    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(
        providers.requests,
        "get",
        lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError("down")),
    )
    network = providers.provider_key_check("openai", {"model": "m"})
    assert network["ready"] is False
    assert network["status"] is None

    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(
        providers.requests, "get", lambda *a, **k: FakeResponse(200, {"data": []})
    )
    monkeypatch.setattr(providers.requests, "post", lambda *a, **k: FakeResponse(401))
    assert providers.provider_key_check("anthropic", {"model": "c"})["status"] == 401
    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(providers.requests, "post", lambda *a, **k: FakeResponse(404))
    assert providers.provider_key_check("anthropic", {"model": "c"})["status"] == 404
    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(providers.requests, "post", lambda *a, **k: FakeResponse(500))
    anthropic_failed = providers.provider_key_check("anthropic", {"model": "c"})
    assert anthropic_failed["ready"] is False
    assert anthropic_failed["status"] == 500
    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(providers.requests, "post", lambda *a, **k: FakeResponse(302))
    assert (
        "redirect"
        in providers.provider_key_check("anthropic", {"model": "c"})["reason"]
    )
    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(providers.requests, "post", lambda *a, **k: FakeResponse(200))
    ready = providers.provider_key_check("anthropic", {"model": "c"})
    assert ready["ready"] is True

    providers.STATUS_CACHE.clear()
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: FakeResponse(200))
    assert (
        providers.provider_key_check("gemini", {"model": "a"}, verify_model=True)[
            "ready"
        ]
        is True
    )

    monkeypatch.setattr(providers, "BASE_URL_REQUIRED", {"openai"})
    monkeypatch.setattr(providers, "get_base_url", lambda provider, settings: "")
    missing_base = providers.provider_key_check("openai", {})
    assert missing_base["ready"] is False
    assert missing_base["status"] is None


def test_keyless_and_readiness_rules(monkeypatch):
    monkeypatch.setattr(
        providers, "get_base_url", lambda provider, settings: "http://localhost:8080"
    )
    assert providers.keyless_loopback_provider("openai", {}) is True
    assert providers.keyless_loopback_provider("gemini", {}) is False

    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "")
    monkeypatch.setattr(
        providers, "get_base_url", lambda provider, settings: "http://localhost:8080"
    )
    ready_local = providers.provider_readiness({"provider": "openai", "model": "m"})
    assert ready_local["ready"] is True
    assert ready_local["checked"] == "local"

    missing_model = providers.provider_readiness({"provider": "openai", "model": ""})
    assert missing_model["ready"] is False

    monkeypatch.setattr(
        providers, "get_base_url", lambda provider, settings: "https://api.test"
    )
    missing_key = providers.provider_readiness({"provider": "openai", "model": "m"})
    assert missing_key["ready"] is False
    assert "key" in missing_key["reason"].lower()

    monkeypatch.setattr(providers, "BASE_URL_REQUIRED", {"openai"})
    monkeypatch.setattr(providers, "get_base_url", lambda provider, settings: "")
    assert (
        providers.provider_readiness({"provider": "openai", "model": "m"})["checked"]
        == "local"
    )
    monkeypatch.setattr(providers, "BASE_URL_REQUIRED", set())

    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "key")
    monkeypatch.setattr(
        providers, "get_base_url", lambda provider, settings: "https://api.test"
    )
    monkeypatch.setattr(
        providers, "keyless_loopback_provider", lambda provider, settings: False
    )
    monkeypatch.setattr(providers, "key_looks_plausible", lambda *a: False)
    bad_shape = providers.provider_readiness({"provider": "openai", "model": "m"})
    assert bad_shape["ready"] is False
    assert bad_shape["checked"] == "local"

    monkeypatch.setattr(providers, "key_looks_plausible", lambda *a: True)
    monkeypatch.setattr(
        providers,
        "provider_key_check",
        lambda provider, settings, language, verify_model: {
            "ready": True,
            "reason": "",
            "cached": True,
        },
    )
    remote = providers.provider_readiness({"provider": "openai", "model": "m"})
    assert remote["ready"] is True
    assert remote["checked"] == "api"
    assert remote["cached"] is True


def test_gemini_http_metadata_and_groups(monkeypatch):
    monkeypatch.setattr(
        providers, "gemini_base_url", lambda settings: "https://gemini.test"
    )
    monkeypatch.setattr(providers, "ensure_secure_model_endpoint", lambda url: None)
    monkeypatch.setattr(providers.requests, "post", lambda *a, **k: FakeResponse(302))
    with pytest.raises(RuntimeError, match="302"):
        providers.gemini_post("/x", {}, "key", {}, 5)
    monkeypatch.setattr(providers.requests, "post", lambda *a, **k: FakeResponse(200))
    assert providers.gemini_post("/x", {}, "key", {}, 5).status_code == 200
    monkeypatch.setattr(providers.requests, "post", lambda *a, **k: FakeResponse(400))
    with pytest.raises(requests.HTTPError):
        providers.gemini_post("/x", {}, "key", {}, 5)

    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "")
    with pytest.raises(RuntimeError, match="No Gemini API key"):
        providers.gemini_model_metadata({})

    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "key")
    calls = []

    def page(*args, **kwargs):
        calls.append(kwargs.get("params"))
        if len(calls) == 1:
            return FakeResponse(
                200,
                {"models": ["junk", {"name": "m1"}], "nextPageToken": "t1"},
            )
        return FakeResponse(200, {"models": [{"name": "m2"}], "nextPageToken": "t1"})

    monkeypatch.setattr(providers, "provider_models_get", page)
    assert providers.gemini_model_metadata({}) == [{"name": "m1"}, {"name": "m2"}]
    assert calls[1]["pageToken"] == "t1"

    monkeypatch.setattr(
        providers, "provider_models_get", lambda *a, **k: FakeResponse(200, [])
    )
    assert providers.gemini_model_metadata({}) == []

    groups = providers.gemini_feature_groups(
        [
            {"name": "", "supportedGenerationMethods": ["generateContent"]},
            {
                "name": "models/gemini-pro",
                "supportedGenerationMethods": ["generateContent", "countTokens"],
            },
            {
                "name": "models/gemini-live",
                "supportedGenerationMethods": ["bidiGenerateContent"],
            },
            {"name": "models/decision-pro", "supportedGenerationMethods": []},
            {
                "name": "models/embed",
                "supportedGenerationMethods": ["embedContent"],
            },
            {"name": "models/veo-1", "supportedGenerationMethods": []},
        ]
    )
    assert groups["multimodal"] == ["gemini-pro"]
    assert groups["live"] == ["gemini-live"]
    assert groups["decisions"] == ["decision-pro"]
    assert groups["other"] == ["embed", "veo-1"]


def test_gemini_agent_presets_and_probes(monkeypatch):
    real_probe_call = providers.gemini_probe_call
    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "")
    presets, verified = providers.gemini_agent_presets({})
    assert presets == list(providers.GEMINI_AGENT_PRESETS)
    assert verified is False

    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "key")
    monkeypatch.setattr(
        providers, "gemini_base_url", lambda settings: "https://gemini.test"
    )
    monkeypatch.setattr(
        providers,
        "provider_models_get",
        lambda *a, **k: FakeResponse(
            200, {"agents": [{"name": "agents/a1"}, {"id": "a2"}, "junk"]}
        ),
    )
    assert providers.gemini_agent_presets({}) == (["a1", "a2"], True)
    monkeypatch.setattr(
        providers,
        "provider_models_get",
        lambda *a, **k: FakeResponse(200, {"data": []}),
    )
    assert providers.gemini_agent_presets({}) == (
        list(providers.GEMINI_AGENT_PRESETS),
        False,
    )
    monkeypatch.setattr(
        providers,
        "provider_models_get",
        lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError("down")),
    )
    assert providers.gemini_agent_presets({}) == (
        list(providers.GEMINI_AGENT_PRESETS),
        False,
    )

    calls = []
    monkeypatch.setattr(
        providers,
        "gemini_probe_call",
        lambda path, settings, key, payload: (calls.append((path, payload)), "ready")[
            1
        ],
    )
    assert providers.gemini_probe_model("m", "decisions", set(), {}, "key") == "ready"
    assert calls[-1][0] == "/decisions"
    assert providers.gemini_probe_model("m", "multimodal", set(), {}, "key") == "ready"
    assert calls[-1][0].endswith(":generateContent")
    assert calls[-1][1]["generationConfig"]["maxOutputTokens"] == 32
    assert (
        providers.gemini_probe_model("m", "other", {"embedContent"}, {}, "key")
        == "ready"
    )
    assert calls[-1][0].endswith(":embedContent")
    assert (
        providers.gemini_probe_model("m", "other", {"generateAnswer"}, {}, "key")
        == "ready"
    )
    assert calls[-1][0].endswith(":generateAnswer")
    assert providers.gemini_probe_model("m", "other", set(), {}, "key") == "ready"
    assert calls[-1][0].endswith(":countTokens")
    assert providers.gemini_probe_model("m", "live", set(), {}, "key") == (
        providers.GEMINI_PROBE_UNAVAILABLE
    )

    monkeypatch.setattr(providers, "gemini_probe_call", real_probe_call)
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(providers, "gemini_post", lambda *a, **k: FakeResponse(200))
    assert (
        providers.gemini_probe_call("/x", {}, "key", {}) == providers.GEMINI_PROBE_READY
    )

    statuses = [429, 200]

    def staged(*args, **kwargs):
        status = statuses.pop(0)
        if status >= 400:
            raise requests.HTTPError("limit", response=FakeResponse(status))
        return FakeResponse(status)

    monkeypatch.setattr(providers, "gemini_post", staged)
    assert (
        providers.gemini_probe_call("/x", {}, "key", {}) == providers.GEMINI_PROBE_READY
    )

    monkeypatch.setattr(
        providers,
        "gemini_post",
        lambda *a, **k: (_ for _ in ()).throw(
            requests.HTTPError("limit", response=FakeResponse(500))
        ),
    )
    assert providers.gemini_probe_call("/x", {}, "key", {}) == (
        providers.GEMINI_PROBE_UNVERIFIED
    )
    monkeypatch.setattr(
        providers,
        "gemini_post",
        lambda *a, **k: (_ for _ in ()).throw(
            requests.HTTPError("missing", response=FakeResponse(404))
        ),
    )
    assert providers.gemini_probe_call("/x", {}, "key", {}) == (
        providers.GEMINI_PROBE_UNAVAILABLE
    )
    monkeypatch.setattr(
        providers,
        "gemini_post",
        lambda *a, **k: (_ for _ in ()).throw(
            requests.HTTPError("none", response=None)
        ),
    )
    assert providers.gemini_probe_call("/x", {}, "key", {}) == (
        providers.GEMINI_PROBE_UNAVAILABLE
    )
    monkeypatch.setattr(
        providers,
        "gemini_post",
        lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError("down")),
    )
    assert providers.gemini_probe_call("/x", {}, "key", {}) == (
        providers.GEMINI_PROBE_UNVERIFIED
    )


def test_gemini_probe_group_and_capabilities(monkeypatch):
    monkeypatch.setattr(
        providers,
        "GEMINI_PROBE_LIMITS",
        {"multimodal": 2, "live": 2, "decisions": 1, "other": 1},
    )
    monkeypatch.setattr(providers, "GEMINI_MEDIA_MODEL_TAGS", ("imagen",))

    statuses = {
        "a": providers.GEMINI_PROBE_READY,
        "b": providers.GEMINI_PROBE_UNVERIFIED,
    }
    monkeypatch.setattr(
        providers,
        "gemini_probe_model",
        lambda name, group, methods, settings, key: statuses[name],
    )
    result = providers.gemini_probe_group(
        "multimodal",
        ["a", "b", "imagen-1"],
        {},
        {},
        "key",
    )
    assert result == {"ready": ["a"], "unverified": ["b"]}
    assert providers.gemini_probe_group("multimodal", [], {}, {}, "key") == {
        "ready": [],
        "unverified": [],
    }

    monkeypatch.setattr(
        providers,
        "gemini_live_probe",
        lambda settings, key: providers.GEMINI_PROBE_READY,
    )
    assert providers.gemini_probe_group("live", ["a", "b"], {}, {}, "key") == {
        "ready": ["a", "b"],
        "unverified": [],
    }
    monkeypatch.setattr(
        providers,
        "gemini_live_probe",
        lambda settings, key: providers.GEMINI_PROBE_UNVERIFIED,
    )
    assert providers.gemini_probe_group("live", ["a"], {}, {}, "key") == {
        "ready": [],
        "unverified": ["a"],
    }

    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "")
    assert providers.gemini_capabilities({})["ready"] is False

    monkeypatch.setattr(providers, "get_api_key", lambda provider, settings: "key")
    monkeypatch.setattr(
        providers, "gemini_base_url", lambda settings: "https://gemini.test"
    )
    monkeypatch.setattr(providers, "GEMINI_CAPABILITY_CACHE", {})
    monkeypatch.setattr(providers, "GEMINI_CAPABILITY_PROBE", 0)
    monkeypatch.setattr(providers.time, "time", lambda: 1000.0)
    monkeypatch.setattr(
        providers,
        "gemini_model_metadata",
        lambda settings: (_ for _ in ()).throw(RuntimeError("metadata failed")),
    )
    failed = providers.gemini_capabilities({})
    assert failed["ready"] is False
    assert failed["error_key"] == "gemini_capability_failed"
    cached_th = providers.gemini_capabilities({}, language="th")
    assert cached_th["error_key"] == "gemini_capability_failed"

    monkeypatch.setattr(
        providers,
        "gemini_model_metadata",
        lambda settings: [
            {
                "name": "models/gemini-live",
                "supportedGenerationMethods": [
                    "bidiGenerateContent",
                    "generateContent",
                ],
            },
            {
                "name": "models/gemini-2-live",
                "supportedGenerationMethods": ["bidiGenerateContent"],
            },
            {"name": "models/decision-pro", "supportedGenerationMethods": []},
        ],
    )
    monkeypatch.setattr(
        providers, "gemini_agent_presets", lambda settings: (["agent-1"], True)
    )
    monkeypatch.setattr(
        providers,
        "gemini_probe_group",
        lambda group, names, methods, settings, key: {
            "ready": names[:1],
            "unverified": names[1:],
        },
    )
    monkeypatch.setattr(providers, "GEMINI_CAPABILITY_CACHE", {})
    monkeypatch.setattr(providers, "GEMINI_CAPABILITY_PROBE", 0)
    ready = providers.gemini_capabilities({}, force=True)
    assert ready["ready"] is True
    assert ready["groups"]["agents"]["verified"] is True
    assert ready["decision_default"] == "decision-pro"
    assert ready["live_default"] in {"gemini-live", "gemini-2-live"}

    monkeypatch.setattr(
        providers,
        "gemini_model_metadata",
        lambda settings: [
            {
                "name": "models/transcribe-live",
                "supportedGenerationMethods": ["bidiGenerateContent"],
            }
        ],
    )
    monkeypatch.setattr(providers, "GEMINI_CAPABILITY_CACHE", {})
    monkeypatch.setattr(providers, "GEMINI_CAPABILITY_PROBE", 0)
    only_transcribe = providers.gemini_capabilities({}, force=True)
    assert only_transcribe["groups"]["live"]["ready"] is False
    assert only_transcribe["live_default"] == ""


def test_attachment_payload_and_message_builders(monkeypatch):
    assert providers.attachment_payload("not a dict") is None
    assert providers.attachment_payload({}) is None
    assert (
        providers.attachment_payload({"name": "x", "mime_type": "bad", "data": "YQ=="})
        is None
    )
    monkeypatch.setattr(providers, "MULTIMODAL_MAX_BYTES", 1)
    monkeypatch.setattr(providers, "MULTIMODAL_MIME_TYPES", {"image/png"})
    assert (
        providers.attachment_payload(
            {"name": "x", "mime_type": "image/png", "data": "YWI="}
        )
        is None
    )
    assert (
        providers.attachment_payload(
            {"name": "x", "mime_type": "image/png", "data": "!!!"}
        )
        is None
    )
    assert providers.attachment_payload(
        {"name": "x", "mime_type": "image/png", "data": "YQ=="}
    ) == {"name": "x", "mime_type": "image/png", "data": "YQ=="}
    monkeypatch.setattr(providers, "MULTIMODAL_MIME_TYPES", set())
    monkeypatch.setattr(providers, "MULTIMODAL_MIME_PREFIXES", ("image/",))
    assert (
        providers.attachment_payload(
            {"name": "x", "mime_type": "image/webp", "data": "YQ=="}
        )
        is not None
    )

    data = base64.b64encode(b"hello").decode("ascii")
    monkeypatch.setattr(providers, "MULTIMODAL_MAX_BYTES", 100)
    monkeypatch.setattr(providers, "MULTIMODAL_MIME_PREFIXES", ("image/",))
    valid = {"name": "a.png", "mime_type": "image/png", "data": data}
    cleaned = providers.clean_messages(
        [
            {
                "role": "user",
                "content": "look",
                "attachment": valid,
                "tool_calls": [{"id": "t"}],
                "tool_call_id": "id1",
                "tool_call_name": "tool",
                "name": "bob",
                "thinking_blocks": [{"type": "thinking"}],
                "signed_parts": [{"text": "signed"}],
            },
            {
                "role": "user",
                "content": "legacy",
                "attachment": {"name": "old.txt", "content": "text"},
            },
        ],
        {"system_prompt": "system"},
    )
    assert cleaned[0] == {"role": "system", "content": "system"}
    entry = cleaned[1]
    assert entry["attachment"] == valid
    assert entry["tool_calls"] == [{"id": "t"}]
    assert entry["tool_call_id"] == "id1"
    assert entry["tool_call_name"] == "tool"
    assert entry["name"] == "bob"
    assert entry["thinking_blocks"] == [{"type": "thinking"}]
    assert entry["signed_parts"] == [{"text": "signed"}]
    assert "old.txt" in cleaned[2]["content"]

    assert providers.gemini_parts(
        {
            "role": "assistant",
            "tool_calls": [{"id": "t"}],
            "signed_parts": [{"signed": True}],
        }
    ) == [{"signed": True}]
    tool_parts = providers.gemini_parts(
        {
            "role": "assistant",
            "content": "calling",
            "tool_calls": [{"name": "read", "arguments": {"path": "a"}}],
        }
    )
    assert tool_parts[0] == {"text": "calling"}
    assert tool_parts[1]["functionCall"]["name"] == "read"
    assert providers.gemini_parts({"role": "assistant", "tool_calls": []}) == [
        {"text": ""}
    ]
    result_parts = providers.gemini_parts(
        {"role": "tool", "tool_call_name": "read", "content": "ok"}
    )
    assert result_parts[0]["functionResponse"]["response"] == {"result": "ok"}
    assert providers.gemini_parts({"role": "user", "content": ""}) == [{"text": ""}]
    attached = providers.gemini_parts(
        {"role": "user", "content": "", "attachment": valid}
    )
    assert attached[0] == {"text": "[Attachment: a.png]"}
    assert attached[1]["inlineData"]["mimeType"] == "image/png"

    assert providers.openai_content({"content": "pic", "attachment": valid}) == [
        {"type": "text", "text": "pic"},
        {
            "type": "image_url",
            "image_url": {"url": f"data:image/png;base64,{data}"},
        },
    ]
    assert (
        providers.openai_content(
            {
                "content": "doc",
                "attachment": {"mime_type": "application/pdf", "data": data},
            }
        )
        == "doc"
    )
    openai_tool = providers.openai_message(
        {
            "role": "assistant",
            "tool_calls": [{"id": "1", "name": "do", "arguments": {"a": 1}}],
        }
    )
    assert openai_tool["content"] is None
    assert '"a": 1' in openai_tool["tool_calls"][0]["function"]["arguments"]
    assert providers.openai_message(
        {"role": "tool", "tool_call_id": "1", "content": "res"}
    ) == {"role": "tool", "tool_call_id": "1", "content": "res"}
    assert providers.openai_message({"role": "user", "content": "hi"}) == {
        "role": "user",
        "content": "hi",
    }

    assert providers.anthropic_content({"content": "plain"}) == "plain"
    assert providers.anthropic_content({"content": "pic", "attachment": valid}) == [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/png",
                "data": data,
            },
        },
        {"type": "text", "text": "pic"},
    ]
    pdf_blocks = providers.anthropic_content(
        {
            "content": "",
            "attachment": {
                "mime_type": "application/pdf",
                "data": data,
                "name": "doc.pdf",
            },
        }
    )
    assert pdf_blocks[0]["type"] == "document"
    other = providers.anthropic_content(
        {
            "content": "see",
            "attachment": {"mime_type": "text/plain", "data": data, "name": "a.txt"},
        }
    )
    assert "work with Gemini only" in other
    anthropic_tool = providers.anthropic_message(
        {
            "role": "assistant",
            "content": "",
            "thinking_blocks": [{"type": "thinking"}, "junk"],
            "tool_calls": [{"id": "1", "name": "do", "arguments": {"a": 1}}],
        }
    )
    assert anthropic_tool["content"][0] == {"type": "thinking"}
    assert anthropic_tool["content"][1]["type"] == "tool_use"
    assert (
        providers.anthropic_message(
            {"role": "tool", "tool_call_id": "1", "content": "res"}
        )["content"][0]["type"]
        == "tool_result"
    )

    assert providers.usage_with_finish_reason(None, "") is None
    assert providers.usage_with_finish_reason({"a": 1}, "") == {"a": 1}
    assert providers.usage_with_finish_reason({"a": 1}, "LENGTH") == {
        "a": 1,
        "finish_reason": "LENGTH",
    }
    assert providers.usage_with_finish_reason(None, "STOP") == {"finish_reason": "STOP"}
