"""Extra coverage for Discord bot lifecycle, commands, agent turns and music."""

import asyncio
import sys
import threading
import types
from typing import Any

import pytest
import requests

import services.discord_bot as discord_bot
from services.discord_music import MusicError, Track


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
    def __init__(self, content: str, *, author_id: int = 7, guild: Any = None) -> None:
        self.author = types.SimpleNamespace(
            id=author_id,
            bot=False,
            guild_permissions=types.SimpleNamespace(administrator=True),
        )
        self.content = content
        self.mentions: list[Any] = []
        self.guild = guild
        self.channel = types.SimpleNamespace(id="42", name="general")
        self.replies: list[str] = []

    async def reply(self, content: str, mention_author: bool = False) -> None:
        self.replies.append(content)


class FakeVoiceChannel:
    def __init__(self, channel_id: int = 100) -> None:
        self.id = channel_id
        self.name = "music"
        self.connect_error: Exception | None = None
        self.connect_result: Any = None
        self.connect_calls = 0

    async def connect(self) -> Any:
        self.connect_calls += 1
        if self.connect_error is not None:
            raise self.connect_error
        return self.connect_result


class FakeVoiceClient:
    def __init__(self) -> None:
        self.channel = types.SimpleNamespace(id=100, name="music")
        self.connected = True
        self.playing = False
        self.paused = False
        self.source: Any = None
        self.after: Any = None
        self.disconnected = False
        self.move_error: Exception | None = None
        self.moved_to: list[Any] = []
        self.disconnect_error: Exception | None = None
        self.stop_calls = 0

    def is_connected(self) -> bool:
        return self.connected

    def is_playing(self) -> bool:
        return self.playing and not self.paused

    def is_paused(self) -> bool:
        return self.paused

    def play(self, source: Any, after: Any = None) -> None:
        self.source = source
        self.after = after
        self.playing = True
        self.paused = False

    def pause(self) -> None:
        if self.playing:
            self.paused = True

    def resume(self) -> None:
        self.paused = False

    def stop(self) -> None:
        self.stop_calls += 1
        self.playing = False
        self.paused = False
        self.source = None

    async def move_to(self, channel: Any) -> None:
        if self.move_error is not None:
            raise self.move_error
        self.channel = channel
        self.moved_to.append(channel)

    async def disconnect(self) -> None:
        if self.disconnect_error is not None:
            raise self.disconnect_error
        self.connected = False
        self.disconnected = True


class BotEnv:
    def __init__(self, commands, clients, trees, autocomplete, settings):
        self.client = clients[-1]
        self.commands = commands
        self.tree = trees[-1]
        self.autocomplete = autocomplete
        self.settings = settings
        self.clients = clients


def build_bot(monkeypatch: Any, **setting_overrides: Any) -> BotEnv:
    settings: dict[str, Any] = {
        "provider": "openai",
        "model": "gpt-4.1-mini",
        "discord_enabled": True,
        "discord_prefix": "!ai",
    }
    settings.update(setting_overrides)
    commands: dict[str, Any] = {}
    clients: list[Any] = []
    trees: list[Any] = []
    autocomplete: dict[str, Any] = {}

    class FakeCommandTree:
        def __init__(self, client=None):
            self.client = client
            self.synced: list[dict[str, Any]] = []
            self.cleared: list[dict[str, Any]] = []
            trees.append(self)

        def command(self, **kwargs):
            def decorator(fn):
                commands[kwargs.get("name")] = fn
                return fn

            return decorator

        async def sync(self, **kwargs):
            self.synced.append(kwargs)
            return []

        def get_command(self, name):
            return None

        def clear_commands(self, **kwargs):
            self.cleared.append(kwargs)

    class FakeClient:
        latency = 0.05

        def __init__(self, intents=None):
            self.guilds = []
            self.user = types.SimpleNamespace(id=999)
            clients.append(self)

        async def start(self, token):
            return None

    def autocmpl(*args, **kwargs):
        autocomplete.update(kwargs)

        def decorator(fn):
            return fn

        return decorator

    class FakeAudio:
        def __init__(self, source=None, **kwargs):
            self.source = source
            self.kwargs = kwargs
            if "volume" in kwargs:
                self.volume = kwargs["volume"]

    module = types.ModuleType("discord")
    module.Intents = types.SimpleNamespace(
        default=lambda: types.SimpleNamespace(message_content=False)
    )
    module.Client = FakeClient
    module.FFmpegPCMAudio = FakeAudio
    module.PCMVolumeTransformer = FakeAudio
    module.app_commands = types.SimpleNamespace(
        CommandTree=FakeCommandTree, Choice=dict, autocomplete=autocmpl
    )
    module.InteractionType = types.SimpleNamespace(autocomplete="autocomplete")
    monkeypatch.setitem(sys.modules, "discord", module)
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
    # Stop only the bot thread; asyncio.to_thread still needs to start threads.
    original_start = threading.Thread.start

    def start_unless_bot(thread: threading.Thread) -> None:
        if thread.name != "discord-bot":
            original_start(thread)

    monkeypatch.setattr(threading.Thread, "start", start_unless_bot)
    discord_bot.start_discord_bot()
    return BotEnv(commands, clients, trees, autocomplete, settings)


def test_discord_status_reports_enabled_configured_and_connected(monkeypatch):
    monkeypatch.setattr(discord_bot, "load_settings", lambda: {"discord_enabled": True})
    monkeypatch.setattr(discord_bot, "get_discord_token", lambda settings=None: "tok")
    ready_bot = types.SimpleNamespace(is_ready=lambda: True)
    monkeypatch.setattr(discord_bot, "DISCORD_BOT", ready_bot)
    assert discord_bot.discord_status() == {
        "enabled": True,
        "configured": True,
        "connected": True,
    }

    monkeypatch.setattr(discord_bot, "get_discord_token", lambda settings=None: "")
    monkeypatch.setattr(discord_bot, "DISCORD_BOT", None)
    assert discord_bot.discord_status() == {
        "enabled": True,
        "configured": False,
        "connected": False,
    }


def test_stop_discord_bot_ignores_closed_loop_and_runtime_error(monkeypatch):
    class Loop:
        def __init__(self, closed: bool, error: Exception | None = None):
            self.closed = closed
            self.error = error
            self.calls = 0

        def is_closed(self) -> bool:
            return self.closed

        def call_soon_threadsafe(self, callback) -> None:
            self.calls += 1
            if self.error is not None:
                raise self.error

    monkeypatch.setattr(
        discord_bot, "DISCORD_BOT", types.SimpleNamespace(close=lambda: None)
    )
    loop = Loop(closed=False, error=RuntimeError("closed"))
    monkeypatch.setattr(discord_bot, "DISCORD_LOOP", loop)
    discord_bot.stop_discord_bot()
    assert loop.calls == 1

    closed_loop = Loop(closed=True)
    monkeypatch.setattr(discord_bot, "DISCORD_LOOP", closed_loop)
    discord_bot.stop_discord_bot()
    assert closed_loop.calls == 0


