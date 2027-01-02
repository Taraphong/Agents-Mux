"""Edge paths for the shared settings update pipeline and its snapshots."""

from copy import deepcopy

import pytest

from core import settings_update as su
from core.settings import DEFAULT_SETTINGS


def _current():
    return deepcopy(DEFAULT_SETTINGS)


def test_bounded_values_and_agent_key_rejections():
    assert su._bounded_number("bad", 0.0, 1.0, 0.5) == 0.5
    assert su._bounded_number(float("nan"), 0.0, 1.0, 0.5) == 0.5
    assert su._bounded_int(float("inf"), 1, 10, 3) == 3

    with pytest.raises(su.SettingsUpdateError) as locked:
        su._reject_locked_agent_keys({"base_url": "https://evil.test"})
    assert locked.value.key == "agent_setting_locked"
    assert locked.value.details == {"field": "base_url"}
    with pytest.raises(su.SettingsUpdateError) as unknown:
        su._reject_locked_agent_keys({"not_a_setting": 1})
    assert unknown.value.key == "agent_setting_unknown"
    with pytest.raises(su.SettingsUpdateError) as memory:
        su._reject_locked_agent_keys({"memory": {"base_url": "https://evil.test"}})
    assert memory.value.details == {"field": "memory.base_url"}
    assert su._reject_locked_agent_keys({"memory": {"model": "m"}}) is None


def test_apply_settings_payload_validation_and_normalization(monkeypatch):
    with pytest.raises(su.SettingsUpdateError) as invalid_body:
        su.apply_settings_payload(_current(), "not-a-dict")  # type: ignore[arg-type]
    assert invalid_body.value.key == "invalid_body"

    current = _current()
    current["base_url"] = "https://old.example.test"
    switched = su.apply_settings_payload(current, {"provider": "anthropic"})
    assert switched["provider"] == "anthropic"
    assert switched["base_url"] == ""

    current = _current()
    current["base_url"] = "https://old.example.test"
    kept = su.apply_settings_payload(
        current, {"provider": "anthropic", "base_url": "https://new.example.test"}
    )
    assert kept["base_url"] == "https://new.example.test"

    current = _current()
    current["base_url"] = "https://old.example.test"
    masked = su.apply_settings_payload(
        current, {"provider": "anthropic", "base_url": "https://user••mask@host"}
    )
    assert masked["base_url"] == "https://old.example.test"

    current = _current()
    current["discord_allowed_users"] = ["123"]
    with pytest.raises(su.SettingsUpdateError) as bad_users:
        su.apply_settings_payload(current, {"discord_allowed_users": "abc"})
    assert bad_users.value.key == "discord_ids_invalid"
    assert bad_users.value.details["ids"] == "abc"
    current = _current()
    with pytest.raises(su.SettingsUpdateError) as bad_channels:
        su.apply_settings_payload(current, {"discord_allowed_channels": "xyz"})
    assert bad_channels.value.details["ids"] == "xyz"

    current = _current()
    with pytest.raises(su.SettingsUpdateError) as bad_mcp:
        su.apply_settings_payload(current, {"mcp_servers": {"Bad": {}}})
    assert bad_mcp.value.key == "mcp_config_invalid"
    assert bad_mcp.value.details["detail"]

    current = _current()
    normalized = su.apply_settings_payload(
        current,
        {
            "temperature": "bad",
            "top_p": "nan",
            "max_tokens": "1e400",
            "thinking_level": "extreme",
            "response_language": "fr",
            "tool_approval_policies": "not-a-dict",
            "skills": "not-a-list",
        },
    )
    assert normalized["temperature"] == DEFAULT_SETTINGS["temperature"]
    assert normalized["top_p"] == DEFAULT_SETTINGS["top_p"]
    assert normalized["max_tokens"] == DEFAULT_SETTINGS["max_tokens"]
    assert normalized["thinking_level"] == "off"
    assert normalized["response_language"] == "auto"
    assert normalized["tool_approval_policies"] == {}
    assert normalized["skills"] == []

    monkeypatch.setattr(
        su,
        "list_skills",
        lambda: [{"name": "keep"}, {"name": "other"}],
    )
    current = _current()
    selected = su.apply_settings_payload(
        current,
        {
            "skills": ["keep", "missing"],
            "tool_approval_policies": {
                "read_file": "always",
                "write_file": "sometimes",
                "run_command": "never",
                5: "always",
            },
            "temperature": 9,
            "max_tokens": -3,
        },
    )
    assert selected["skills"] == ["keep"]
    assert selected["tool_approval_policies"] == {
        "read_file": "always",
        "run_command": "never",
    }
    assert selected["temperature"] == 2.0
    assert selected["max_tokens"] == 1


