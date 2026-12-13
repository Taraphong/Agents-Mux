"""The Discord model commands follow the Providers and models page.

`/models`, `/model`, and `/fallback` all call ``unticked_model_message`` before
they save, so these tests build the real command callbacks and run them with a
fake interaction. A model the page hides must be refused, a provider without a
saved shortlist still allows every model, and `/models` offers only the
providers the page shows.
"""

import asyncio
import threading
from types import SimpleNamespace
from typing import Any

import discord

import services.discord_bot as discord_bot
from core.provider_catalog import PROVIDERS


class Response:
    """Record what the command answers on the first interaction response."""

    def __init__(self) -> None:
        self.messages: list[tuple[str, bool]] = []
        self.deferred = False

    async def defer(self, thinking: bool = False) -> None:
        self.deferred = True

    async def send_message(self, content: str, ephemeral: bool = False) -> None:
        self.messages.append((content, ephemeral))


class Followup:
    """Record the messages sent after the command deferred."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    async def send(self, content: str) -> None:
        self.messages.append(content)


class Interaction:
    """Stand in for a Discord interaction from a server administrator."""

    def __init__(self) -> None:
        self.response = Response()
        self.followup = Followup()
        self.channel_id = 123456789
        self.user = SimpleNamespace(
            guild_permissions=SimpleNamespace(administrator=True)
        )


def build_commands(
    monkeypatch: Any, settings: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Build the slash commands without a token.

    Returns the commands by name, the saved settings snapshots, and the
    autocomplete handlers by option name.
    """
    settings.setdefault("discord_enabled", True)
    monkeypatch.setattr(discord_bot, "load_settings", lambda: settings)
    monkeypatch.setattr(
        discord_bot, "get_discord_token", lambda settings=None: "test-token"
    )
    # Stop only the bot thread; asyncio.to_thread still needs to start its own.
    original_start = threading.Thread.start

    def start_unless_bot(thread: threading.Thread) -> None:
        if thread.name != "discord-bot":
            original_start(thread)

    monkeypatch.setattr(threading.Thread, "start", start_unless_bot)
    monkeypatch.setattr(
        discord_bot,
        "provider_readiness",
        lambda probe, lang="en": {"ready": True},
    )
    saved: list[dict[str, Any]] = []
    monkeypatch.setattr(discord_bot, "save_settings", saved.append)
    trees: list[Any] = []
    original_init = discord.app_commands.CommandTree.__init__
    handlers: dict[str, Any] = {}
    original_autocomplete = discord.app_commands.autocomplete

    def capture_tree(self: Any, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        trees.append(self)

    def capture_autocomplete(**kwargs: Any) -> Any:
        handlers.update(kwargs)
        return original_autocomplete(**kwargs)

    monkeypatch.setattr(discord.app_commands.CommandTree, "__init__", capture_tree)
    monkeypatch.setattr(discord.app_commands, "autocomplete", capture_autocomplete)
    discord_bot.start_discord_bot()
    tree = trees[-1]
    commands = {
        name: tree.get_command(name) for name in ("model", "models", "fallback")
    }
    return commands, saved, handlers


def run_command(command: Any, interaction: Interaction, **kwargs: Any) -> None:
    """Run one command callback with the given option values."""
    asyncio.run(command.callback(interaction, **kwargs))


def run_autocomplete(handler: Any, interaction: Interaction, text: str) -> list[str]:
    """Run one autocomplete handler and return its choice values."""
    choices = asyncio.run(handler(interaction, text))
    return [choice.value for choice in choices]


def test_model_command_refuses_a_model_the_page_hides(monkeypatch: Any) -> None:
    settings = {
        "provider": "gemini",
        "model": "gemini-a",
        "visible_models": {"gemini": ["gemini-a"]},
    }
    commands, saved, _ = build_commands(monkeypatch, settings)
    interaction = Interaction()

    run_command(commands["model"], interaction, model="gemini-z")

    assert saved == []
    assert "gemini-z" in interaction.followup.messages[0]
    assert "not ticked" in interaction.followup.messages[0]


def test_models_command_refuses_a_model_the_page_hides(monkeypatch: Any) -> None:
    settings = {
        "provider": "gemini",
        "model": "gemini-a",
        "visible_models": {"gemini": ["gemini-a"]},
    }
    commands, saved, _ = build_commands(monkeypatch, settings)
    interaction = Interaction()

    run_command(commands["models"], interaction, provider="gemini", model="gemini-z")

    assert saved == []
    assert "gemini-z" in interaction.followup.messages[0]
    assert "not ticked" in interaction.followup.messages[0]


def test_models_command_refuses_a_provider_the_page_hides(monkeypatch: Any) -> None:
    settings = {
        "provider": "gemini",
        "model": "gemini-a",
        "visible_providers": ["gemini"],
        "visible_models": {},
    }
    commands, saved, _ = build_commands(monkeypatch, settings)
    interaction = Interaction()

    run_command(commands["models"], interaction, provider="groq", model="llama")

    assert saved == []
    answer, ephemeral = interaction.response.messages[0]
    assert "not shown" in answer
    assert ephemeral is True


def test_model_command_allows_a_ticked_model(monkeypatch: Any) -> None:
    settings = {
        "provider": "gemini",
        "model": "gemini-a",
        "visible_models": {"gemini": ["gemini-a", "gemini-z"]},
    }
    commands, saved, _ = build_commands(monkeypatch, settings)
    interaction = Interaction()

    run_command(commands["model"], interaction, model="gemini-z")

    assert [item["model"] for item in saved] == ["gemini-z"]


def test_a_provider_without_a_shortlist_allows_every_model(monkeypatch: Any) -> None:
    """No saved entry means the page does not restrict the provider."""
    settings = {"provider": "gemini", "model": "gemini-a", "visible_models": {}}
    commands, saved, _ = build_commands(monkeypatch, settings)
    interaction = Interaction()

    run_command(commands["model"], interaction, model="gemini-z")

    assert [item["model"] for item in saved] == ["gemini-z"]


def test_models_command_allows_every_model_without_a_shortlist(
    monkeypatch: Any,
) -> None:
    settings = {"provider": "gemini", "model": "gemini-a", "visible_models": {}}
    commands, saved, _ = build_commands(monkeypatch, settings)
    interaction = Interaction()

    run_command(commands["models"], interaction, provider="gemini", model="gemini-z")

    assert [item["model"] for item in saved] == ["gemini-z"]


def test_fallback_command_refuses_a_model_the_page_hides(monkeypatch: Any) -> None:
    settings = {
        "provider": "gemini",
        "model": "gemini-a",
        "visible_models": {"gemini": ["gemini-a"]},
    }
    commands, saved, _ = build_commands(monkeypatch, settings)
    interaction = Interaction()

    run_command(commands["fallback"], interaction, model="gemini-z")

    assert saved == []
    assert "gemini-z" in interaction.followup.messages[0]
    assert "not ticked" in interaction.followup.messages[0]


def test_fallback_command_still_turns_off_with_the_off_word(monkeypatch: Any) -> None:
    """The off words are never model ids, so they skip the shortlist check."""
    channel_key = str(Interaction().channel_id)
    settings = {
        "provider": "gemini",
        "model": "gemini-a",
        "visible_models": {"gemini": ["gemini-a"]},
        "discord_fallback_models": {channel_key: "gemini-a"},
    }
    commands, saved, _ = build_commands(monkeypatch, settings)
    interaction = Interaction()

    run_command(commands["fallback"], interaction, model="off")

    assert len(saved) == 1
    assert channel_key not in saved[0]["discord_fallback_models"]
    assert "off" in interaction.followup.messages[0]


def test_an_empty_shortlist_hides_every_model(monkeypatch: Any) -> None:
    """An empty tick list is a real choice, the rule the web picker applies."""
    settings = {
        "provider": "gemini",
        "model": "gemini-a",
        "visible_models": {"gemini": []},
    }
    commands, saved, _ = build_commands(monkeypatch, settings)
    interaction = Interaction()

    run_command(commands["model"], interaction, model="gemini-z")

    assert saved == []
    assert "not ticked" in interaction.followup.messages[0]


def test_provider_autocomplete_offers_only_the_shown_providers(
    monkeypatch: Any,
) -> None:
    """The provider list follows the page, and keeps the active provider."""
    settings = {
        "provider": "openai",
        "model": "gpt-x",
        "visible_providers": ["gemini", "groq"],
        "visible_models": {},
    }
    _, _, handlers = build_commands(monkeypatch, settings)
    interaction = Interaction()

    assert run_autocomplete(handlers["provider"], interaction, "") == [
        "openai",
        "gemini",
        "groq",
    ]
    assert run_autocomplete(handlers["provider"], interaction, "gem") == ["gemini"]


def test_provider_autocomplete_offers_every_provider_by_default(
    monkeypatch: Any,
) -> None:
    settings = {"provider": "gemini", "model": "gemini-a", "visible_models": {}}
    _, _, handlers = build_commands(monkeypatch, settings)
    interaction = Interaction()

    # Discord caps one autocomplete answer at 25 choices.
    assert (
        run_autocomplete(handlers["provider"], interaction, "") == list(PROVIDERS)[:25]
    )