def test_start_discord_bot_skips_when_disabled_or_same_token_and_restarts_on_new_token(
    monkeypatch,
):
    monkeypatch.setattr(discord_bot, "get_discord_token", lambda settings=None: "tok")
    monkeypatch.setattr(
        discord_bot, "load_settings", lambda: {"discord_enabled": False}
    )
    discord_bot.start_discord_bot()

    monkeypatch.setattr(discord_bot, "load_settings", lambda: {"discord_enabled": True})
    monkeypatch.setattr(discord_bot, "get_discord_token", lambda settings=None: "")
    discord_bot.start_discord_bot()

    alive = types.SimpleNamespace(is_alive=lambda: True)
    monkeypatch.setattr(discord_bot, "get_discord_token", lambda settings=None: "tok")
    monkeypatch.setattr(discord_bot, "DISCORD_THREAD", alive)
    monkeypatch.setattr(discord_bot, "DISCORD_ACTIVE_TOKEN", "tok")
    discord_bot.start_discord_bot()

    stopped = []
    monkeypatch.setattr(discord_bot, "stop_discord_bot", lambda: stopped.append(True))
    monkeypatch.setattr(discord_bot, "DISCORD_ACTIVE_TOKEN", "old")
    monkeypatch.setitem(sys.modules, "discord", None)
    discord_bot.start_discord_bot()
    assert stopped == [True]


def test_send_discord_schedule_result_validates_channel_and_bot_state(monkeypatch):
    discord_bot.send_discord_schedule_result({"discord_channel_id": ""}, "answer")
    with pytest.raises(ValueError):
        discord_bot.send_discord_schedule_result(
            {"discord_channel_id": "abc"}, "answer"
        )
    monkeypatch.setattr(discord_bot, "DISCORD_BOT", None)
    with pytest.raises(RuntimeError):
        discord_bot.send_discord_schedule_result(
            {"discord_channel_id": "123"}, "answer"
        )


def test_send_discord_schedule_result_fetches_a_missing_channel(monkeypatch):
    sent: list[str] = []
    fetched: list[int] = []

    class Channel:
        async def send(self, content: str) -> None:
            sent.append(content)

    class FakeBot:
        def get_channel(self, channel_id):
            return None

        async def fetch_channel(self, channel_id):
            fetched.append(channel_id)
            return Channel()

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(discord_bot, "DISCORD_BOT", FakeBot())
    monkeypatch.setattr(discord_bot, "DISCORD_LOOP", loop)
    try:
        discord_bot.send_discord_schedule_result(
            {"name": "Job", "discord_channel_id": "456"}, "done"
        )
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)
    assert fetched == [456]
    assert sent and sent[0].startswith("⏰ Job")


def test_music_environment_error_treats_find_spec_errors_as_missing(monkeypatch):
    module = types.SimpleNamespace(FFmpegPCMAudio=object())
    monkeypatch.setattr(discord_bot.shutil, "which", lambda name: "/bin/ffmpeg")
    monkeypatch.setattr(
        discord_bot.importlib.util,
        "find_spec",
        lambda name: (_ for _ in ()).throw(ValueError("bad")),
    )
    error = discord_bot.music_environment_error(module)
    assert error is not None and "PyNaCl" in error

    def spec(name: str):
        if name == "nacl":
            return object()
        raise ImportError("broken")

    monkeypatch.setattr(discord_bot.importlib.util, "find_spec", spec)
    error = discord_bot.music_environment_error(module)
    assert error is not None and "davey" in error


def test_model_listing_falls_back_and_marks_ticked_and_current_models(monkeypatch):
    settings = {
        "provider": "openai",
        "model": "gpt-4.1-mini",
        "visible_models": {"openai": ["gpt-4.1-mini", "gpt-4.1"]},
    }
    monkeypatch.setattr(discord_bot, "load_settings", lambda: settings)
    monkeypatch.setattr(
        discord_bot,
        "list_models",
        lambda provider, settings: (_ for _ in ()).throw(RuntimeError("API down")),
    )
    monkeypatch.setattr(
        discord_bot, "FALLBACK_MODELS", {"openai": ["gpt-4.1", "other"]}
    )
    text = asyncio.run(discord_bot.model_listing("openai"))
    assert "API unavailable" in text
    assert "ticked" in text
    assert "✅ `gpt-4.1-mini`" in text
    assert "`other`" not in text

    settings["visible_models"] = {"gemini": []}
    text = asyncio.run(discord_bot.model_listing("gemini"))
    assert "No models ticked in Settings." in text

    settings["visible_models"] = {}
    monkeypatch.setattr(discord_bot, "FALLBACK_MODELS", {"gemini": []})
    text = asyncio.run(discord_bot.model_listing("gemini"))
    assert "No models available." in text


def test_model_listing_limits_rows_and_remembers_names(monkeypatch):
    settings = {"provider": "openai", "model": "m-99", "visible_models": {}}
    monkeypatch.setattr(discord_bot, "load_settings", lambda: settings)
    names = [f"m-{index}" for index in range(30)]
    remembered: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(
        discord_bot,
        "list_models",
        lambda provider, settings: [{"id": name} for name in names],
    )
    monkeypatch.setattr(
        discord_bot,
        "remember_model_names",
        lambda provider, values: remembered.append((provider, values)),
    )
    text = asyncio.run(discord_bot.model_listing("openai"))
    assert remembered and remembered[0][0] == "openai"
    assert "… +6 more" in text
    assert "✅ `m-99`" in text


def test_models_command_without_model_lists_models(monkeypatch):
    env = build_bot(monkeypatch)
    seen: list[str] = []

    async def fake_listing(provider: str) -> str:
        seen.append(provider)
        return "listing"

    monkeypatch.setattr(discord_bot, "model_listing", fake_listing)
    interaction = Interaction()
    asyncio.run(env.commands["models"](interaction))
    assert seen == ["openai"]
    assert interaction.followup.messages == ["listing"]


