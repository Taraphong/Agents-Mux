"""The Discord slash command set and the /skill and /skills behavior."""

import asyncio
import sys
import threading
import types
from typing import Any

import services.discord_bot as discord_bot


EXPECTED_COMMANDS = {
    "help",
    "new",
    "clear",
    "model",
    "models",
    "status",
    "ping",
    "fallback",
    "skill",
    "skills",
}


def _fake_discord_module(
    commands: dict[str, Any], clients: list[Any], autocomplete_handlers: dict[str, Any]
) -> Any:
    class FakeCommandTree:
        def __init__(self, client=None):
            self.client = client

        def command(self, **kwargs):
            def decorator(fn):
                commands[kwargs.get("name")] = fn
                return fn

            return decorator

        async def sync(self, **kwargs):
            return []

        def get_command(self, name):
            return None

    class FakeClient:
        latency = 0.05

        def __init__(self, intents=None):
            self.guilds = []
            self.user = types.SimpleNamespace(id=999)
            clients.append(self)

        async def start(self, token):
            return None

    def autocomplete(*args, **kwargs):
        autocomplete_handlers.update(kwargs)

        def decorator(fn):
            return fn

        return decorator

    module = types.ModuleType("discord")
    module.Intents = types.SimpleNamespace(
        default=lambda: types.SimpleNamespace(message_content=False)
    )
    module.Client = FakeClient
    module.app_commands = types.SimpleNamespace(
        CommandTree=FakeCommandTree, Choice=dict, autocomplete=autocomplete
    )
    module.InteractionType = types.SimpleNamespace(autocomplete="autocomplete")
    return module


class Response:
    def __init__(self) -> None:
        self.messages: list[tuple[str, bool]] = []
        self.deferred = False

    async def defer(self, thinking: bool = False) -> None:
        self.deferred = True

    async def send_message(self, content: str, ephemeral: bool = False) -> None:
        self.messages.append((content, ephemeral))


class Followup:
    def __init__(self) -> None:
        self.messages: list[str] = []

    async def send(self, content: str) -> None:
        self.messages.append(content)


class Interaction:
    channel_id = "42"
    channel = types.SimpleNamespace(name="general")
    user = types.SimpleNamespace(
        id=7, guild_permissions=types.SimpleNamespace(administrator=True)
    )

    def __init__(self) -> None:
        self.response = Response()
        self.followup = Followup()


class FakeMessage:
    def __init__(self, content: str) -> None:
        self.author = types.SimpleNamespace(
            id=7,
            bot=False,
            guild_permissions=types.SimpleNamespace(administrator=True),
        )
        self.content = content
        self.mentions = []
        self.guild = None
        self.channel = types.SimpleNamespace(id="42", name="general")
        self.replies: list[str] = []

    async def reply(self, content: str, mention_author: bool = False) -> None:
        self.replies.append(content)