def test_apply_settings_payload_secrets_and_memory(monkeypatch):
    current = _current()
    current["provider"] = "openai"
    current["memory"] = {
        **current["memory"],
        "base_url": "https://old-memory.example.test",
    }
    updated = su.apply_settings_payload(
        current,
        {
            "discord_token": "  new-discord  ",
            "api_key": "  sk-new  ",
            "custom_api_key": {"name": "my key", "value": "  custom-value  "},
            "delete_custom_api_key": "missing key",
            "memory": {"base_url": "https://user••mask@host"},
        },
    )
    assert updated["discord_token"] == "new-discord"
    assert updated["api_keys"]["openai"] == "sk-new"
    assert updated["custom_api_keys"]["MY_KEY"] == "custom-value"
    assert updated["memory"]["base_url"] == "https://old-memory.example.test"

    masked_values = su.apply_settings_payload(
        _current(),
        {
            "discord_token": su.MASK,
            "api_key": su.MASK,
            "custom_api_key": {"name": "EXTRA", "value": su.MASK},
            "delete_custom_api_key": "bad name!",
        },
    )
    assert "discord_token" not in masked_values
    assert "api_keys" not in masked_values
    assert masked_values["custom_api_keys"] == {}

    current = _current()
    current["custom_api_keys"] = {"REMOVE_ME": "secret"}
    removed = su.apply_settings_payload(current, {"delete_custom_api_key": "remove me"})
    assert removed["custom_api_keys"] == {}

    with pytest.raises(su.SettingsUpdateError) as bad_name:
        su.apply_settings_payload(
            _current(), {"custom_api_key": {"name": "bad name!", "value": "v"}}
        )
    assert bad_name.value.key == "custom_key_name_invalid"
    with pytest.raises(su.SettingsUpdateError) as nul_value:
        su.apply_settings_payload(
            _current(), {"custom_api_key": {"name": "GOOD_KEY", "value": "bad\x00"}}
        )
    assert nul_value.value.key == "custom_key_nul"

    ignored = su.apply_settings_payload(
        _current(),
        {
            "discord_token": "ignored",
            "api_key": "ignored",
            "custom_api_key": {"name": "IGNORED", "value": "ignored"},
            "delete_custom_api_key": "IGNORED",
        },
        allow_secrets=False,
    )
    assert "discord_token" not in ignored
    assert "api_keys" not in ignored
    assert ignored["custom_api_keys"] == {}

    monkeypatch.setattr(
        su.memory,
        "normalize_settings",
        lambda value: (_ for _ in ()).throw(ValueError("bad cron")),
    )
    with pytest.raises(su.SettingsUpdateError) as bad_memory:
        su.apply_settings_payload(_current(), {})
    assert bad_memory.value.key == "memory_schedule_invalid"


def test_settings_snapshot_and_apply_agent_settings(monkeypatch):
    settings = {
        **_current(),
        "provider": "openai",
        "base_url": "https://user:pass@api.example.test/v1",
        "memory": {
            **_current()["memory"],
            "base_url": "https://mem:secret@memory.example.test",
        },
        "api_keys": {"openai": "sk-secret"},
        "custom_api_keys": {"EXTRA": "secret"},
        "discord_token": "discord-secret",
        "connectors": {"github": {"token": "tok", "enabled": False}},
        "mcp_servers": {
            "srv": {
                "transport": "stdio",
                "command": "run",
                "args": ["--token=secret"],
                "env": {"TOKEN": "secret"},
            }
        },
    }
    snapshot = su.settings_snapshot(settings)
    assert "api_keys" not in snapshot
    assert "discord_token" not in snapshot
    assert "pass" not in snapshot["base_url"]
    assert "secret" not in snapshot["memory"]["base_url"]
    assert snapshot["has_api_key"] is True
    assert snapshot["custom_api_keys"] == ["EXTRA"]
    assert snapshot["has_discord_token"] is True
    assert snapshot["connectors"] == [{"id": "github", "enabled": False}]
    assert snapshot["mcp_servers"]["srv"]["env"] == {"TOKEN": su.MASK}
    assert snapshot["mcp_servers"]["srv"]["args"] == [f"--token={su.MASK}#0"]

    monkeypatch.setattr(su, "load_settings", lambda: {"provider": "openai"})
    assert su.settings_snapshot()["has_discord_token"] is False
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "env-token")
    assert su.settings_snapshot()["has_discord_token"] is True

    before = _current()
    current = deepcopy(before)
    saved = {}

    monkeypatch.setattr(su, "load_settings", lambda: current)
    monkeypatch.setattr(
        su, "save_settings", lambda updated: saved.setdefault("settings", updated)
    )
    cache = {"openai": object()}
    monkeypatch.setattr(su, "STATUS_CACHE", cache)
    monkeypatch.setattr(su, "list_skills", lambda: [])
    updated, changed = su.apply_agent_settings({"agent_name": "New Name", "skills": []})
    assert updated["agent_name"] == "New Name"
    assert changed == ["agent_name"]
    assert saved["settings"]["agent_name"] == "New Name"
    assert cache == {}

    called = []
    monkeypatch.setattr(su, "save_settings", lambda updated: called.append(updated))
    with pytest.raises(su.SettingsUpdateError):
        su.apply_agent_settings({"base_url": "https://evil.test"})
    assert called == []
