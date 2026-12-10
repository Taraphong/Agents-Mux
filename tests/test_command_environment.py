"""The command environment exports saved keys without overriding inherited names.

The prompt lists only the names that this environment really exports, so these
tests pin the rule the listing follows: an inherited non-sensitive variable wins
over the saved key, while a sensitive-looking name is dropped from the inherited
environment and the saved value is injected instead.
"""

from core import tools


def settings_with(keys):
    return {"custom_api_keys": keys}


def test_a_saved_key_is_injected(monkeypatch):
    monkeypatch.setattr(
        tools, "load_settings", lambda: settings_with({"WEATHER": "saved"})
    )
    monkeypatch.delenv("WEATHER", raising=False)

    env, injected = tools.command_environment()

    assert env["WEATHER"] == "saved"
    assert injected == ["saved"]
    assert tools.command_custom_key_names({"WEATHER": "saved"}) == ["WEATHER"]


def test_an_inherited_variable_wins_over_the_saved_key(monkeypatch):
    monkeypatch.setattr(
        tools, "load_settings", lambda: settings_with({"WEATHER": "saved"})
    )
    monkeypatch.setenv("WEATHER", "inherited")

    env, injected = tools.command_environment()

    assert env["WEATHER"] == "inherited"
    assert injected == []
    assert tools.command_custom_key_names({"WEATHER": "saved"}) == []


def test_a_sensitive_named_variable_is_not_inherited(monkeypatch):
    monkeypatch.setattr(
        tools, "load_settings", lambda: settings_with({"WEATHER_API_KEY": "saved"})
    )
    monkeypatch.setenv("WEATHER_API_KEY", "inherited")

    env, injected = tools.command_environment()

    assert env["WEATHER_API_KEY"] == "saved"
    assert injected == ["saved"]
    assert tools.command_custom_key_names({"WEATHER_API_KEY": "saved"}) == [
        "WEATHER_API_KEY"
    ]


def test_a_connector_token_is_injected_when_enabled(monkeypatch):
    monkeypatch.setattr(
        tools,
        "load_settings",
        lambda: {
            "custom_api_keys": {},
            "connectors": {"github": {"token": "ghp_secret", "enabled": True}},
        },
    )
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    env, injected = tools.command_environment()

    assert env["GITHUB_TOKEN"] == "ghp_secret"
    assert injected == ["ghp_secret"]


def test_a_disabled_connector_is_not_injected(monkeypatch):
    monkeypatch.setattr(
        tools,
        "load_settings",
        lambda: {
            "custom_api_keys": {},
            "connectors": {"github": {"token": "ghp_secret", "enabled": False}},
        },
    )
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    env, injected = tools.command_environment()

    assert "GITHUB_TOKEN" not in env
    assert injected == []


def test_a_scheduled_job_gets_only_the_keys_it_declared(monkeypatch):
    monkeypatch.setattr(
        tools,
        "load_settings",
        lambda: {
            "custom_api_keys": {"WEATHER": "weather"},
            "connectors": {"github": {"token": "ghp_secret", "enabled": True}},
        },
    )
    monkeypatch.delenv("WEATHER", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    token = tools.COMMAND_KEY_ALLOWLIST.set(frozenset({"WEATHER"}))
    try:
        env, injected = tools.command_environment()
    finally:
        tools.COMMAND_KEY_ALLOWLIST.reset(token)

    assert env["WEATHER"] == "weather"
    assert "GITHUB_TOKEN" not in env
    assert injected == ["weather"]


def test_a_variable_set_by_the_runner_is_not_listed(monkeypatch):
    keys = {"PYTHONUNBUFFERED": "saved"}
    monkeypatch.setattr(tools, "load_settings", lambda: settings_with(keys))
    monkeypatch.delenv("PYTHONUNBUFFERED", raising=False)

    env, _ = tools.command_environment()

    assert env["PYTHONUNBUFFERED"] == "1"
    assert tools.command_custom_key_names(keys) == []