def test_new_command_saves_history_and_clears_context(monkeypatch):
    env = build_bot(monkeypatch)
    recorded: dict[str, Any] = {}

    def fake_save_history(record: dict[str, Any]) -> dict[str, Any]:
        recorded.update(record)
        return record

    monkeypatch.setattr(discord_bot, "save_history", fake_save_history)
    discord_bot.DISCORD_CONTEXTS["42"] = ["old"]
    discord_bot.DISCORD_PENDING_SKILLS["42"] = "tester"
    interaction = Interaction()
    asyncio.run(env.commands["new"](interaction))
    assert "42" not in discord_bot.DISCORD_CONTEXTS
    assert "42" not in discord_bot.DISCORD_PENDING_SKILLS
    assert discord_bot.DISCORD_CONVERSATION_IDS["42"] == recorded["id"]
    assert recorded["title"] == "Discord · general"
    assert recorded["messages"] == []
    assert "Started a new chat" in interaction.response.messages[0][0]


def test_model_autocomplete_uses_fallback_on_error_and_filters_ticked(monkeypatch):
    env = build_bot(monkeypatch, visible_models={"openai": ["gpt-4.1"]})
    monkeypatch.setattr(
        discord_bot,
        "model_names_for_autocomplete",
        lambda provider, settings: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    monkeypatch.setattr(
        discord_bot, "FALLBACK_MODELS", {"openai": ["gpt-4.1", "gpt-4o"]}
    )
    interaction = Interaction()
    interaction.namespace = types.SimpleNamespace(
        provider=types.SimpleNamespace(value=None)
    )
    choices = asyncio.run(env.autocomplete["model"](interaction, "gpt"))
    assert [choice["value"] for choice in choices] == ["gpt-4.1"]


def test_ping_help_status_and_fallback_display(monkeypatch):
    env = build_bot(
        monkeypatch,
        provider="openai",
        model="gpt-4.1-mini",
        fallback_enabled=True,
        fallback_model="gpt-4o",
        fallback_provider="openai",
    )
    monkeypatch.setattr(
        discord_bot,
        "provider_readiness",
        lambda probe, lang="en": {"ready": False, "reason": "no key"},
    )
    ping = Interaction()
    asyncio.run(env.commands["ping"](ping))
    assert "Pong!" in ping.response.messages[0][0]

    help_interaction = Interaction()
    asyncio.run(env.commands["help"](help_interaction))
    assert "/play" in help_interaction.response.messages[0][0]

    status = Interaction()
    asyncio.run(env.commands["status"](status))
    assert "no key" in status.followup.messages[0]

    fallback = Interaction()
    asyncio.run(env.commands["fallback"](fallback))
    assert "gpt-4o" in fallback.followup.messages[0]

    env.settings["fallback_enabled"] = False
    fallback_off = Interaction()
    asyncio.run(env.commands["fallback"](fallback_off))
    assert "not configured" in fallback_off.followup.messages[0]


def test_models_command_changes_provider_and_clears_base_url(monkeypatch):
    env = build_bot(monkeypatch, provider="openai", model="gpt-4.1-mini")
    env.settings["base_url"] = "https://old.example"
    saved: list[dict[str, Any]] = []
    monkeypatch.setattr(
        discord_bot, "save_settings", lambda settings: saved.append(settings)
    )
    monkeypatch.setattr(
        discord_bot, "provider_readiness", lambda probe, lang="en": {"ready": True}
    )
    interaction = Interaction()
    asyncio.run(
        env.commands["models"](interaction, provider="gemini", model="gemini-2.5-flash")
    )
    assert saved and saved[0]["provider"] == "gemini"
    assert saved[0]["base_url"] == ""
    assert "Agent changed" in interaction.followup.messages[0]


def test_ask_agent_uses_fallback_model_after_an_http_error(monkeypatch):
    env = build_bot(
        monkeypatch,
        fallback_enabled=True,
        fallback_model="gpt-4o",
        fallback_provider="openai",
    )
    calls: list[dict[str, Any]] = []

    def call_provider(messages, settings):
        calls.append(dict(settings))
        if len(calls) == 1:
            response = requests.Response()
            response.status_code = 503
            raise requests.HTTPError("down", response=response)
        return "fallback answer", {}

    monkeypatch.setattr(discord_bot, "call_provider", call_provider)
    saved: list[Any] = []
    monkeypatch.setattr(
        discord_bot,
        "save_discord_turn",
        lambda conversation_id, title, messages: saved.append(messages),
    )
    message = FakeMessage("hello")
    asyncio.run(env.client.on_message(message))
    assert message.replies == ["fallback answer"]
    assert calls[1]["model"] == "gpt-4o"
    assert saved


def test_ask_agent_channel_fallback_beats_global_fallback(monkeypatch):
    env = build_bot(
        monkeypatch,
        fallback_enabled=True,
        fallback_model="global-model",
        fallback_provider="openai",
        discord_fallback_models={"42": "channel-model"},
    )
    calls: list[str] = []

    def call_provider(messages, settings):
        calls.append(settings["model"])
        if len(calls) == 1:
            response = requests.Response()
            response.status_code = 400
            raise requests.HTTPError("bad", response=response)
        return "ok", {}

    monkeypatch.setattr(discord_bot, "call_provider", call_provider)
    message = FakeMessage("hello")
    asyncio.run(env.client.on_message(message))
    assert calls == ["gpt-4.1-mini", "channel-model"]


def test_ask_agent_rejects_schedule_tool_for_non_admin(monkeypatch):
    env = build_bot(monkeypatch)

    def call_provider(messages, settings):
        return (
            '<tool_call>{"name":"create_schedule","arguments":{"name":"x"}}</tool_call>',
            {},
        )

    monkeypatch.setattr(discord_bot, "call_provider", call_provider)
    call = FakeMessage("!ai remind me")
    call.author.guild_permissions = types.SimpleNamespace(administrator=False)
    asyncio.run(env.client.on_message(call))
    sent = "\n".join(call.replies)
    assert "administrators only" in sent
    assert "<tool_call>" not in sent


def test_ask_agent_runs_an_allowed_schedule_tool_and_confirms(monkeypatch):
    env = build_bot(monkeypatch)
    provider_answers = [
        '<tool_call>{"name":"create_schedule","arguments":{"name":"x"}}</tool_call>',
        "Job created.",
    ]
    tool_calls: list[tuple[str, dict[str, Any], bool]] = []

    def call_provider(messages, settings):
        return provider_answers.pop(0), {}

    def run_local_tool(name, arguments, approved):
        tool_calls.append((name, arguments, approved))
        return {"ok": True, "id": "job-1"}

    monkeypatch.setattr(discord_bot, "call_provider", call_provider)
    monkeypatch.setattr(discord_bot, "run_local_tool", run_local_tool)
    admin = FakeMessage("!ai remind me")
    asyncio.run(env.client.on_message(admin))
    assert admin.replies == ["Job created."]
    assert tool_calls and tool_calls[0][0] == "create_schedule"


def test_on_message_ignores_bot_users_denied_channels_and_mentions(monkeypatch):
    env = build_bot(monkeypatch)
    seen: list[str] = []
    monkeypatch.setattr(
        discord_bot,
        "call_provider",
        lambda messages, settings: (seen.append(messages[-1]["content"]), ("ok", {}))[
            1
        ],
    )
    bot_message = FakeMessage("hello")
    bot_message.author.bot = True
    asyncio.run(env.client.on_message(bot_message))
    assert bot_message.replies == []

    monkeypatch.setattr(discord_bot, "discord_access_allowed", lambda *a: False)
    denied = FakeMessage("!ai hello")
    asyncio.run(env.client.on_message(denied))
    assert denied.replies == []

    monkeypatch.setattr(discord_bot, "discord_access_allowed", lambda *a: True)
    mention = FakeMessage("<@999> hello")
    mention.mentions = [env.client.user]
    asyncio.run(env.client.on_message(mention))
    assert mention.replies == ["ok"]

    empty = FakeMessage("!ai   ")
    asyncio.run(env.client.on_message(empty))
    assert "Type a message" in empty.replies[0]

    other_guild = FakeMessage("plain", guild=types.SimpleNamespace(id=5))
    asyncio.run(env.client.on_message(other_guild))
    assert other_guild.replies == []


def test_ask_agent_reports_provider_failure(monkeypatch):
    env = build_bot(monkeypatch)
    monkeypatch.setattr(
        discord_bot,
        "call_provider",
        lambda messages, settings: (_ for _ in ()).throw(RuntimeError("down")),
    )
    message = FakeMessage("!ai hello")
    asyncio.run(env.client.on_message(message))
    assert "could not be reached" in message.replies[0]


def test_ask_agent_filters_unavailable_skills(monkeypatch):
    env = build_bot(monkeypatch)
    seen: list[list[str]] = []
    monkeypatch.setattr(
        discord_bot,
        "call_provider",
        lambda messages, settings: (
            seen.append(settings.get("skills", [])),
            ("ok", {}),
        )[1],
    )
    message = FakeMessage("!ai hello")
    asyncio.run(env.client.on_message(message))
    assert seen == [[]]


def test_interaction_check_denies_unauthorized_tree_use(monkeypatch):
    env = build_bot(monkeypatch)
    monkeypatch.setattr(discord_bot, "discord_access_allowed", lambda *a: False)
    interaction = Interaction()
    interaction.type = "application_command"
    assert asyncio.run(env.tree.interaction_check(interaction)) is False
    assert interaction.response.messages

    monkeypatch.setattr(discord_bot, "discord_access_allowed", lambda *a: True)
    interaction2 = Interaction()
    assert asyncio.run(env.tree.interaction_check(interaction2)) is True


def test_on_ready_syncs_commands_and_clears_guild_copies(monkeypatch):
    env = build_bot(monkeypatch)
    env.client.guilds = [types.SimpleNamespace(id=1)]
    logs: list[str] = []
    monkeypatch.setattr(
        discord_bot, "log_event", lambda event, message, **kwargs: logs.append(event)
    )
    asyncio.run(env.client.on_ready())
    assert env.tree.synced
    assert env.tree.cleared
    assert "discord.commands" in logs
    assert "discord.connected" in logs

    # A second ready event does not resync or clear already-cleared guilds.
    syncs_before = len(env.tree.synced)
    asyncio.run(env.client.on_ready())
    assert len(env.tree.synced) == syncs_before


def test_on_ready_reports_command_sync_and_guild_cleanup_failures(monkeypatch):
    env = build_bot(monkeypatch)
    env.client.guilds = [types.SimpleNamespace(id=7)]
    logs: list[tuple[str, str]] = []
    monkeypatch.setattr(
        discord_bot,
        "log_event",
        lambda event, message, **kwargs: logs.append((event, message)),
    )

    async def failing_sync(**kwargs):
        if kwargs:
            raise RuntimeError("guild cleanup failed")
        raise RuntimeError("global sync failed")

    monkeypatch.setattr(env.tree, "sync", failing_sync)

    async def fast_sleep(_delay):
        return None

    monkeypatch.setattr(discord_bot.asyncio, "sleep", fast_sleep)
    asyncio.run(env.client.on_ready())
    assert any(event == "discord.error" for event, _ in logs)
    assert not env.tree.cleared


def test_on_ready_retries_guild_cleanup_and_succeeds_later(monkeypatch):
    env = build_bot(monkeypatch)
    env.client.guilds = [types.SimpleNamespace(id=7)]
    attempts: list[Any] = []

    async def flaky_sync(**kwargs):
        if kwargs:
            attempts.append(kwargs)
            if len(attempts) == 2:
                return []
            raise RuntimeError("try again")
        return []

    monkeypatch.setattr(env.tree, "sync", flaky_sync)

    async def fast_sleep(_delay):
        return None

    monkeypatch.setattr(discord_bot.asyncio, "sleep", fast_sleep)
    asyncio.run(env.client.on_ready())
    assert len(attempts) == 2
    assert env.tree.cleared


def test_music_commands_require_a_server_for_leave_and_nowplaying(monkeypatch):
    env = build_bot(monkeypatch)
    for name in ("leave", "nowplaying", "volume", "loop", "shuffle", "remove", "seek"):
        interaction = Interaction()
        interaction.guild = None
        if name in {"remove", "seek"}:
            asyncio.run(env.commands[name](interaction, 1))
        elif name in {"volume", "loop"}:
            asyncio.run(env.commands[name](interaction))
        else:
            asyncio.run(env.commands[name](interaction))
        answer, ephemeral = interaction.response.messages[0]
        assert "only in a server" in answer and ephemeral is True


def _music_interaction(voice_client=None, *, voice_channel=None, guild=None):
    interaction = Interaction()
    if guild is None:
        guild = types.SimpleNamespace(id=99, voice_client=voice_client)
    interaction.guild = guild
    interaction.user = types.SimpleNamespace(
        id=7,
        display_name="Tester",
        name="tester",
        guild_permissions=types.SimpleNamespace(administrator=True),
        voice=types.SimpleNamespace(channel=voice_channel),
    )
    return interaction


def test_music_voice_join_failures_and_channel_moves(monkeypatch):
    env = build_bot(monkeypatch)
    monkeypatch.setattr(discord_bot, "music_environment_error", lambda module: None)
    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: [
            Track("First", "https://cdn.test/1", duration=60, requester=requester)
        ],
    )
    # No voice channel selected.
    no_channel = _music_interaction(None)
    asyncio.run(env.commands["play"](no_channel, "song"))
    assert "Join a voice channel" in no_channel.response.messages[0][0]

    # connect() failure.
    failing = FakeVoiceChannel()
    failing.connect_error = RuntimeError("no perms")
    failed = _music_interaction(None, voice_channel=failing)
    asyncio.run(env.commands["play"](failed, "song"))
    assert "could not join" in failed.response.messages[0][0].lower()

    # connect() returns None and guild has no voice client.
    none_channel = FakeVoiceChannel()
    none_channel.connect_result = None
    none_result = _music_interaction(None, voice_channel=none_channel)
    asyncio.run(env.commands["play"](none_result, "song"))
    assert "could not join" in none_result.response.messages[0][0].lower()

    # Existing voice client that is disconnected is replaced by connecting.
    disconnected = FakeVoiceClient()
    disconnected.connected = False
    channel = FakeVoiceChannel()
    channel.connect_result = disconnected
    guild = types.SimpleNamespace(id=99, voice_client=disconnected)
    joined = _music_interaction(disconnected, voice_channel=channel, guild=guild)
    asyncio.run(env.commands["play"](joined, "song"))
    assert channel.connect_calls == 1

    # Moving to another channel succeeds.
    moving = FakeVoiceClient()
    other = FakeVoiceChannel(channel_id=200)
    moved = _music_interaction(moving, voice_channel=other)
    asyncio.run(env.commands["play"](moved, "song"))
    assert moving.moved_to == [other]

    # Moving to another channel fails.
    blocked = FakeVoiceClient()
    blocked.move_error = RuntimeError("denied")
    other2 = FakeVoiceChannel(channel_id=201)
    blocked_interaction = _music_interaction(blocked, voice_channel=other2)
    asyncio.run(env.commands["play"](blocked_interaction, "song"))
    assert "could not move" in blocked_interaction.response.messages[0][0].lower()

    # Not in voice and join=False.
    not_in_voice = _music_interaction(None)
    asyncio.run(env.commands["pause"](not_in_voice))
    assert "not in a voice channel" in not_in_voice.response.messages[0][0]

    # Empty query and resolve errors.
    empty = _music_interaction(FakeVoiceClient())
    asyncio.run(env.commands["play"](empty, "   "))
    assert "Give a song name" in empty.response.messages[0][0]

    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: (_ for _ in ()).throw(MusicError("bad")),
    )
    bad = _music_interaction(FakeVoiceClient(), voice_channel=FakeVoiceChannel())
    asyncio.run(env.commands["play"](bad, "bad"))
    assert "Could not play that" in bad.followup.messages[0]

    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    crashed = _music_interaction(FakeVoiceClient(), voice_channel=FakeVoiceChannel())
    asyncio.run(env.commands["play"](crashed, "bad"))
    assert "Could not load that track" in crashed.followup.messages[0]


