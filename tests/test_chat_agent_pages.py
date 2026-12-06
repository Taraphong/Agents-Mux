"""The plain chat page and the agent workspace.

Both pages render the same chat surface with a page mode, so these tests pin the
two routes and the history kind that keeps their sidebars apart: a conversation
saved by one page must never appear in the other page's list.
"""

import os

import pytest
from flask import Flask

import routes.index as index_routes
from core import history as history_module
from core.config import TEMPLATES_ROOT


@pytest.fixture()
def page_client(tmp_path, monkeypatch):
    """Serve both pages from a temporary history folder with no web auth.

    The route that lists conversations and the store that writes them each keep
    their own binding of the folder, so both are pointed at the same temporary
    one; the real history folder is never read or written.
    """
    history_root = tmp_path / "history"
    history_root.mkdir()
    history_text = os.path.normpath(os.path.realpath(str(history_root)))
    monkeypatch.setattr(index_routes, "HISTORY_ROOT", history_root)
    monkeypatch.setattr(history_module, "HISTORY_ROOT", history_root)
    monkeypatch.setattr(history_module, "HISTORY_ROOT_TEXT", history_text)
    monkeypatch.setattr(
        history_module, "HISTORY_LOCK_FILE", history_root / ".history.lock"
    )

    app = Flask(__name__, template_folder=str(TEMPLATES_ROOT))
    # A real server injects this helper; the page only needs a URL for its CSS.
    app.jinja_env.globals["asset_url"] = lambda page, filename: (
        f"/templates/{page}/{filename}"
    )
    app.register_blueprint(index_routes.index_bp)
    return app.test_client()


def page_mode(response) -> str:
    """Return the page mode the rendered page declared on its body tag."""
    body = response.data.decode("utf-8")
    marker = 'data-page-mode="'
    start = body.index(marker) + len(marker)
    return body[start : body.index('"', start)]


def save_conversation(page_client, title: str, kind: str, content: str = "hello"):
    """Store one conversation the way a page does when its first turn is saved."""
    return page_client.post(
        "/api/history",
        json={
            "title": title,
            "kind": kind,
            "messages": [{"role": "user", "content": content}],
        },
    )


def listed_titles(page_client, kind: str) -> list[str]:
    """Return the conversation titles one page's sidebar would render."""
    response = page_client.get(f"/api/history?kind={kind}")
    assert response.status_code == 200
    return [item["title"] for item in response.get_json()["items"]]


def test_the_chat_page_runs_in_plain_chat_mode(page_client):
    response = page_client.get("/")

    assert response.status_code == 200
    assert page_mode(response) == "chat"


def test_the_agents_page_runs_in_agent_mode(page_client):
    response = page_client.get("/agents")

    assert response.status_code == 200
    assert page_mode(response) == "agent"


def test_each_page_lists_only_its_own_conversations(page_client):
    assert save_conversation(page_client, "Plain turn", "chat").status_code == 200
    assert save_conversation(page_client, "Agent turn", "agent").status_code == 200

    assert listed_titles(page_client, "chat") == ["Plain turn"]
    assert listed_titles(page_client, "agent") == ["Agent turn"]


def test_a_conversation_saved_without_a_kind_belongs_to_plain_chat(page_client):
    # Records written before the split carry no kind and must stay on the chat
    # page instead of disappearing from both lists.
    assert save_conversation(page_client, "Legacy turn", "").status_code == 200

    assert listed_titles(page_client, "chat") == ["Legacy turn"]
    assert listed_titles(page_client, "agent") == []
