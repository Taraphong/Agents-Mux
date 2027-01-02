"""The Discord slash command set and the /skill and /skills behavior."""

import asyncio
import sys
import threading
import time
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
    "play",
    "pause",
    "resume",
    "skip",
    "stop",
    "leave",
    "nowplaying",
    "queue",
    "volume",
    "loop",
    "shuffle",
    "remove",
    "seek",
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
        self.ephemeral: list[bool] = []

    async def send(self, content: str, ephemeral: bool = False) -> None:
        self.messages.append(content)
        self.ephemeral.append(ephemeral)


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


class FakeVoiceClient:
    def __init__(self) -> None:
        self.channel = types.SimpleNamespace(id=100, name="music")
        self.connected = True
        self.playing = False
        self.paused = False
        self.source: Any = None
        self.after: Any = None
        self.disconnected = False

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
        self.playing = False
        self.paused = False
        self.source = None

    async def disconnect(self) -> None:
        self.connected = False
        self.disconnected = True


def music_interaction(
    voice_client: Any = None,
    *,
    voice_channel: Any = None,
    guild: Any = None,
) -> Interaction:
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


def _music_bot(monkeypatch: Any) -> tuple[dict[str, Any], FakeVoiceClient, Any]:
    from services.discord_music import Track

    bot = build_bot(monkeypatch)
    voice_client = FakeVoiceClient()
    guild = types.SimpleNamespace(id=99, voice_client=voice_client)
    monkeypatch.setattr(discord_bot, "music_environment_error", lambda module: None)
    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: [
            Track(
                "First Song", "https://cdn.test/1", duration=120, requester=requester
            ),
            Track(
                "Second Song", "https://cdn.test/2", duration=90, requester=requester
            ),
        ],
    )
    return bot, voice_client, guild


def test_play_command_joins_the_voice_channel_and_starts_playback(
    monkeypatch: Any,
) -> None:
    bot = build_bot(monkeypatch)
    voice_client = FakeVoiceClient()
    channel = types.SimpleNamespace(id=100, name="music")
    joins: list[bool] = []

    async def connect() -> FakeVoiceClient:
        joins.append(True)
        return voice_client

    channel.connect = connect  # type: ignore[attr-defined]
    monkeypatch.setattr(discord_bot, "music_environment_error", lambda module: None)
    from services.discord_music import Track

    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: [
            Track(
                "First Song", "https://cdn.test/1", duration=120, requester=requester
            ),
            Track(
                "Second Song", "https://cdn.test/2", duration=90, requester=requester
            ),
        ],
    )
    interaction = music_interaction(None, voice_channel=channel)

    asyncio.run(bot["commands"]["play"](interaction, "song query"))

    assert joins == [True]
    state = discord_bot.MUSIC_PLAYERS[99]
    assert state.current is not None and state.current.title == "First Song"
    assert [track.title for track in state.queue] == ["Second Song"]
    assert voice_client.source is not None
    assert "Now playing" in "\n".join(interaction.followup.messages)


def test_play_command_adds_to_the_queue_while_music_is_playing(
    monkeypatch: Any,
) -> None:
    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    first = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["play"](first, "first"))
    state = discord_bot.MUSIC_PLAYERS[99]
    state.queue.clear()

    second = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["play"](second, "next"))

    assert state.current is not None and state.current.title == "First Song"
    assert [track.title for track in state.queue] == [
        "First Song",
        "Second Song",
    ]
    assert "Added" in second.followup.messages[0]
    assert "to the queue" in second.followup.messages[0]


def test_pause_resume_volume_loop_queue_and_nowplaying(monkeypatch: Any) -> None:
    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    asyncio.run(
        bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
    )
    state = discord_bot.MUSIC_PLAYERS[99]

    paused = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["pause"](paused))
    assert voice_client.is_paused()
    assert "Paused" in paused.response.messages[0][0]

    resumed = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["resume"](resumed))
    assert not voice_client.is_paused()
    assert "Resumed" in resumed.response.messages[0][0]

    volume = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["volume"](volume, 150))
    assert state.volume_percent() == 150
    assert voice_client.source.volume == 1.5
    assert "150%" in volume.response.messages[0][0]

    loop = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["loop"](loop, "track"))
    assert state.loop == "track"
    assert "track" in loop.response.messages[0][0]

    queue = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["queue"](queue))
    assert queue.response.deferred
    assert "Second Song" in "\n".join(queue.followup.messages)

    nowplaying = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["nowplaying"](nowplaying))
    assert nowplaying.response.deferred
    assert "Now playing" in "\n".join(nowplaying.followup.messages)