def test_music_pause_resume_skip_stop_leave_volume_loop_shuffle_remove_errors(
    monkeypatch,
):
    env = build_bot(monkeypatch)
    state = discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
    voice = FakeVoiceClient()
    state.voice_client = voice
    guild = types.SimpleNamespace(id=99, voice_client=voice)

    pause = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["pause"](pause))
    assert "Nothing is playing" in pause.response.messages[0][0]
    resume = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["resume"](resume))
    assert "not paused" in resume.response.messages[0][0]
    skip = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["skip"](skip))
    assert "Nothing is playing" in skip.response.messages[0][0]

    volume = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["volume"](volume))
    assert "Volume is" in volume.response.messages[0][0]
    bad_volume = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["volume"](bad_volume, 500))
    assert bad_volume.response.messages[0][1] is True

    loop = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["loop"](loop))
    assert "Loop mode" in loop.response.messages[0][0]
    bad_loop = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["loop"](bad_loop, "bogus"))
    assert bad_loop.response.messages[0][1] is True

    shuffle = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["shuffle"](shuffle))
    assert "queue is empty" in shuffle.response.messages[0][0]
    remove = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["remove"](remove, 1))
    assert remove.response.messages[0][1] is True

    nowplaying = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["nowplaying"](nowplaying))
    assert "Nothing is playing" in nowplaying.response.messages[0][0]

    leave = _music_interaction(voice, guild=guild)
    voice.disconnected = True
    voice.connected = True
    asyncio.run(env.commands["leave"](leave))
    assert "Left the voice channel" in leave.response.messages[0][0]

    no_voice = _music_interaction(types.SimpleNamespace(is_connected=lambda: False))
    asyncio.run(env.commands["leave"](no_voice))
    assert "not in a voice channel" in no_voice.response.messages[0][0]

    state.voice_client = None
    no_voice2 = _music_interaction(None, guild=types.SimpleNamespace(id=100))
    asyncio.run(env.commands["leave"](no_voice2))
    assert "not in a voice channel" in no_voice2.response.messages[0][0]