def build_bot(monkeypatch: Any) -> dict[str, Any]:
    settings: dict[str, Any] = {
        "provider": "openai",
        "model": "gpt-4.1-mini",
        "discord_enabled": True,
        "discord_prefix": "!ai",
    }
    commands: dict[str, Any] = {}
    clients: list[Any] = []
    autocomplete_handlers: dict[str, Any] = {}
    monkeypatch.setitem(
        sys.modules,
        "discord",
        _fake_discord_module(commands, clients, autocomplete_handlers),
    )
    monkeypatch.setattr(discord_bot, "load_settings", lambda: dict(settings))
    monkeypatch.setattr(discord_bot, "get_discord_token", lambda settings=None: "tok")
    monkeypatch.setattr(
        discord_bot, "list_skills", lambda: [{"name": "tester"}, {"name": "Reviewer"}]
    )
    monkeypatch.setattr(
        discord_bot,
        "build_system_prompt",
        lambda current, messages, commands_enabled=False: "sys",
    )
    monkeypatch.setattr(
        discord_bot, "clean_messages", lambda messages, current: messages
    )
    monkeypatch.setattr(discord_bot, "save_discord_turn", lambda *args: None)
    monkeypatch.setattr(discord_bot, "log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(discord_bot, "schedule_model_list_refresh", lambda *args: None)
    monkeypatch.setattr(discord_bot, "DISCORD_CONTEXTS", {})
    monkeypatch.setattr(discord_bot, "DISCORD_CONVERSATION_IDS", {})
    monkeypatch.setattr(discord_bot, "DISCORD_PENDING_SKILLS", {})
    original_start = threading.Thread.start

    def start_unless_bot(thread: threading.Thread) -> None:
        if thread.name != "discord-bot":
            original_start(thread)

    monkeypatch.setattr(threading.Thread, "start", start_unless_bot)
    discord_bot.start_discord_bot()
    return {
        "client": clients[-1],
        "commands": commands,
        "autocomplete": autocomplete_handlers,
        "settings": settings,
    }


def test_the_discord_slash_commands_are_exactly_the_supported_set(
    monkeypatch: Any,
) -> None:
    bot = build_bot(monkeypatch)

    assert set(bot["commands"]) == EXPECTED_COMMANDS


def test_skill_autocomplete_suggests_matching_skills(monkeypatch: Any) -> None:
    bot = build_bot(monkeypatch)
    handler = bot["autocomplete"]["name"]

    choices = asyncio.run(handler(Interaction(), "rev"))
    assert [choice["value"] for choice in choices] == ["Reviewer"]

    choices = asyncio.run(handler(Interaction(), ""))
    assert [choice["value"] for choice in choices] == ["tester", "Reviewer"]


def test_skills_command_lists_available_skills(monkeypatch: Any) -> None:
    bot = build_bot(monkeypatch)
    interaction = Interaction()

    asyncio.run(bot["commands"]["skills"](interaction))

    sent = "\n".join(interaction.followup.messages)
    assert "/skill tester" in sent
    assert "/skill Reviewer" in sent


def test_skill_command_refuses_an_unknown_skill(monkeypatch: Any) -> None:
    bot = build_bot(monkeypatch)
    interaction = Interaction()

    asyncio.run(bot["commands"]["skill"](interaction, "missing"))

    answer, ephemeral = interaction.response.messages[0]
    assert "missing" in answer
    assert ephemeral is True


def test_skill_command_sets_a_pending_skill_for_the_next_message(
    monkeypatch: Any,
) -> None:
    bot = build_bot(monkeypatch)
    interaction = Interaction()

    asyncio.run(bot["commands"]["skill"](interaction, "reviewer"))

    assert discord_bot.DISCORD_PENDING_SKILLS["42"] == "Reviewer"
    assert "Reviewer" in interaction.response.messages[0][0]


def test_skill_command_with_a_prompt_applies_the_skill_only_that_turn(
    monkeypatch: Any,
) -> None:
    bot = build_bot(monkeypatch)
    seen_settings: list[dict[str, Any]] = []

    def call_provider(messages: list[dict[str, Any]], settings: dict[str, Any]):
        seen_settings.append(dict(settings))
        return "answer", {}

    monkeypatch.setattr(discord_bot, "call_provider", call_provider)
    interaction = Interaction()

    asyncio.run(bot["commands"]["skill"](interaction, "tester", "run the checks"))

    assert seen_settings[0]["skills"] == ["tester"]
    assert discord_bot.DISCORD_PENDING_SKILLS == {}
    assert interaction.followup.messages == ["answer"]


def test_a_pending_skill_applies_to_one_message_then_clears(monkeypatch: Any) -> None:
    bot = build_bot(monkeypatch)
    seen_settings: list[dict[str, Any]] = []

    def call_provider(messages: list[dict[str, Any]], settings: dict[str, Any]):
        seen_settings.append(dict(settings))
        return "answer", {}

    monkeypatch.setattr(discord_bot, "call_provider", call_provider)
    discord_bot.DISCORD_PENDING_SKILLS["42"] = "tester"

    asyncio.run(bot["client"].on_message(FakeMessage("first")))
    asyncio.run(bot["client"].on_message(FakeMessage("second")))

    assert seen_settings[0]["skills"] == ["tester"]
    assert "skills" not in seen_settings[1]
    assert discord_bot.DISCORD_PENDING_SKILLS == {}


def test_clear_drops_the_pending_skill(monkeypatch: Any) -> None:
    bot = build_bot(monkeypatch)
    discord_bot.DISCORD_PENDING_SKILLS["42"] = "tester"
    interaction = Interaction()

    asyncio.run(bot["commands"]["clear"](interaction))

    assert discord_bot.DISCORD_PENDING_SKILLS == {}