def test_skip_with_empty_queue_autoplays_a_prefetched_related_track(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    related = Track(
        "Related Song",
        "https://cdn.test/related",
        webpage_url="https://www.youtube.com/watch?v=next1234567",
        duration=180,
        requester="Tester",
    )
    calls: list[Any] = []

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        calls.append(track)
        return related

    monkeypatch.setattr(
        discord_bot, "resolve_music_tracks", lambda q, requester, limit: [current]
    )
    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        for _ in range(100):
            if state.autoplay_prefetch is not None and state.autoplay_prefetch.done():
                break
            await asyncio.sleep(0.01)
        assert state.autoplay_prefetch is not None
        assert state.autoplay_prefetch.done()
        assert calls == [current]
        skip = music_interaction(voice_client, voice_channel=channel, guild=guild)
        await bot["commands"]["skip"](skip)
        assert state.current is not None and state.current.title == "Related Song"
        assert state.queue == []
        assert voice_client.playing and not voice_client.disconnected
        assert calls == [current]
        message = "\n".join(skip.followup.messages)
        assert "Skipped" in message and "Autoplay next" in message
        assert "Related Song" in message
        assert [track.title for track in state.recently_played] == [
            "First Song",
            "Related Song",
        ]

    asyncio.run(scenario())


def test_skip_with_empty_queue_resolves_a_related_track_when_prefetch_is_missing(
    monkeypatch,
):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    queued = Track(
        "Second Song",
        "https://cdn.test/2",
        webpage_url="https://www.youtube.com/watch?v=second12345",
        duration=90,
        requester="Tester",
    )
    related = Track(
        "Related Song",
        "https://cdn.test/related",
        webpage_url="https://www.youtube.com/watch?v=next1234567",
        duration=180,
        requester="Tester",
    )
    calls: list[Any] = []

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        calls.append(track)
        return related

    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda q, requester, limit: [current, queued],
    )
    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        assert state.autoplay_prefetch is None
        state.queue.clear()
        skip = music_interaction(voice_client, voice_channel=channel, guild=guild)
        await bot["commands"]["skip"](skip)
        assert calls == [current]
        assert state.current is not None and state.current.title == "Related Song"
        assert voice_client.playing and not voice_client.disconnected
        message = "\n".join(skip.followup.messages)
        assert "Skipped" in message and "Autoplay next" in message

    asyncio.run(scenario())


def test_skip_with_empty_queue_leaves_when_no_related_track_is_available(
    monkeypatch,
):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    events: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        discord_bot,
        "log_event",
        lambda event, message, **details: events.append((message, details)),
    )
    monkeypatch.setattr(
        discord_bot, "resolve_music_tracks", lambda q, requester, limit: [current]
    )
    monkeypatch.setattr(
        discord_bot,
        "resolve_related_track",
        lambda track, requester="", exclude=(), **kwargs: None,
    )

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        for _ in range(100):
            if state.autoplay_prefetch is not None and state.autoplay_prefetch.done():
                break
            await asyncio.sleep(0.01)
        skip = music_interaction(voice_client, voice_channel=channel, guild=guild)
        await bot["commands"]["skip"](skip)
        assert voice_client.disconnected
        assert state.current is None and state.queue == []
        message = "\n".join(skip.followup.messages)
        assert "Skipped **First Song**." in message
        assert "no related track was found" in message
        leave_logs = [
            details
            for message, details in events
            if message == "Skipped the last track and left the voice channel"
        ]
        assert leave_logs
        assert leave_logs[-1]["reason"] == "no_related_track"

    asyncio.run(scenario())


def test_shuffle_remove_skip_stop_leave_and_seek(monkeypatch: Any) -> None:
    bot, voice_client, guild = _music_bot(monkeypatch)
    monkeypatch.setattr(
        discord_bot, "refresh_stream_url", lambda track, start_seconds=0: track
    )
    channel = types.SimpleNamespace(id=100, name="music")
    asyncio.run(
        bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
    )
    state = discord_bot.MUSIC_PLAYERS[99]

    shuffle = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["shuffle"](shuffle))
    assert "1" in shuffle.response.messages[0][0]

    seek = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["seek"](seek, "30"))
    assert seek.response.deferred
    assert seek.response.messages == []
    assert "0:30" in seek.followup.messages[0]
    assert "-ss 30" in voice_client.source.source.kwargs["before_options"]

    skip = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["skip"](skip))
    assert state.current is not None and state.current.title == "Second Song"
    assert "Skipped" in "\n".join(skip.followup.messages)
    assert "Second Song" in "\n".join(skip.followup.messages)

    # Remove the remaining queue entry through a fresh state setup.
    state.queue.append(state.current.__class__("Third", "https://cdn.test/3"))
    remove = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["remove"](remove, 1))
    assert "Third" in remove.response.messages[0][0]

    stop = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["stop"](stop))
    assert state.current is None
    assert state.queue == []
    assert state.loop == "off"
    assert "Stopped" in stop.response.messages[0][0]

    leave = music_interaction(voice_client, voice_channel=channel, guild=guild)
    asyncio.run(bot["commands"]["leave"](leave))
    assert voice_client.disconnected
    assert "Left" in leave.response.messages[0][0]