def test_leave_command_logs_disconnect_failure(monkeypatch):
    env = build_bot(monkeypatch)
    state = discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
    voice = FakeVoiceClient()
    voice.disconnect_error = RuntimeError("socket closed")
    state.voice_client = voice
    guild = types.SimpleNamespace(id=99, voice_client=voice)
    interaction = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["leave"](interaction))
    assert "Left the voice channel" in interaction.response.messages[0][0]
    assert state.voice_client is None


def test_volume_catches_source_errors(monkeypatch):
    env = build_bot(monkeypatch)
    state = discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
    voice = FakeVoiceClient()

    class BadVolumeSource:
        @property
        def volume(self):
            return 0.1

        @volume.setter
        def volume(self, value):
            raise RuntimeError("cannot set")

    voice.source = BadVolumeSource()
    state.voice_client = voice
    guild = types.SimpleNamespace(id=99, voice_client=voice)
    interaction = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["volume"](interaction, 50))
    assert "Volume set to" in interaction.response.messages[0][0]


def test_seek_branches_for_missing_track_bad_time_and_errors(monkeypatch):
    env = build_bot(monkeypatch)
    state = discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
    voice = FakeVoiceClient()
    state.voice_client = voice
    guild = types.SimpleNamespace(id=99, voice_client=voice)

    no_track = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["seek"](no_track, 10))
    assert "Nothing is playing" in no_track.response.messages[0][0]

    state.current = Track("Song", "https://cdn.test/1", duration=60)
    negative = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["seek"](negative, -1))
    assert "zero or more" in negative.response.messages[0][0]

    too_far = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["seek"](too_far, 61))
    assert "only 1:00 long" in too_far.response.messages[0][0]

    monkeypatch.setattr(
        discord_bot,
        "refresh_stream_url",
        lambda track, start_seconds=0: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    crashed = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["seek"](crashed, 10))
    assert "Could not seek" in crashed.response.messages[0][0]

    refreshed = Track("Song", "https://cdn.test/new", duration=60)
    monkeypatch.setattr(
        discord_bot, "refresh_stream_url", lambda track, start_seconds=0: refreshed
    )
    module = sys.modules["discord"]
    monkeypatch.setattr(
        module,
        "FFmpegPCMAudio",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("audio failed")),
    )
    failed_play = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["seek"](failed_play, 10))
    assert failed_play.response.messages[0][1] is True
    assert state.current is None


