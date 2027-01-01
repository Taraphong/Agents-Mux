"""Connector storage, masking and failure flags in core.connectors."""

import pytest

from core import connectors
from core.settings import CONNECTOR_TOKEN_LIMIT


@pytest.fixture()
def settings_store(monkeypatch):
    """Run connector writes against a dict instead of the settings file."""
    store = {"provider": "openai", "connectors": {}}
    published: list[str] = []

    def load():
        return {
            key: (dict(value) if isinstance(value, dict) else value)
            for key, value in store.items()
        }

    def save(data):
        store.clear()
        store.update(data)

    monkeypatch.setattr(connectors, "load_settings", load)
    monkeypatch.setattr(connectors, "save_settings", save)
    monkeypatch.setattr(
        connectors, "publish_live_change", lambda topic: published.append(topic)
    )
    connectors._failed_connectors.clear()
    yield store, published
    connectors._failed_connectors.clear()


def test_connector_payload_never_includes_tokens(settings_store):
    store, _ = settings_store
    store["connectors"] = {
        "github": {"token": "ghp_secret_token_value", "enabled": True},
        "slack": {"token": "xoxb-secret", "enabled": False},
    }

    payload = connectors.connector_payload(store)

    by_id = {item["id"]: item for item in payload}
    assert len(payload) == len(connectors.CONNECTOR_CATALOG)
    assert by_id["github"]["connected"] is True
    assert by_id["github"]["enabled"] is True
    assert by_id["slack"]["connected"] is True
    assert by_id["slack"]["enabled"] is False
    assert by_id["notion"]["connected"] is False
    assert by_id["notion"]["enabled"] is False
    assert "ghp_secret_token_value" not in str(payload)
    assert all("token" not in item for item in payload)
    assert by_id["github"]["failed"] is False


def test_connector_payload_marks_failed_services(settings_store):
    store, _ = settings_store
    store["connectors"] = {"slack": {"token": "xoxb-secret", "enabled": True}}
    connectors.record_command_result("slack-cli post", False)

    by_id = {item["id"]: item for item in connectors.connector_payload(store)}
    assert by_id["slack"]["failed"] is True
    assert by_id["github"]["failed"] is False
    assert connectors.connector_payload() == connectors.connector_payload(store)


def test_stored_connectors_drops_malformed_entries(settings_store):
    store, _ = settings_store
    store["connectors"] = {
        "github": {"token": "  ghp_ok  ", "enabled": True},
        "slack": {"token": "", "enabled": True},
        "notion": {"token": "has\x00nul", "enabled": True},
        "bad id!": {"token": "x", "enabled": True},
        "linear": "not-a-dict",
    }

    stored = connectors.stored_connectors(store)
    assert stored == {"github": {"token": "ghp_ok", "enabled": True}}


def test_stored_connectors_reads_settings_when_not_given(settings_store):
    store, _ = settings_store
    store["connectors"] = {"github": {"token": "ghp_ok", "enabled": True}}
    assert connectors.stored_connectors() == {
        "github": {"token": "ghp_ok", "enabled": True}
    }


def test_connector_environment_exports_only_enabled_connected_tokens(settings_store):
    store, _ = settings_store
    store["connectors"] = {
        "github": {"token": "ghp_token", "enabled": True},
        "slack": {"token": "xoxb-token", "enabled": False},
    }

    env = connectors.connector_environment(store)

    assert env == {"GITHUB_TOKEN": "ghp_token"}
    assert connectors.connector_environment() == env


def test_save_connector_rejects_unknown_services(settings_store):
    with pytest.raises(LookupError):
        connectors.save_connector("not-a-service", token="x")
    with pytest.raises(LookupError):
        connectors.remove_connector("not-a-service")


def test_save_connector_validates_the_token(settings_store):
    with pytest.raises(ValueError, match="connector_token_invalid"):
        connectors.save_connector("github", token="has\x00nul")
    with pytest.raises(ValueError, match="connector_token_invalid"):
        connectors.save_connector("github", token="x" * (CONNECTOR_TOKEN_LIMIT + 1))
    with pytest.raises(ValueError, match="connector_token_required"):
        connectors.save_connector("github", token="   ")


def test_save_connector_stores_and_masks_the_token(settings_store):
    store, published = settings_store

    item = connectors.save_connector("github", token="  ghp_new_token  ")

    assert item["id"] == "github"
    assert item["connected"] is True
    assert item["enabled"] is True
    assert "token" not in item
    assert store["connectors"]["github"] == {
        "token": "ghp_new_token",
        "enabled": True,
    }
    assert published == ["connectors"]


def test_save_connector_keeps_the_old_token_and_enable_flag(settings_store):
    store, _ = settings_store
    connectors.save_connector("github", token="ghp_original")
    connectors.save_connector("github", enabled=False)

    assert store["connectors"]["github"] == {
        "token": "ghp_original",
        "enabled": False,
    }

    item = connectors.save_connector("github", token="", enabled=True)
    assert item["enabled"] is True
    assert store["connectors"]["github"]["token"] == "ghp_original"


def test_save_connector_clears_a_stored_failure(settings_store):
    store, _ = settings_store
    connectors.record_command_result("slack-cli post", False)
    assert "slack" in connectors._failed_connectors

    connectors.save_connector("slack", token="xoxb-token")

    assert "slack" not in connectors._failed_connectors


def test_save_connector_defaults_new_connectors_to_enabled_with_flag(settings_store):
    store, _ = settings_store
    item = connectors.save_connector("github", token="ghp_token", enabled=False)
    assert item["enabled"] is False
    assert store["connectors"]["github"]["enabled"] is False


def test_remove_connector_deletes_the_token_and_clears_failure(settings_store):
    store, published = settings_store
    connectors.save_connector("github", token="ghp_token")
    connectors.save_connector("slack", token="xoxb-token")
    connectors.record_command_result("github", False)
    published.clear()

    connectors.remove_connector("github")

    assert set(store["connectors"]) == {"slack"}
    assert "github" not in connectors._failed_connectors
    assert published == ["connectors"]


def test_remove_connector_tolerates_a_missing_entry(settings_store):
    store, published = settings_store
    connectors.remove_connector("github")
    assert store["connectors"] == {}
    assert published == ["connectors"]


def test_clear_failure_forgets_one_service(settings_store):
    connectors._failed_connectors.update({"github", "slack"})
    connectors._clear_failure("github")
    assert connectors._failed_connectors == {"slack"}


def test_record_command_result_ignores_empty_commands():
    connectors._failed_connectors.clear()
    connectors.record_command_result("", False)
    connectors.record_command_result(None, True)
    assert connectors._failed_connectors == set()