def test_play_reports_missing_dependencies_and_a_missing_voice_channel(
    monkeypatch: Any,
) -> None:
    bot = build_bot(monkeypatch)
    monkeypatch.setattr(
        discord_bot,
        "music_environment_error",
        lambda module: "FFmpeg is not installed on the host.",
    )
    interaction = music_interaction(None)
    asyncio.run(bot["commands"]["play"](interaction, "song"))
    message, ephemeral = interaction.response.messages[0]
    assert "FFmpeg" in message and ephemeral is True

    monkeypatch.setattr(discord_bot, "music_environment_error", lambda module: None)
    no_voice = music_interaction(None, voice_channel=None)
    asyncio.run(bot["commands"]["play"](no_voice, "song"))
    message, ephemeral = no_voice.response.messages[0]
    assert "Join a voice channel" in message and ephemeral is True


def test_music_environment_error_checks_ffmpeg_pynacl_and_restart(
    monkeypatch: Any,
) -> None:
    module = types.SimpleNamespace(
        FFmpegPCMAudio=object(),
        voice_client=types.SimpleNamespace(has_nacl=True, has_dave=True),
    )
    monkeypatch.setattr(discord_bot.shutil, "which", lambda name: "/bin/ffmpeg")
    monkeypatch.setattr(discord_bot.importlib.util, "find_spec", lambda name: object())
    assert discord_bot.music_environment_error(module) is None

    monkeypatch.setattr(discord_bot.shutil, "which", lambda name: None)
    error = discord_bot.music_environment_error(module)
    assert error is not None and "FFmpeg" in error

    monkeypatch.setattr(discord_bot.shutil, "which", lambda name: "/bin/ffmpeg")
    monkeypatch.setattr(discord_bot.importlib.util, "find_spec", lambda name: None)
    error = discord_bot.music_environment_error(module)
    assert error is not None and "PyNaCl" in error and "python-pynacl" in error

    monkeypatch.setattr(
        discord_bot.importlib.util,
        "find_spec",
        lambda name: None if name == "davey" else object(),
    )
    error = discord_bot.music_environment_error(module)
    assert error is not None and "davey" in error

    monkeypatch.setattr(discord_bot.importlib.util, "find_spec", lambda name: object())
    module.voice_client = types.SimpleNamespace(has_nacl=False, has_dave=True)
    error = discord_bot.music_environment_error(module)
    assert error is not None and "Restart" in error

    module.voice_client = types.SimpleNamespace(has_nacl=True, has_dave=False)
    error = discord_bot.music_environment_error(module)
    assert error is not None and "davey" in error and "Restart" in error

    module.voice_client = types.SimpleNamespace(has_nacl=True, has_dave=True)
    module.FFmpegPCMAudio = None
    error = discord_bot.music_environment_error(module)
    assert error is not None and "discord.py" in error