def test_model_and_fallback_commands_admin_display_and_changes(monkeypatch):
    env = build_bot(
        monkeypatch,
        provider="openai",
        model="gpt-4.1-mini",
        fallback_enabled=True,
        fallback_provider="openai",
        fallback_model="fb",
    )
    monkeypatch.setattr(
        discord_bot,
        "provider_readiness",
        lambda probe, lang="en": {"ready": False, "reason": "no key"},
    )

    non_admin = Interaction()
    non_admin.user = types.SimpleNamespace(
        id=8, guild_permissions=types.SimpleNamespace(administrator=False)
    )
    asyncio.run(env.commands["model"](non_admin, "new-model"))
    assert "administrators only" in non_admin.response.messages[0][0]
    assert non_admin.response.messages[0][1] is True

    non_admin_fallback = Interaction()
    non_admin_fallback.user = types.SimpleNamespace(
        id=8, guild_permissions=types.SimpleNamespace(administrator=False)
    )
    asyncio.run(env.commands["fallback"](non_admin_fallback, "new-model"))
    assert "administrators only" in non_admin_fallback.response.messages[0][0]

    admin = Interaction()
    asyncio.run(env.commands["model"](admin))
    assert "Provider:" in admin.followup.messages[0]
    assert "not ready: no key" in admin.followup.messages[0]

    env.settings["discord_fallback_models"] = "bad"
    saved: list[dict[str, Any]] = []
    monkeypatch.setattr(
        discord_bot, "save_settings", lambda settings: saved.append(settings)
    )
    set_model = Interaction()
    asyncio.run(env.commands["fallback"](set_model, "fb2"))
    assert saved[-1]["discord_fallback_models"]["42"] == "fb2"
    assert "not available yet: no key" in set_model.followup.messages[0]

    off = Interaction()
    asyncio.run(env.commands["fallback"](off, "off"))
    assert "off for this channel" in off.followup.messages[0]

    monkeypatch.setattr(discord_bot, "unticked_model_message", lambda *a: "refused")
    refused = Interaction()
    asyncio.run(env.commands["fallback"](refused, "hidden"))
    assert refused.followup.messages[0] == "refused"


def test_on_ready_guild_cleanup_reports_failed_guilds(monkeypatch):
    env = build_bot(monkeypatch)
    env.client.guilds = [
        types.SimpleNamespace(id=7),
        types.SimpleNamespace(id=8),
    ]
    logs: list[tuple[Any, dict[str, Any]]] = []
    monkeypatch.setattr(
        discord_bot, "log_event", lambda *args, **kwargs: logs.append((args, kwargs))
    )

    async def failing_guild_sync(**kwargs):
        if kwargs:
            raise RuntimeError("still failing")
        return []

    async def fast_sleep(_delay):
        return None

    monkeypatch.setattr(env.tree, "sync", failing_guild_sync)
    monkeypatch.setattr(discord_bot.asyncio, "sleep", fast_sleep)
    asyncio.run(env.client.on_ready())
    assert any(
        "Cleared duplicate guild slash commands" in args[1] and kwargs.get("failed")
        for args, kwargs in logs
    )
    assert any(
        "Could not clear guild slash commands" in args[1]
        and kwargs.get("uncleared") == 2
        for args, kwargs in logs
    )


def test_music_user_agent_skip_last_leave_and_paused_seek(monkeypatch):
    env = build_bot(monkeypatch)
    monkeypatch.setattr(discord_bot, "music_environment_error", lambda module: None)
    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: [
            Track(
                "Song",
                "https://cdn.test/1",
                duration=60,
                requester=requester,
                user_agent="MyAgent",
            )
        ],
    )
    discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
    voice = FakeVoiceClient()
    guild = types.SimpleNamespace(id=99, voice_client=voice)
    play = _music_interaction(voice, voice_channel=FakeVoiceChannel(), guild=guild)
    play.channel_id = "not-a-number"
    asyncio.run(env.commands["play"](play, "song"))
    state = discord_bot.MUSIC_PLAYERS[99]
    assert "MyAgent" in voice.source.source.kwargs["before_options"]
    assert state.notify_channel_id is None

    state.current = Track("Only", "https://cdn.test/2", duration=60)
    state.queue.clear()
    state.loop = "off"
    voice.playing = True
    voice.paused = False
    voice.connected = True
    voice.disconnect_error = RuntimeError("socket closed")
    state.voice_client = voice
    skip = _music_interaction(voice, guild=guild)
    asyncio.run(env.commands["skip"](skip))
    assert "Skipped the last track" in skip.followup.messages[0]
    assert state.current is None
    assert state.voice_client is None

    leave_state = discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
    leave_voice = FakeVoiceClient()
    leave_voice.playing = True
    leave_state.voice_client = leave_voice
    leave_state.current = Track("Song", "https://cdn.test/3", duration=60)
    leave_state.queue = [Track("Next", "https://cdn.test/4", duration=60)]
    leave_guild = types.SimpleNamespace(id=99, voice_client=leave_voice)
    leave = _music_interaction(leave_voice, guild=leave_guild)
    asyncio.run(env.commands["leave"](leave))
    assert leave_voice.stop_calls == 1
    assert "Left the voice channel" in leave.response.messages[0][0]

    seek_state = discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
    seek_voice = FakeVoiceClient()
    seek_voice.playing = True
    seek_voice.paused = True
    seek_state.voice_client = seek_voice
    seek_state.current = Track("Song", "https://cdn.test/5", duration=60)
    seek_guild = types.SimpleNamespace(id=99, voice_client=seek_voice)
    refreshed = Track("Song", "https://cdn.test/new", duration=60)
    monkeypatch.setattr(
        discord_bot, "refresh_stream_url", lambda track, start_seconds=0: refreshed
    )
    seek = _music_interaction(seek_voice, guild=seek_guild)
    asyncio.run(env.commands["seek"](seek, 10))
    assert seek_voice.paused is True
    assert seek_state.paused_at is not None
    assert "Seeked" in seek.response.messages[0][0]


