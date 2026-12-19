"""Smoke tests for the Flask application object.

These guard the app.py refactor: whatever module a helper moves to, ``app`` must
still expose the same Flask application, the same blueprints and the same core
pages.
"""

import pytest


@pytest.fixture()
def app_module(monkeypatch):
    monkeypatch.setenv("AI_WEB_ENABLE_SCHEDULER", "0")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    import app

    return app


def test_project_root_is_the_repository():
    from pathlib import Path

    from core.config import PROJECT_ROOT

    assert PROJECT_ROOT == Path(__file__).resolve().parents[1]


def test_flask_app_exists(app_module):
    from flask import Flask

    assert isinstance(app_module.app, Flask)


def test_page_blueprints_are_registered(app_module):
    assert {"index", "pair"} <= set(app_module.app.blueprints)


def test_core_pages_are_routed(app_module):
    rules = {rule.rule for rule in app_module.app.url_map.iter_rules()}
    assert "/" in rules
    assert "/pair" in rules


def test_api_route_is_routed(app_module):
    rules = {rule.rule for rule in app_module.app.url_map.iter_rules()}
    assert any(rule.startswith("/api/") for rule in rules)


def test_index_component_assets_are_served_from_disk(app_module):
    client = app_module.app.test_client()
    for filename in (
        "modules/api.js",
        "modules/chat.js",
        "modules/history.js",
        "modules/i18n.js",
        "modules/settings.js",
        "modules/schedules.js",
        "modules/work-offer.js",
        "styles/chat.css",
        "styles/settings.css",
        "styles/history.css",
    ):
        response = client.get(f"/templates/index/{filename}")
        assert response.status_code == 200, filename
        assert response.data, filename


def test_asset_cache_is_immutable_only_for_the_current_mtime(app_module):
    from core.config import ASSET_CACHE_CONTROL, TEMPLATES_ROOT

    client = app_module.app.test_client()
    mtime = (TEMPLATES_ROOT / "index" / "styles" / "settings.css").stat().st_mtime_ns

    versioned = client.get(f"/templates/index/styles/settings.css?v={mtime}")
    assert versioned.status_code == 200
    assert versioned.headers["Cache-Control"] == ASSET_CACHE_CONTROL

    # Nested imports (@import, ES modules) have no current mtime in their URL,
    # so a deploy must reach browsers that already cached the file.
    for query in ("", "?v=0", f"?v={mtime + 1}", "?v=not-a-number"):
        response = client.get(f"/templates/index/styles/settings.css{query}")
        assert response.status_code == 200, query
        assert response.headers["Cache-Control"] == "no-cache", query


def test_index_page_loads_javascript_as_an_es_module():
    from core.config import TEMPLATES_ROOT

    html = (TEMPLATES_ROOT / "index" / "index.html").read_text(encoding="utf-8")
    assert '<script type="module"' in html


def test_index_module_graph_loads_through_the_asset_route(app_module):
    from core.index_readiness import IndexReadinessError, check_index_modules

    client = app_module.app.test_client()

    def fetch(path):
        response = client.get(path)
        if response.status_code != 200:
            raise IndexReadinessError(f"{path}: HTTP {response.status_code}")
        return response.get_data(as_text=True)

    checked = check_index_modules(fetch)
    assert "/templates/index/modules/bootstrap-page.js" in checked
    assert len(checked) > 10


def test_error_notices_use_an_accessible_in_page_alert_dialog():
    from core.config import TEMPLATES_ROOT

    source = (TEMPLATES_ROOT / "index" / "modules" / "ui-utils.js").read_text(
        encoding="utf-8"
    )
    assert 'setAttribute("role", "alertdialog")' in source
    assert 'setAttribute("aria-modal", "true")' in source
    assert 'setAttribute("aria-describedby", "app-error-dialog-message")' in source
    assert "closeButton.focus();" in source
