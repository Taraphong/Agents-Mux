"""The legacy api_key migration must write normalized settings, under the lock.

The old single key slot is moved on load. Writing the file inside the migration
would store raw custom keys and an unclamped update block, so the write happens
after normalization instead.
"""

import json
import threading
import time

import pytest

import core.settings as settings_module


@pytest.fixture()
def settings_file(tmp_path, monkeypatch):
    path = tmp_path / ".app-settings.json"
    monkeypatch.setattr(settings_module, "SETTINGS_FILE", path)
    monkeypatch.setattr(
        settings_module, "SETTINGS_KEY_FILE", tmp_path / ".settings.key"
    )
    monkeypatch.setattr(settings_module, "forget_model_names", lambda: None)
    return path


def test_legacy_key_migration_writes_normalized_settings(settings_file):
    settings_file.write_text(
        json.dumps(
            {
                "api_key": "sk-legacy",
                "provider": "gemini",
                "custom_api_keys": {"1bad": "x", "GOOD_KEY": "  y  "},
                "update": {"auto_check": "yes", "idle_minutes": 99999},
            }
        ),
        encoding="utf-8",
    )

    loaded = settings_module.load_settings()

    assert loaded["api_keys"] == {"gemini": "sk-legacy"}
    assert loaded["custom_api_keys"] == {"GOOD_KEY": "y"}
    stored = json.loads(settings_file.read_text(encoding="utf-8"))
    assert "api_key" not in stored
    assert stored["api_keys"]["gemini"].startswith("enc:v1:")
    assert "sk-legacy" not in json.dumps(stored)
    assert stored["custom_api_keys"]["GOOD_KEY"].startswith("enc:v1:")
    assert "GOOD_KEY" in json.dumps(stored)
    assert stored["update"] == {"auto_check": True, "idle_minutes": 1440}


def test_load_does_not_rewrite_an_already_migrated_file(settings_file):
    settings_file.write_text(
        json.dumps({"api_keys": {"openai": "k"}}), encoding="utf-8"
    )
    settings_module.load_settings()
    stored_text = settings_file.read_text(encoding="utf-8")
    stored = json.loads(stored_text)
    assert stored["api_keys"]["openai"].startswith("enc:v1:")
    assert settings_module.load_settings()["api_keys"]["openai"] == "k"
    assert settings_file.read_text(encoding="utf-8") == stored_text


def test_connector_tokens_are_encrypted_and_decrypted(settings_file):
    original = {
        **settings_module.DEFAULT_SETTINGS,
        "connectors": {"github": {"token": "ghp-secret", "enabled": True}},
    }
    settings_module.save_settings(original)

    stored = settings_file.read_text(encoding="utf-8")
    assert "ghp-secret" not in stored
    assert "enc:v1:" in stored
    assert (
        settings_module.load_settings()["connectors"]["github"]["token"] == "ghp-secret"
    )


def test_a_stored_agent_mode_switch_is_dropped_on_load(settings_file):
    # Agent mode is chosen by the page now. An older file still loads, and its
    # retired switch must not survive into the next save.
    settings_file.write_text(
        json.dumps({"agent_mode": True, "agent_name": "Mux"}), encoding="utf-8"
    )

    loaded = settings_module.load_settings()

    assert "agent_mode" not in loaded
    assert loaded["agent_name"] == "Mux"


def test_save_settings_is_reentrant_under_the_lock(settings_file):
    # /api/settings already holds SETTINGS_LOCK when it saves, so save_settings
    # must take the same (re-entrant) lock without deadlocking the caller.
    with settings_module.SETTINGS_LOCK:
        settings_module.save_settings({"agent_name": "Mux"})
    assert json.loads(settings_file.read_text(encoding="utf-8"))["agent_name"] == "Mux"


def test_migration_does_not_overwrite_a_concurrent_save(settings_file, monkeypatch):
    # The migration reads the file before it writes the normalized settings. If
    # that read and write are not under SETTINGS_LOCK, a save that lands between
    # them is replaced by the migration's stale snapshot.
    settings_file.write_text(
        json.dumps({"api_key": "sk-legacy", "agent_name": "old"}),
        encoding="utf-8",
    )
    real_migrate = settings_module.migrate_legacy_api_key
    inside_migration = threading.Event()
    release_migration = threading.Event()

    def slow_migrate(settings):
        result = real_migrate(settings)
        inside_migration.set()
        assert release_migration.wait(5), "the migration was not released"
        return result

    monkeypatch.setattr(settings_module, "migrate_legacy_api_key", slow_migrate)

    saved = []

    def concurrent_save():
        assert inside_migration.wait(5), "the migration never started"
        settings_module.save_settings(
            {
                **settings_module.DEFAULT_SETTINGS,
                "agent_name": "new",
                "api_keys": {"openai": "k"},
            }
        )
        saved.append(True)

    def release_after_the_writer_reaches_the_lock():
        assert inside_migration.wait(5), "the migration never started"
        # Give the writer time to reach save_settings. While load_settings holds
        # the lock it blocks there; without the lock it writes first and the
        # migration then overwrites it.
        time.sleep(0.25)
        release_migration.set()

    writer = threading.Thread(target=concurrent_save)
    releaser = threading.Thread(target=release_after_the_writer_reaches_the_lock)
    writer.start()
    releaser.start()
    try:
        settings_module.load_settings()
    finally:
        release_migration.set()
    writer.join(5)
    releaser.join(5)
    assert not writer.is_alive() and not releaser.is_alive()
    assert saved == [True]
    stored = json.loads(settings_file.read_text(encoding="utf-8"))
    assert stored["agent_name"] == "new"


def test_empty_api_key_map_does_not_discard_legacy_key():
    settings = {"api_keys": {}, "api_key": "sk-real-123", "provider": "openai"}
    assert settings_module.migrate_legacy_api_key(settings) is True
    assert settings["api_keys"] == {"openai": "sk-real-123"}
    assert "api_key" not in settings


def test_existing_provider_key_wins_over_legacy_key():
    settings = {
        "api_keys": {"openai": "new-key"},
        "api_key": "old-key",
        "provider": "openai",
    }
    assert settings_module.migrate_legacy_api_key(settings) is False
    assert settings["api_keys"] == {"openai": "new-key"}
    assert "api_key" not in settings


def test_another_providers_key_does_not_block_the_current_providers_migration():
    settings = {
        "api_keys": {"gemini": "gemini-key"},
        "api_key": "sk-openai",
        "provider": "openai",
    }
    assert settings_module.migrate_legacy_api_key(settings) is True
    assert settings["api_keys"] == {"gemini": "gemini-key", "openai": "sk-openai"}
    assert "api_key" not in settings


def test_a_blank_provider_slot_is_filled_from_the_legacy_key():
    settings = {
        "api_keys": {"openai": "   "},
        "api_key": "sk-real-123",
        "provider": "openai",
    }
    assert settings_module.migrate_legacy_api_key(settings) is True
    assert settings["api_keys"] == {"openai": "sk-real-123"}
    assert "api_key" not in settings