def test_music_environment_error_tolerates_missing_internal_flags_and_orders_checks(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(discord_bot.shutil, "which", lambda name: "/bin/ffmpeg")
    monkeypatch.setattr(discord_bot.importlib.util, "find_spec", lambda name: object())

    module = types.SimpleNamespace(FFmpegPCMAudio=object())
    assert discord_bot.music_environment_error(module) is None

    module.voice_client = types.SimpleNamespace()
    assert discord_bot.music_environment_error(module) is None

    module.FFmpegPCMAudio = None
    module.voice_client = types.SimpleNamespace(has_nacl=False, has_dave=False)
    error = discord_bot.music_environment_error(module)
    assert error is not None
    assert "discord.py" in error
    assert "Restart" not in error

    module.FFmpegPCMAudio = object()
    error = discord_bot.music_environment_error(module)
    assert error is not None
    assert "PyNaCl" in error and "Restart" in error
    assert "pkg install python-pynacl" in error
    assert "pip install PyNaCl" in error

    module.voice_client = types.SimpleNamespace(has_nacl=True, has_dave=False)
    error = discord_bot.music_environment_error(module)
    assert error is not None
    assert "davey" in error and "Restart" in error
    assert "install.sh" in error and "rust" in error and "maturin" in error
    assert "pip install davey" in error


def test_music_commands_require_a_server(monkeypatch: Any) -> None:
    bot = build_bot(monkeypatch)
    interaction = Interaction()
    interaction.guild = None  # type: ignore[attr-defined]
    asyncio.run(bot["commands"]["queue"](interaction))
    message, ephemeral = interaction.response.messages[0]
    assert "server" in message and ephemeral is True


def test_song_end_autoplays_a_related_track_when_queue_is_empty(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    seen: dict[str, Any] = {}
    related = Track(
        "Related Song",
        "https://cdn.test/related",
        webpage_url="https://www.youtube.com/watch?v=next1234567",
        duration=120,
        requester="Tester",
    )

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        seen.setdefault("track", track)
        seen.setdefault("requester", requester)
        return related

    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        state.queue.clear()
        initial_generation = state.generation
        voice_client.after(None)
        for _ in range(100):
            if state.current is not None and state.current.title == "Related Song":
                break
            await asyncio.sleep(0.01)
        assert state.current is not None
        assert state.current.title == "Related Song"
        assert state.generation > initial_generation
        assert state.queue == []
        assert voice_client.playing
        assert not voice_client.disconnected
        assert seen["track"].title == "First Song"
        assert seen["requester"] == "Tester"
        assert [track.title for track in state.recently_played] == [
            "First Song",
            "Related Song",
        ]

    asyncio.run(scenario())


def test_song_end_uses_the_track_prefetched_while_playing(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    related = Track(
        "Related Song",
        "https://cdn.test/related",
        webpage_url="https://www.youtube.com/watch?v=next1234567",
        duration=180,
        requester="Tester",
    )
    calls: list[Any] = []

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        calls.append(track)
        return related

    monkeypatch.setattr(
        discord_bot, "resolve_music_tracks", lambda q, requester, limit: [current]
    )
    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        for _ in range(100):
            if state.autoplay_prefetch is not None and state.autoplay_prefetch.done():
                break
            await asyncio.sleep(0.01)
        assert state.autoplay_prefetch is not None
        assert state.autoplay_prefetch.done()
        assert state.autoplay_prefetch.result() is related
        assert calls == [current]
        assert state.current.title == "First Song"
        voice_client.after(None)
        for _ in range(100):
            if state.current is not None and state.current.title == "Related Song":
                break
            await asyncio.sleep(0.01)
        assert state.current is not None and state.current.title == "Related Song"
        assert voice_client.playing
        assert calls[0] is current
        assert calls.count(current) == 1

    asyncio.run(scenario())


def test_seek_rejects_an_invalid_time_before_deferring(monkeypatch):
    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        seek = music_interaction(voice_client, voice_channel=channel, guild=guild)
        await bot["commands"]["seek"](seek, "1:60")
        assert not seek.response.deferred
        message, ephemeral = seek.response.messages[-1]
        assert "Use seconds or mm:ss" in message and ephemeral is True

    asyncio.run(scenario())


def test_seek_uses_a_fresh_stream_url_and_keeps_the_prefetch(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/old",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    fresh = Track(
        "First Song",
        "https://cdn.test/fresh",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    related = Track(
        "Related Song",
        "https://cdn.test/related",
        webpage_url="https://www.youtube.com/watch?v=next1234567",
        duration=120,
        requester="Tester",
    )
    refresh_calls: list[tuple[Any, int]] = []
    deferred_at_refresh: list[bool] = []
    related_calls: list[Any] = []
    seek_interactions: list[Any] = []

    def refresh(track, start_seconds=0):
        refresh_calls.append((track, start_seconds))
        deferred_at_refresh.append(seek_interactions[0].response.deferred)
        return fresh

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        related_calls.append(track)
        return related

    monkeypatch.setattr(
        discord_bot, "resolve_music_tracks", lambda q, requester, limit: [current]
    )
    monkeypatch.setattr(discord_bot, "refresh_stream_url", refresh)
    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        for _ in range(100):
            if state.autoplay_prefetch is not None and state.autoplay_prefetch.done():
                break
            await asyncio.sleep(0.01)
        assert state.autoplay_prefetch is not None
        assert related_calls == [current]
        seek = music_interaction(voice_client, voice_channel=channel, guild=guild)
        seek_interactions.append(seek)
        await bot["commands"]["seek"](seek, "1:45")
        assert seek.response.deferred
        assert deferred_at_refresh == [True]
        assert seek.response.messages == []
        assert "1:45" in seek.followup.messages[0]
        assert refresh_calls == [(current, 105)]
        assert state.current is fresh
        assert voice_client.source.source.kwargs["before_options"].count("-ss 105")
        assert "https://cdn.test/fresh" in voice_client.source.source.source
        assert state.autoplay_prefetch_source is fresh
        assert related_calls == [current]

    asyncio.run(scenario())


def test_seek_reports_when_no_stream_url_can_be_reopened(monkeypatch):
    from services.discord_music import MusicError, Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/old",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    monkeypatch.setattr(
        discord_bot, "resolve_music_tracks", lambda q, requester, limit: [current]
    )
    monkeypatch.setattr(discord_bot, "resolve_related_track", lambda *a, **k: None)

    def refresh(track, start_seconds=0):
        raise MusicError("Could not reopen that stream at that position.")

    monkeypatch.setattr(discord_bot, "refresh_stream_url", refresh)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        seek = music_interaction(voice_client, voice_channel=channel, guild=guild)
        await bot["commands"]["seek"](seek, "1:45")
        assert seek.response.deferred
        assert "Could not seek in that track" in seek.followup.messages[-1]
        assert seek.followup.ephemeral[-1] is True
        assert state.current is current
        assert voice_client.playing

    asyncio.run(scenario())


def test_autoplay_prefetch_excludes_recently_played_tracks(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    seen: list[tuple[Any, ...]] = []

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        seen.append(tuple(exclude))
        return Track(
            "Related Song",
            "https://cdn.test/related",
            webpage_url="https://www.youtube.com/watch?v=next1234567",
            duration=120,
            requester=requester,
        )

    monkeypatch.setattr(
        discord_bot, "resolve_music_tracks", lambda q, requester, limit: [current]
    )
    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        for _ in range(100):
            if state.autoplay_prefetch is not None and state.autoplay_prefetch.done():
                break
            await asyncio.sleep(0.01)
        assert state.autoplay_prefetch is not None
        assert state.autoplay_prefetch.done()
        assert seen and seen[0][0].title == "First Song"
        assert [track.title for track in state.recently_played] == ["First Song"]
        await bot["commands"]["stop"](
            music_interaction(voice_client, voice_channel=channel, guild=guild)
        )
        assert state.recently_played == []

    asyncio.run(scenario())


def test_prefetch_is_cancelled_when_playback_stops(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    started = threading.Event()
    release = threading.Event()

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        started.set()
        release.wait(timeout=2)
        return None

    monkeypatch.setattr(
        discord_bot, "resolve_music_tracks", lambda q, requester, limit: [current]
    )
    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        for _ in range(100):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        assert started.is_set()
        await bot["commands"]["stop"](
            music_interaction(voice_client, voice_channel=channel, guild=guild)
        )
        assert state.autoplay_prefetch is None
        release.set()
        await asyncio.sleep(0.05)
        assert state.current is None
        assert state.queue == []

    asyncio.run(scenario())


def test_switching_loop_back_to_off_starts_prefetch(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    monkeypatch.setattr(
        discord_bot, "resolve_music_tracks", lambda q, requester, limit: [current]
    )
    monkeypatch.setattr(
        discord_bot,
        "resolve_related_track",
        lambda track, requester="", exclude=(), **kwargs: Track(
            "Related Song", "https://cdn.test/related"
        ),
    )

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        await bot["commands"]["loop"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "track",
        )
        assert state.autoplay_prefetch is None
        await bot["commands"]["loop"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "off",
        )
        assert state.autoplay_prefetch is not None
        await state.autoplay_prefetch

    asyncio.run(scenario())


def test_autoplay_prefetch_allows_time_for_slow_extraction(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    deadlines: list[float] = []

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        deadlines.append(kwargs["deadline"])
        return None

    monkeypatch.setattr(
        discord_bot, "resolve_music_tracks", lambda q, requester, limit: [current]
    )
    monkeypatch.setattr(discord_bot, "AUTOPLAY_PREFETCH_BUDGET", 123.0)
    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        started = time.monotonic()
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        finished = time.monotonic()
        state = discord_bot.MUSIC_PLAYERS[99]
        for _ in range(100):
            if state.autoplay_prefetch is not None and state.autoplay_prefetch.done():
                break
            await asyncio.sleep(0.01)
        assert deadlines
        assert started + 123.0 - 1.0 <= deadlines[0] <= finished + 123.0 + 1.0
        await bot["commands"]["stop"](
            music_interaction(voice_client, voice_channel=channel, guild=guild)
        )

    asyncio.run(scenario())


def test_song_end_logs_why_it_leaves_when_no_related_track_is_available(
    monkeypatch,
):
    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    events: list[tuple[str, str, dict[str, Any]]] = []
    monkeypatch.setattr(
        discord_bot,
        "log_event",
        lambda event, message, **details: events.append((event, message, details)),
    )
    monkeypatch.setattr(
        discord_bot,
        "resolve_related_track",
        lambda track, requester="", exclude=(), **kwargs: None,
    )

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        state.queue.clear()
        voice_client.after(None)
        for _ in range(100):
            if voice_client.disconnected:
                break
            await asyncio.sleep(0.01)
        assert voice_client.disconnected
        leave_logs = [
            details
            for _, message, details in events
            if message == "Queue finished. Leaving the voice channel."
        ]
        assert leave_logs
        assert leave_logs[-1]["reason"] == "no_related_track"
        assert leave_logs[-1]["loop"] == "off"
        assert leave_logs[-1]["queued"] == "0"
        assert any(
            message == "No related autoplay track was available"
            and details.get("reason") == "no_related_track"
            for _, message, details in events
        )

    asyncio.run(scenario())


def test_song_end_leaves_when_no_related_track_is_available(monkeypatch):
    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    monkeypatch.setattr(
        discord_bot,
        "resolve_related_track",
        lambda track, requester="", exclude=(), **kwargs: None,
    )

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        state.queue.clear()
        voice_client.after(None)
        for _ in range(100):
            if voice_client.disconnected:
                break
            await asyncio.sleep(0.01)
        assert voice_client.disconnected
        assert state.current is None
        assert state.queue == []

    asyncio.run(scenario())


def test_song_end_loop_mode_skips_autoplay(monkeypatch):
    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    called = []

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        called.append(track)
        return None

    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        state.queue.clear()
        state.loop = "track"
        generation = state.generation
        voice_client.after(None)
        for _ in range(100):
            if state.generation > generation:
                break
            await asyncio.sleep(0.01)
        assert called == []
        assert state.current is not None and state.current.title == "First Song"
        assert voice_client.playing and not voice_client.disconnected

    asyncio.run(scenario())


def test_stale_autoplay_result_does_not_restart_after_stop(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    related = Track(
        "Related Song",
        "https://cdn.test/related",
        webpage_url="https://www.youtube.com/watch?v=next1234567",
        requester="Tester",
    )
    started = threading.Event()
    release = threading.Event()

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        started.set()
        release.wait(timeout=2)
        return related

    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        state.queue.clear()
        voice_client.after(None)
        for _ in range(100):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        assert started.is_set()
        stop = music_interaction(voice_client, voice_channel=channel, guild=guild)
        await bot["commands"]["stop"](stop)
        release.set()
        await asyncio.sleep(0.1)
        assert state.current is None
        assert state.queue == []
        assert voice_client.connected and not voice_client.playing

    asyncio.run(scenario())


def test_play_playlist_starts_first_track_and_prefetches_next_streams(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    names = ("First", "Second", "Third", "Fourth", "Fifth")
    entries = [
        Track(
            name,
            "",
            webpage_url=f"https://www.youtube.com/watch?v=vid0000000{index}",
        )
        for index, name in enumerate(names)
    ]
    import threading

    resolved: list[str] = []
    prefetch_started: list[str] = []
    all_started = threading.Event()

    def fake_resolve_playlist(query, requester, limit):
        assert query.startswith("https://www.youtube.com/playlist?list=")
        assert limit == 50
        return entries

    def fake_resolve_track_stream(track):
        if track.title in ("Second", "Third", "Fourth"):
            prefetch_started.append(track.title)
            if len(prefetch_started) >= 3:
                all_started.set()
            assert all_started.wait(timeout=2), "queue prefetch did not run in parallel"
        resolved.append(track.title)
        return Track(
            track.title,
            f"https://cdn.test/{track.title}",
            webpage_url=track.webpage_url,
            requester=track.requester,
        )

    monkeypatch.setattr(discord_bot, "resolve_playlist", fake_resolve_playlist)
    monkeypatch.setattr(discord_bot, "resolve_track_stream", fake_resolve_track_stream)

    async def scenario() -> None:
        interaction = music_interaction(
            voice_client, voice_channel=channel, guild=guild
        )
        await bot["commands"]["play"](
            interaction, "https://www.youtube.com/playlist?list=PL123"
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        assert state.current is not None and state.current.title == "First"
        assert state.current.stream_url == "https://cdn.test/First"
        assert len(state.queue) == 4
        for _ in range(100):
            if len(prefetch_started) >= 3 and len(resolved) >= 4:
                break
            await asyncio.sleep(0.01)
        assert resolved[0] == "First"
        assert set(resolved[1:4]) == {"Second", "Third", "Fourth"}
        assert resolved.count("Fourth") == 1
        assert [track.title for track in state.queue] == [
            "Second",
            "Third",
            "Fourth",
            "Fifth",
        ]
        assert state.queue[0].stream_url == "https://cdn.test/Second"
        assert state.queue[1].stream_url == "https://cdn.test/Third"
        assert state.queue[2].stream_url == "https://cdn.test/Fourth"
        assert state.queue[3].stream_url == ""
        assert (
            "added" in interaction.followup.messages[0].lower()
            or "now playing" in interaction.followup.messages[0].lower()
        )

    asyncio.run(scenario())


def test_play_enqueued_during_autoplay_resolution_is_played_not_cleared(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    first = Track(
        "First Song",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    added = Track("New Song", "https://cdn.test/new", duration=90, requester="Tester")
    responses = [[first], [added]]
    started = threading.Event()
    release = threading.Event()
    resolved_calls: list[str] = []

    def resolve_music(query, requester, limit):
        return responses.pop(0)

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        resolved_calls.append(track.title)
        started.set()
        assert release.wait(timeout=2)
        return None

    monkeypatch.setattr(discord_bot, "resolve_music_tracks", resolve_music)
    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        try:
            await bot["commands"]["play"](
                music_interaction(voice_client, voice_channel=channel, guild=guild),
                "first",
            )
            state = discord_bot.MUSIC_PLAYERS[99]
            for _ in range(100):
                if started.is_set():
                    break
                await asyncio.sleep(0.01)
            assert started.is_set()
            voice_client.after(None)
            for _ in range(100):
                if state.current is None:
                    break
                await asyncio.sleep(0.01)
            assert state.current is None
            queue_generation = state.queue_generation

            play = music_interaction(voice_client, voice_channel=channel, guild=guild)
            await bot["commands"]["play"](play, "new")
            assert state.queue_generation > queue_generation
            assert [track.title for track in state.queue] == ["New Song"]
            release.set()
            for _ in range(200):
                if state.current is not None and state.current.title == "New Song":
                    break
                await asyncio.sleep(0.01)
            assert state.current is not None and state.current.title == "New Song"
            assert state.queue == []
            assert voice_client.playing and not voice_client.disconnected
            assert resolved_calls == ["First Song"]
        finally:
            release.set()

    asyncio.run(scenario())


def test_enqueue_does_not_bump_the_playback_generation(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: [
            Track(
                "First Song",
                "https://cdn.test/1",
                webpage_url="https://www.youtube.com/watch?v=first123456",
                duration=120,
                requester=requester,
            )
        ],
    )

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        generation = state.generation
        state.enqueue([Track("Next", "https://cdn.test/next")])
        assert state.queue_generation >= 1
        assert state.generation == generation
        assert state.current is not None and state.current.title == "First Song"

    asyncio.run(scenario())


def test_skip_waits_for_slow_autoplay_prefetch_beyond_stream_timeout(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    related = Track(
        "Related Song",
        "https://cdn.test/related",
        webpage_url="https://www.youtube.com/watch?v=next1234567",
        duration=180,
        requester="Tester",
    )

    def slow_resolve(track, requester="", exclude=(), **kwargs: Any):
        time.sleep(0.15)
        return related

    monkeypatch.setattr(
        discord_bot, "resolve_music_tracks", lambda q, requester, limit: [current]
    )
    monkeypatch.setattr(discord_bot, "resolve_related_track", slow_resolve)
    monkeypatch.setattr(discord_bot, "MUSIC_HANDOFF_TIMEOUT", 0.05)
    monkeypatch.setattr(discord_bot, "AUTOPLAY_LOOKUP_TIMEOUT", 1.0)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        skip = music_interaction(voice_client, voice_channel=channel, guild=guild)
        await bot["commands"]["skip"](skip)
        assert state.current is not None and state.current.title == "Related Song"
        assert voice_client.playing and not voice_client.disconnected
        assert "Autoplay next" in "\n".join(skip.followup.messages)

    asyncio.run(scenario())


def test_song_end_does_not_wait_indefinitely_for_autoplay(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    current = Track(
        "First Song",
        "https://cdn.test/1",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    monkeypatch.setattr(
        discord_bot, "resolve_music_tracks", lambda q, requester, limit: [current]
    )
    monkeypatch.setattr(discord_bot, "AUTOPLAY_LOOKUP_TIMEOUT", 0.05)
    started = threading.Event()
    release = threading.Event()

    def resolve_related(track, requester="", exclude=(), **kwargs: Any):
        started.set()
        assert release.wait(timeout=2)
        return None

    monkeypatch.setattr(discord_bot, "resolve_related_track", resolve_related)

    async def scenario() -> None:
        try:
            await bot["commands"]["play"](
                music_interaction(voice_client, voice_channel=channel, guild=guild),
                "first",
            )
            state = discord_bot.MUSIC_PLAYERS[99]
            state.queue.clear()
            for _ in range(100):
                if started.is_set():
                    break
                await asyncio.sleep(0.01)
            assert started.is_set()
            voice_client.after(None)
            for _ in range(150):
                if voice_client.disconnected:
                    break
                await asyncio.sleep(0.01)
            assert voice_client.disconnected
            assert state.current is None
        finally:
            release.set()
            await asyncio.sleep(0.05)

    asyncio.run(scenario())


def test_failed_track_retries_once_then_advances_in_track_loop_mode(monkeypatch):
    from services.discord_music import MusicError, Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    first = Track(
        "First Song",
        "",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    second = Track(
        "Second Song",
        "https://cdn.test/2",
        webpage_url="https://www.youtube.com/watch?v=second12345",
        duration=90,
        requester="Tester",
    )
    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: [first, second],
    )
    calls: list[str] = []

    def resolve_stream(track):
        calls.append(track.title)
        if track.title == "First Song" and len(calls) > 1:
            raise MusicError("failed to reopen")
        return Track(
            track.title,
            "https://cdn.test/1",
            webpage_url=track.webpage_url,
            duration=track.duration,
            requester=track.requester,
        )

    monkeypatch.setattr(discord_bot, "resolve_track_stream", resolve_stream)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        assert state.current is not None and state.current.title == "First Song"
        state.loop = "track"
        assert state.current is not None
        state.current = Track(
            "First Song",
            "",
            webpage_url=state.current.webpage_url,
            duration=state.current.duration,
            requester=state.current.requester,
        )
        voice_client.after(None)
        for _ in range(100):
            if state.current is not None and state.current.title == "Second Song":
                break
            await asyncio.sleep(0.01)
        assert state.current is not None and state.current.title == "Second Song"
        assert calls == ["First Song", "First Song", "First Song"]
        assert voice_client.playing and not voice_client.disconnected

    asyncio.run(scenario())


def test_transient_replay_failure_retries_the_current_track_once(monkeypatch):
    from services.discord_music import Track

    bot, voice_client, guild = _music_bot(monkeypatch)
    channel = types.SimpleNamespace(id=100, name="music")
    first = Track(
        "First Song",
        "",
        webpage_url="https://www.youtube.com/watch?v=first123456",
        duration=120,
        requester="Tester",
    )
    second = Track(
        "Second Song",
        "https://cdn.test/2",
        webpage_url="https://www.youtube.com/watch?v=second12345",
        duration=90,
        requester="Tester",
    )
    monkeypatch.setattr(
        discord_bot,
        "resolve_music_tracks",
        lambda query, requester, limit: [first, second],
    )
    calls: list[str] = []

    def resolve_stream(track):
        calls.append(track.title)
        if track.title == "First Song" and len(calls) == 2:
            raise asyncio.TimeoutError()
        return Track(
            track.title,
            "https://cdn.test/1",
            webpage_url=track.webpage_url,
            duration=track.duration,
            requester=track.requester,
        )

    monkeypatch.setattr(discord_bot, "resolve_track_stream", resolve_stream)

    async def scenario() -> None:
        await bot["commands"]["play"](
            music_interaction(voice_client, voice_channel=channel, guild=guild),
            "first",
        )
        state = discord_bot.MUSIC_PLAYERS[99]
        assert state.current is not None and state.current.title == "First Song"
        state.loop = "track"
        state.current = Track(
            "First Song",
            "",
            webpage_url=state.current.webpage_url,
            duration=state.current.duration,
            requester=state.current.requester,
        )
        voice_client.after(None)
        for _ in range(100):
            if len(calls) >= 3 and voice_client.playing:
                break
            await asyncio.sleep(0.01)
        assert state.current is not None and state.current.title == "First Song"
        assert [track.title for track in state.queue] == ["Second Song"]
        assert calls == ["First Song", "First Song", "First Song"]
        assert voice_client.playing and not voice_client.disconnected

    asyncio.run(scenario())