def test_ask_agent_cross_provider_fallback_and_parse_error(monkeypatch):
    env = build_bot(
        monkeypatch,
        provider="openai",
        model="m",
        base_url="https://old.example",
        fallback_enabled=True,
        fallback_provider="gemini",
        fallback_model="gf",
    )
    calls: list[dict[str, Any]] = []

    def provider(messages, settings):
        calls.append(dict(settings))
        if len(calls) == 1:
            raise requests.HTTPError(
                "down", response=types.SimpleNamespace(status_code=500)
            )
        return ("fallback ok", {})

    monkeypatch.setattr(discord_bot, "call_provider", provider)
    monkeypatch.setattr(discord_bot, "discord_access_allowed", lambda *a: True)
    message = FakeMessage("!ai hello")
    asyncio.run(env.client.on_message(message))
    assert message.replies == ["fallback ok"]
    assert calls[1]["provider"] == "gemini"
    assert calls[1]["base_url"] == ""

    env_no_fallback = build_bot(monkeypatch)
    monkeypatch.setattr(
        discord_bot,
        "call_provider",
        lambda *a: (_ for _ in ()).throw(
            requests.HTTPError("down", response=types.SimpleNamespace(status_code=500))
        ),
    )
    failed = FakeMessage("!ai hello")
    asyncio.run(env_no_fallback.client.on_message(failed))
    assert "could not be reached" in failed.replies[0]

    env_parse = build_bot(monkeypatch)
    monkeypatch.setattr(
        discord_bot, "call_provider", lambda messages, settings: ("plain answer", {})
    )
    monkeypatch.setattr(
        discord_bot,
        "parse_tool_request",
        lambda answer: (_ for _ in ()).throw(ValueError("bad")),
    )
    parsed = FakeMessage("!ai hello")
    asyncio.run(env_parse.client.on_message(parsed))
    assert parsed.replies == ["plain answer"]


def test_models_command_requires_admin_for_model_and_music_command_guards(monkeypatch):
    env = build_bot(monkeypatch)
    non_admin = Interaction()
    non_admin.user = types.SimpleNamespace(
        id=8, guild_permissions=types.SimpleNamespace(administrator=False)
    )
    asyncio.run(env.commands["models"](non_admin, "openai", "gpt-4.1-mini"))
    assert "administrators only" in non_admin.response.messages[0][0]

    for name in ("resume", "skip", "stop"):
        interaction = _music_interaction(None)
        asyncio.run(env.commands[name](interaction))
        assert "not in a voice channel" in interaction.response.messages[0][0]


def test_music_notify_track_end_and_fetch_send_failures(monkeypatch):
    env = build_bot(monkeypatch)
    monkeypatch.setattr(discord_bot, "music_environment_error", lambda module: None)
    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: [
            Track("First", "https://cdn.test/1", duration=60, requester=requester)
        ],
    )
    logs: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        discord_bot, "log_event", lambda *args, **kwargs: logs.append(args)
    )

    def run_next(notify_channel_id, *, get_channel=None, fetch_channel=None):
        async def scenario():
            discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
            voice = FakeVoiceClient()
            guild = types.SimpleNamespace(id=99, voice_client=voice)
            interaction = _music_interaction(
                voice, voice_channel=FakeVoiceChannel(), guild=guild
            )
            await env.commands["play"](interaction, "song")
            state = discord_bot.MUSIC_PLAYERS[99]
            state.queue.append(
                Track("Next", "https://cdn.test/2", duration=60, requester="Tester")
            )
            state.notify_channel_id = notify_channel_id
            if get_channel is not None:
                env.client.get_channel = get_channel
            if fetch_channel is not None:
                env.client.fetch_channel = fetch_channel
            voice.after(None)
            await asyncio.sleep(0.05)
            return state

        return asyncio.run(scenario())

    state = run_next(None)
    assert state.current.title == "Next"

    sent: list[str] = []

    async def send(content):
        sent.append(content)

    channel = types.SimpleNamespace(send=send)
    env.client.get_channel = lambda cid: channel
    state = run_next(42)
    assert state.current.title == "Next"
    assert sent

    sent.clear()
    env.client.get_channel = lambda cid: None

    async def fetch(cid):
        return channel

    env.client.fetch_channel = fetch
    run_next(42)
    assert sent

    logs.clear()
    env.client.get_channel = lambda cid: None

    async def bad_fetch(cid):
        raise RuntimeError("no channel")

    env.client.fetch_channel = bad_fetch
    run_next(42)
    assert not any("Could not send a music notice" in item[1] for item in logs)

    async def bad_send(content):
        raise RuntimeError("send failed")

    env.client.get_channel = lambda cid: types.SimpleNamespace(send=bad_send)
    run_next(42)
    assert any("Could not send a music notice" in item[1] for item in logs)


def test_music_autoplay_and_queue_prefetch_errors(monkeypatch):
    env = build_bot(monkeypatch)
    monkeypatch.setattr(discord_bot, "music_environment_error", lambda module: None)
    logs: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        discord_bot, "log_event", lambda *args, **kwargs: logs.append(args)
    )

    yt_track = Track(
        "Yt",
        "https://cdn.test/yt",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        duration=60,
        requester="Tester",
    )
    monkeypatch.setattr(discord_bot, "resolve_music_tracks", lambda *a: [yt_track])
    monkeypatch.setattr(
        discord_bot,
        "resolve_related_track",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("related failed")),
    )

    async def autoplay_scenario():
        discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
        voice = FakeVoiceClient()
        guild = types.SimpleNamespace(id=99, voice_client=voice)
        interaction = _music_interaction(
            voice, voice_channel=FakeVoiceChannel(), guild=guild
        )
        await env.commands["play"](interaction, "yt")
        await asyncio.sleep(0.05)
        return discord_bot.MUSIC_PLAYERS[99]

    state = asyncio.run(autoplay_scenario())
    assert any("Could not prefetch an autoplay track" in item[1] for item in logs)
    assert state.autoplay_prefetch is not None and state.autoplay_prefetch.done()

    logs.clear()
    tracks = iter(
        [
            Track("First", "https://cdn.test/1", duration=60, requester="Tester"),
            Track("Pending", "", duration=60, requester="Tester"),
        ]
    )
    monkeypatch.setattr(discord_bot, "resolve_music_tracks", lambda *a: [next(tracks)])
    monkeypatch.setattr(
        discord_bot,
        "resolve_track_stream",
        lambda track: (_ for _ in ()).throw(RuntimeError("stream failed")),
    )

    async def queue_scenario():
        discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
        voice = FakeVoiceClient()
        guild = types.SimpleNamespace(id=99, voice_client=voice)
        interaction = _music_interaction(
            voice, voice_channel=FakeVoiceChannel(), guild=guild
        )
        await env.commands["play"](interaction, "first")
        await env.commands["play"](interaction, "pending")
        await asyncio.sleep(0.05)
        return discord_bot.MUSIC_PLAYERS[99]

    state = asyncio.run(queue_scenario())
    assert any("Could not prefetch a queued stream" in item[1] for item in logs)
    assert state.queue and state.queue[0].title == "Pending"


def test_music_remove_stop_prefetch_and_play_failure(monkeypatch):
    env = build_bot(monkeypatch)
    monkeypatch.setattr(discord_bot, "music_environment_error", lambda module: None)
    logs: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        discord_bot, "log_event", lambda *args, **kwargs: logs.append(args)
    )
    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: [
            Track("Song", "https://cdn.test/1", duration=60, requester=requester)
        ],
    )

    discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
    voice = FakeVoiceClient()
    guild = types.SimpleNamespace(id=99, voice_client=voice)
    interaction = _music_interaction(
        voice, voice_channel=FakeVoiceChannel(), guild=guild
    )
    asyncio.run(env.commands["play"](interaction, "song"))
    voice.after(RuntimeError("playback boom"))
    assert any("Playback stopped with an error" in item[1] for item in logs)

    state = discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
    state.current = None
    state.queue = [Track("Remove", "https://cdn.test/r", duration=60)]
    remove_interaction = _music_interaction(None, guild=types.SimpleNamespace(id=99))
    asyncio.run(env.commands["remove"](remove_interaction, 1))
    assert "Removed" in remove_interaction.response.messages[0][0]

    class FakeTask:
        def __init__(self):
            self.cancelled = False

        def done(self):
            return False

        def cancel(self):
            self.cancelled = True

    stop_state = discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
    stop_voice = FakeVoiceClient()
    stop_state.voice_client = stop_voice
    pending_task = FakeTask()
    stop_state.queue_prefetch = pending_task
    stop = _music_interaction(
        stop_voice, guild=types.SimpleNamespace(id=99, voice_client=stop_voice)
    )
    asyncio.run(env.commands["stop"](stop))
    assert pending_task.cancelled is True

    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: [
            Track("Fail", "", duration=60, requester=requester)
        ],
    )
    monkeypatch.setattr(
        discord_bot,
        "resolve_track_stream",
        lambda track: (_ for _ in ()).throw(RuntimeError("bad stream")),
    )

    async def play_fail_scenario():
        fail_state = discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()

        def fake_next(*, manual=False):
            if fail_state.queue:
                return fail_state.queue.pop(0)
            return Track("Retry", "", duration=60, requester="Tester")

        fail_state.next_track = fake_next
        fail_voice = FakeVoiceClient()
        fail_guild = types.SimpleNamespace(id=99, voice_client=fail_voice)
        fail_interaction = _music_interaction(
            fail_voice, voice_channel=FakeVoiceChannel(), guild=fail_guild
        )
        await env.commands["play"](fail_interaction, "fail")
        return fail_interaction

    failed = asyncio.run(play_fail_scenario())
    assert "Could not start playback" in failed.followup.messages[0]


def test_music_track_end_autoplay_failure_and_disconnect_error(monkeypatch):
    env = build_bot(monkeypatch)
    monkeypatch.setattr(discord_bot, "music_environment_error", lambda module: None)
    logs: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        discord_bot, "log_event", lambda *args, **kwargs: logs.append(args)
    )
    yt_track = Track(
        "Finished",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        duration=60,
        requester="Tester",
    )
    monkeypatch.setattr(discord_bot, "resolve_music_tracks", lambda *a: [yt_track])
    monkeypatch.setattr(
        discord_bot,
        "resolve_related_track",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("related failed")),
    )

    async def scenario():
        state = discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
        voice = FakeVoiceClient()
        guild = types.SimpleNamespace(id=99, voice_client=voice)
        interaction = _music_interaction(
            voice, voice_channel=FakeVoiceChannel(), guild=guild
        )
        await env.commands["play"](interaction, "song")
        await asyncio.sleep(0.05)
        state.queue.clear()
        state.notify_channel_id = None
        state.loop = "off"
        voice.connected = True
        voice.disconnect_error = RuntimeError("socket closed")
        token_generation = state.generation
        state.generation = token_generation + 1
        voice.after(None)
        await asyncio.sleep(0.02)
        state.generation = token_generation
        voice.after(None)
        await asyncio.sleep(0.05)
        return state

    state = asyncio.run(scenario())
    assert any("Could not load an autoplay track" in item[1] for item in logs)
    assert any("Could not leave the voice channel" in item[1] for item in logs)
    assert state.voice_client is None

    async def cancelled_scenario():
        state = discord_bot.MUSIC_PLAYERS[99] = discord_bot.GuildMusicState()
        voice = FakeVoiceClient()
        guild = types.SimpleNamespace(id=99, voice_client=voice)
        interaction = _music_interaction(
            voice, voice_channel=FakeVoiceChannel(), guild=guild
        )
        await env.commands["play"](interaction, "song")
        await asyncio.sleep(0.05)
        state.queue.clear()
        state.notify_channel_id = None
        state.loop = "off"

        async def cancelled_task():
            await asyncio.sleep(0.01)
            raise asyncio.CancelledError()

        state.autoplay_prefetch = asyncio.create_task(cancelled_task())
        state.autoplay_prefetch_source = state.current
        voice.after(None)
        await asyncio.sleep(0.05)
        return state

    cancelled_state = asyncio.run(cancelled_scenario())
    assert cancelled_state.voice_client is None


def test_run_client_logs_start_failure(monkeypatch):
    env = build_bot(monkeypatch)
    logs: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        discord_bot, "log_event", lambda *args, **kwargs: logs.append(args)
    )

    async def failing_start(token):
        raise RuntimeError("login failed")

    env.client.start = failing_start
    target = getattr(discord_bot.DISCORD_THREAD, "_target", None)
    assert callable(target)
    target()
    assert any("Discord bot stopped" in item[1] for item in logs)
