"""The optional Discord bot.

The bot runs in its own thread with its own event loop, keeps a bounded context
per channel, and saves each exchange through the history store. This module
never imports app; app.py starts and stops it.
"""

import asyncio
import importlib.util
import json
import re
import shlex
import shutil
import threading
import time
import uuid
from collections import deque
from typing import Any

import requests

from core.config import TOOL_CALL_BLOCK_PATTERN
from core.history import save_discord_turn, save_history
from core.log import log_event
from core.model_cache import remember_model_names
from core.prompts import build_system_prompt
from core.providers import (
    FALLBACK_MODELS,
    STATUS_CACHE,
    call_provider,
    clean_messages,
    list_models,
    model_names_for_autocomplete,
    provider_readiness,
    same_secret,
    schedule_model_list_refresh,
)
from core.provider_catalog import PROVIDER_LABELS, PROVIDERS
from core.settings import (
    SETTINGS_LOCK,
    discord_access_allowed,
    get_discord_token,
    load_settings,
    normalize_provider,
    normalize_visible_providers,
    save_settings,
)
from core.skills import list_skills
from core.tools import parse_tool_request, run_local_tool
from services.discord_music import (
    STREAM_RESOLUTION_BUDGET,
    GuildMusicState,
    MusicError,
    Track,
    format_timestamp,
    is_playlist_url,
    parse_timestamp,
    refresh_stream_url,
    render_nowplaying,
    render_queue,
    resolve_playlist,
    resolve_related_track,
    resolve_track_stream,
    resolve_tracks as resolve_music_tracks,
    sanitize_discord_text,
    youtube_video_id,
)


DISCORD_CONTEXTS: dict[str, deque[dict[str, str]]] = {}
DISCORD_CONVERSATION_IDS: dict[str, str] = {}
DISCORD_PENDING_SKILLS: dict[str, str] = {}
DISCORD_CONTEXT_LOCK = threading.Lock()
DISCORD_BOT: Any = None
DISCORD_THREAD: threading.Thread | None = None
DISCORD_LOOP: Any = None
DISCORD_ACTIVE_TOKEN = ""
MUSIC_PLAYERS: dict[int, GuildMusicState] = {}
MUSIC_HANDOFF_TIMEOUT = STREAM_RESOLUTION_BUDGET + 2.0
AUTOPLAY_LOOKUP_TIMEOUT = 45.0
AUTOPLAY_PREFETCH_BUDGET = AUTOPLAY_LOOKUP_TIMEOUT
_PYNACL_INSTALL_HINT = "Termux: pkg install python-pynacl; pip: pip install PyNaCl"
_DAVEY_INSTALL_HINT = (
    "Termux: ./install.sh (installs rust and maturin to build davey); "
    "pip: pip install davey==0.1.7"
)


def _voice_restart_message(package: str, install_hint: str) -> str:
    """Build the consistent stale-import message with install instructions."""
    return (
        f"{package} was installed after Discord started. Restart the app to load "
        f"voice support. If needed, install it with: {install_hint}."
    )


def music_environment_error(discord_module: Any) -> str | None:
    """Return why voice playback cannot start on this host, or None when ready."""
    if shutil.which("ffmpeg") is None:
        return (
            "FFmpeg is not installed on the host. Install it "
            "(Termux: pkg install ffmpeg) and restart the app."
        )
    try:
        nacl_installed = importlib.util.find_spec("nacl") is not None
    except (ImportError, ValueError):
        nacl_installed = False
    if not nacl_installed:
        return (
            f"Voice support needs PyNaCl on the host ({_PYNACL_INSTALL_HINT}) "
            "and a restart."
        )
    try:
        davey_installed = importlib.util.find_spec("davey") is not None
    except (ImportError, ValueError):
        davey_installed = False
    if not davey_installed:
        return (
            "Voice support needs davey 0.1.x for Discord DAVE encryption "
            f"({_DAVEY_INSTALL_HINT}) and a restart."
        )
    if getattr(discord_module, "FFmpegPCMAudio", None) is None:
        return "Voice support is not available in the installed discord.py package."
    voice_module = getattr(discord_module, "voice_client", None)
    if voice_module is not None:
        # These flags are discord.py internals, so use them only as a best-effort
        # stale-import hint when they explicitly exist and are False. The import
        # checks and FFmpegPCMAudio check above remain authoritative.
        if hasattr(voice_module, "has_nacl") and voice_module.has_nacl is False:
            return _voice_restart_message("PyNaCl", _PYNACL_INSTALL_HINT)
        if hasattr(voice_module, "has_dave") and voice_module.has_dave is False:
            return _voice_restart_message("davey", _DAVEY_INSTALL_HINT)
    return None


async def deny_discord_interaction(interaction: Any, autocomplete_type: Any) -> None:
    """Answer an interaction outside the allowlist with the correct response type.

    Discord rejects a normal message as the answer to an autocomplete
    interaction: that answer must be an autocomplete result, even when it has
    no choices. Sending the message anyway caused HTTP 400 code 50035.
    """
    if getattr(interaction, "type", None) == autocomplete_type:
        await interaction.response.autocomplete([])
        return
    await interaction.response.send_message(
        "This bot is limited to specific users or channels.",
        ephemeral=True,
    )


def send_discord_schedule_result(job: dict[str, Any], answer: str) -> None:
    """Send a scheduled job result to its configured Discord channel."""
    channel_id = str(job.get("discord_channel_id") or "").strip()
    if not channel_id:
        return
    if not channel_id.isdigit():
        raise ValueError("The Discord Channel ID must be a number")
    if DISCORD_BOT is None or DISCORD_LOOP is None or DISCORD_LOOP.is_closed():
        raise RuntimeError("The Discord bot is not connected yet")

    async def deliver() -> None:
        """Send the scheduled result chunks to the Discord channel."""
        channel = DISCORD_BOT.get_channel(int(channel_id))
        if channel is None:
            channel = await DISCORD_BOT.fetch_channel(int(channel_id))
        for chunk in split_discord_message(
            f"⏰ {job.get('name') or job.get('id') or 'Scheduled job'}\n\n{answer}"
        ):
            await channel.send(chunk)

    future = asyncio.run_coroutine_threadsafe(deliver(), DISCORD_LOOP)
    future.result(timeout=30)


def discord_status() -> dict[str, Any]:
    """Report whether the Discord bot is enabled, configured, and connected."""
    token = get_discord_token()
    return {
        "enabled": bool(load_settings().get("discord_enabled")),
        "configured": bool(token),
        "connected": bool(
            DISCORD_BOT and getattr(DISCORD_BOT, "is_ready", lambda: False)()
        ),
    }


def reload_discord_settings() -> None:
    """Refresh the values a running bot reads after the page saves settings.

    The bot loads settings for every turn, so a provider or model change already
    reaches the next message. This also drops the cached model and readiness
    lists so autocomplete and /status answer from the new target at once.
    """
    settings = load_settings()
    provider = normalize_provider(settings.get("provider"))
    STATUS_CACHE.clear()
    schedule_model_list_refresh(provider, settings)
    log_event(
        "discord.settings",
        "Reloaded the Discord provider and model",
        provider=provider,
        model=str(settings.get("model") or ""),
    )


def split_discord_message(text: str, limit: int = 2000) -> list[str]:
    """Split a long reply into Discord-sized message chunks.

    Prefer breaking at a newline so markdown and code blocks survive the
    split; fall back to a hard cut when one line alone fills a chunk.
    """
    text = str(text or "")
    if limit < 1:
        limit = 1
    chunks: list[str] = []
    while len(text) > limit:
        # Break just after the last newline inside the limit so joining the
        # chunks reproduces the original text exactly.
        newline = text.rfind("\n", 0, limit)
        cut = newline + 1 if newline >= 0 else limit
        chunks.append(text[:cut])
        text = text[cut:]
    if text:
        chunks.append(text)
    return chunks or ["(No response text)"]


# Words that turn a per-channel fallback off instead of naming a model.
FALLBACK_OFF_WORDS = frozenset({"off", "none", "disabled"})


def ticked_models(provider: str, settings: dict[str, Any]) -> list[str] | None:
    """Return the ids ticked for a provider in Settings, or None when unrestricted.

    ``load_settings`` normalizes ``visible_models``, so a missing entry means
    every model is offered — the rule the web chat picker applies too.
    """
    return settings.get("visible_models", {}).get(provider)


def unticked_model_message(
    provider: str, model: str, settings: dict[str, Any]
) -> str | None:
    """Return the refusal when the page's model shortlist hides this model."""
    ticked = ticked_models(provider, settings)
    if ticked is None or model in ticked:
        return None
    return (
        f"`{model}` is not ticked on the Providers and models page "
        f"for {PROVIDER_LABELS[provider]}. Tick it there, then try again."
    )


def shown_providers(settings: dict[str, Any]) -> list[str]:
    """Return the providers shown on the Providers and models page.

    An empty ``visible_providers`` means every provider, the rule the web
    Connection picker applies. The active provider stays on the list when the
    page hides it, so /models can always name the model in use.
    """
    chosen = normalize_visible_providers(settings.get("visible_providers"))
    ids = chosen or list(PROVIDERS)
    active = normalize_provider(settings.get("provider"))
    if active not in ids:
        ids.insert(0, active)
    return ids


async def model_listing(provider: str) -> str:
    """List the models ticked in Settings, marking the one in use."""
    settings = load_settings()
    active = normalize_provider(settings.get("provider"))
    current_model = str(settings.get("model") or "") if active == provider else ""
    ticked = ticked_models(provider, settings)
    try:
        names = [
            str(item["id"])
            for item in await asyncio.to_thread(list_models, provider, settings)
        ]
        remember_model_names(provider, names)
        note = ""
    except Exception as exc:
        # The fallback list keeps the reply useful while the API is down.
        names = list(FALLBACK_MODELS.get(provider, []))
        note = f"API unavailable — using the fallback list: {str(exc)[:200]}"
    total = len(names)
    title = f"Models for {PROVIDER_LABELS[provider]}"
    if ticked is not None:
        allowed = set(ticked)
        names = [name for name in names if name in allowed]
        title += f" ({len(names)} of {total} ticked)"
    # The web picker keeps the configured model selectable even when the
    # shortlist hides it, so it is never silently dropped here either.
    if current_model and current_model not in names:
        names.insert(0, current_model)
    rows = [
        ("✅ " if name == current_model else "• ") + f"`{name}`" for name in names[:25]
    ]
    if len(names) > 25:
        rows.append(f"… +{len(names) - 25} more")
    if not rows:
        rows = [
            "No models ticked in Settings."
            if ticked is not None
            else "No models available."
        ]
    return "\n".join(([title] if not note else [title, note]) + rows)


def stop_discord_bot() -> None:
    """Ask the running Discord client to close, if it is connected."""
    if (
        DISCORD_BOT is not None
        and DISCORD_LOOP is not None
        and not DISCORD_LOOP.is_closed()
    ):
        try:
            DISCORD_LOOP.call_soon_threadsafe(
                lambda: __import__("asyncio").create_task(DISCORD_BOT.close())
            )
        except RuntimeError:
            pass


def start_discord_bot() -> None:
    """Run the optional Discord client in a daemon thread beside Flask."""
    global DISCORD_BOT, DISCORD_THREAD, DISCORD_LOOP, DISCORD_ACTIVE_TOKEN
    settings = load_settings()
    token = get_discord_token(settings)
    if not settings.get("discord_enabled") or not token:
        return
    if (
        DISCORD_THREAD
        and DISCORD_THREAD.is_alive()
        and same_secret(DISCORD_ACTIVE_TOKEN, token)
    ):
        return
    if DISCORD_THREAD and DISCORD_THREAD.is_alive():
        stop_discord_bot()
    try:
        import discord
    except ImportError:
        log_event("discord.error", "discord.py is not installed")
        return
    MUSIC_PLAYERS.clear()

    intents = discord.Intents.default()
    intents.message_content = True
    prefix = str(settings.get("discord_prefix") or "!ai").strip() or "!ai"
    commands_synced = False
    # A reconnect fires READY again, so the pass is serialised and records each
    # guild only after its own cleanup returned.
    sync_state_lock = asyncio.Lock()
    cleared_guilds: set[int] = set()
    GUILD_CLEAR_ATTEMPTS = 3

    class AccessControlledCommandTree(discord.app_commands.CommandTree):
        """Reject slash commands from channels or users outside the allowlists."""

        async def interaction_check(self, interaction: Any) -> bool:
            if discord_access_allowed(
                load_settings(),
                getattr(interaction, "channel_id", ""),
                getattr(getattr(interaction, "user", None), "id", ""),
            ):
                return True
            await deny_discord_interaction(
                interaction, discord.InteractionType.autocomplete
            )
            return False

    class AIClient(discord.Client):
        async def on_ready(self) -> None:
            """Register the global commands and remove legacy guild copies."""
            nonlocal commands_synced
            uncleared = 0
            # Overlapping READY events must not write the same guild twice, so
            # the whole pass runs under one lock and rechecks the per-guild state.
            async with sync_state_lock:
                if not commands_synced:
                    try:
                        await command_tree.sync()
                        commands_synced = True
                        log_event(
                            "discord.commands", "Registered the Discord slash commands"
                        )
                    except Exception as exc:
                        log_event(
                            "discord.error",
                            "Could not register the Discord slash commands",
                            error=str(exc),
                        )
                # Global commands are the only registration, so the guild-scoped
                # copies left by older versions must go. If the global sync
                # failed, keep them: no commands is worse than duplicates.
                if commands_synced:
                    pending = [
                        guild for guild in self.guilds if guild.id not in cleared_guilds
                    ]
                    failures: list[str] = []
                    cleared_now = 0
                    for guild in pending:
                        last_error = ""
                        for attempt in range(1, GUILD_CLEAR_ATTEMPTS + 1):
                            try:
                                await remove_legacy_guild_commands(guild)
                            except Exception as exc:
                                last_error = f"{guild.id}: {exc}"
                                if attempt < GUILD_CLEAR_ATTEMPTS:
                                    await asyncio.sleep(2 ** (attempt - 1))
                            else:
                                cleared_guilds.add(guild.id)
                                cleared_now += 1
                                break
                        else:
                            failures.append(last_error)
                    if pending:
                        details: dict[str, Any] = {
                            "servers": len(self.guilds),
                            "cleared_now": cleared_now,
                        }
                        if failures:
                            details["failed"] = "; ".join(failures)[:300]
                        log_event(
                            "discord.commands",
                            "Cleared duplicate guild slash commands",
                            **details,
                        )
                    # A guild that never succeeded is retried on the next READY event.
                    uncleared = sum(
                        1 for guild in self.guilds if guild.id not in cleared_guilds
                    )
            if uncleared:
                log_event(
                    "discord.error",
                    "Could not clear guild slash commands on some guilds; retrying on the next connection",
                    uncleared=uncleared,
                )
            settings = load_settings()
            schedule_model_list_refresh(settings.get("provider", "openai"), settings)
            log_event("discord.connected", "Discord bot connected", user=str(self.user))

        async def on_message(self, message: Any) -> None:
            """Reply to mentions, prefixed messages, and DMs through the agent."""
            if message.author == self.user or getattr(message.author, "bot", False):
                return
            # Read the prefix per message: the page can change it without a
            # restart, like the provider and model.
            prefix = (
                str(load_settings().get("discord_prefix") or "!ai").strip() or "!ai"
            )
            if not discord_access_allowed(
                load_settings(),
                getattr(message.channel, "id", ""),
                getattr(message.author, "id", ""),
            ):
                log_event(
                    "discord.ignored",
                    "Ignored a Discord message outside the allowed users or channels",
                    channel=str(getattr(message.channel, "id", "")),
                    user=str(getattr(message.author, "id", "")),
                )
                return
            content = str(message.content or "").strip()
            mentioned = self.user and self.user in message.mentions
            if mentioned:
                content = re.sub(rf"<@!?{self.user.id}>", "", content).strip()
            elif content.lower().startswith(prefix.lower()):
                content = content[len(prefix) :].strip()
            elif message.guild is not None:
                return
            if not content:
                await message.reply(
                    f"Type a message after {prefix} or mention the bot to start chatting."
                )
                return

            context_key = str(message.channel.id)
            with DISCORD_CONTEXT_LOCK:
                pending_skill = DISCORD_PENDING_SKILLS.pop(context_key, "")
            answer = await ask_agent(
                context_key,
                content,
                getattr(message.channel, "name", "Discord"),
                allow_schedule_tools=member_is_admin(message.author),
                skills=[pending_skill] if pending_skill else None,
            )
            for chunk in split_discord_message(answer):
                await message.reply(chunk, mention_author=False)

    client = AIClient(intents=intents)
    command_tree = AccessControlledCommandTree(client)

    async def remove_legacy_guild_commands(guild: Any) -> None:
        """Remove the guild-scoped copies left by older versions."""
        command_tree.clear_commands(guild=guild)
        await command_tree.sync(guild=guild)

    def member_is_admin(member: Any) -> bool:
        """Return whether a guild member has server administrator rights."""
        permissions = getattr(member, "guild_permissions", None)
        return bool(getattr(permissions, "administrator", False))

    def is_server_admin(interaction: Any) -> bool:
        """Return whether the interaction author has server administrator rights."""
        return member_is_admin(getattr(interaction, "user", None))

    async def require_server_admin(interaction: Any) -> bool:
        """Reject an interaction unless the author is a server administrator."""
        if is_server_admin(interaction):
            return True
        await interaction.response.send_message(
            "This command is available to server administrators only.", ephemeral=True
        )
        return False

    async def check_model_availability(
        provider: str, model: str, settings: dict[str, Any]
    ) -> dict[str, Any]:
        """Check a provider and model off the event loop without saving settings."""
        probe_settings = dict(settings)
        probe_settings["provider"] = provider
        probe_settings["model"] = model
        return await asyncio.to_thread(provider_readiness, probe_settings, "en")

    async def ask_agent(
        context_key: str,
        content: str,
        channel_title: str = "Discord",
        allow_schedule_tools: bool = False,
        skills: list[str] | None = None,
    ) -> str:
        """Run one agent turn while keeping a short per-channel conversation.

        Schedule tools change what the server runs on a timer, so they are only
        auto-approved for a member who can already administer the server. A
        skill passed for one turn overrides the saved selection for that turn
        only, like the web page's /skill command.
        """
        with DISCORD_CONTEXT_LOCK:
            context = DISCORD_CONTEXTS.setdefault(context_key, deque(maxlen=12))
            context.append(
                {"role": "user", "content": content, "message_id": str(uuid.uuid4())}
            )
            messages = list(context)
        try:
            settings_for_chat = load_settings()
            if skills:
                available = {item["name"] for item in list_skills()}
                settings_for_chat["skills"] = list(
                    dict.fromkeys(name for name in skills if name in available)
                )
            settings_for_chat["system_prompt"] = build_system_prompt(
                settings_for_chat, messages, commands_enabled=False
            )
            messages = clean_messages(messages, settings_for_chat)
            fallback_used = ""
            try:
                answer, _usage = await asyncio.to_thread(
                    call_provider, messages, settings_for_chat
                )
            except requests.HTTPError as primary_error:
                channel_fallbacks = settings_for_chat.get("discord_fallback_models")
                channel_fallback = (
                    channel_fallbacks.get(context_key)
                    if isinstance(channel_fallbacks, dict)
                    else ""
                )
                fallback_model = str(
                    channel_fallback or settings_for_chat.get("fallback_model") or ""
                ).strip()
                fallback_provider = normalize_provider(
                    settings_for_chat.get("fallback_provider")
                )
                primary_provider = normalize_provider(settings_for_chat.get("provider"))
                status_code = (
                    primary_error.response.status_code
                    if primary_error.response is not None
                    else None
                )
                same_target = fallback_model == settings_for_chat.get("model") and (
                    bool(channel_fallback) or fallback_provider == primary_provider
                )
                can_fallback = (
                    bool(settings_for_chat.get("fallback_enabled"))
                    and fallback_model
                    and not same_target
                    and status_code in {400, 404, 429, 500, 502, 503, 504}
                )
                if not can_fallback:
                    raise
                if not channel_fallback:
                    if fallback_provider != primary_provider:
                        settings_for_chat["base_url"] = ""
                    settings_for_chat["provider"] = fallback_provider
                settings_for_chat["model"] = fallback_model
                answer, _usage = await asyncio.to_thread(
                    call_provider, messages, settings_for_chat
                )
                fallback_used = fallback_model
            for _ in range(3):
                try:
                    tool_request = parse_tool_request(answer)
                except ValueError:
                    tool_request = None
                if not tool_request:
                    break
                if tool_request["name"] not in {"create_schedule", "update_schedule"}:
                    break
                if not allow_schedule_tools:
                    log_event(
                        "discord.schedule_denied",
                        "Rejected a scheduled job created by a user without administrator rights",
                        channel=context_key,
                    )
                    stripped = TOOL_CALL_BLOCK_PATTERN.sub("", answer).strip()
                    answer = (
                        stripped
                        or "Creating or editing scheduled jobs is available to server administrators only."
                    )
                    break
                result = await asyncio.to_thread(
                    run_local_tool,
                    tool_request["name"],
                    tool_request["arguments"],
                    True,
                )
                messages.extend(
                    [
                        {"role": "assistant", "content": answer},
                        {
                            "role": "user",
                            "content": f"Scheduled job result:\n{json.dumps(result, ensure_ascii=False)}\n\nReply in plain text, confirming the name, the time, the Cron expression and what the AI will do. Never show a tool_call or JSON.",
                        },
                    ]
                )
                answer, _usage = await asyncio.to_thread(
                    call_provider, messages, settings_for_chat
                )
            if TOOL_CALL_BLOCK_PATTERN.search(answer):
                # A non-schedule tool request (or a schedule loop that ran
                # out of rounds) leaves the raw tool_call block in the
                # answer: it must never reach the user, the saved history,
                # or the channel context that the next turn replays.
                answer = TOOL_CALL_BLOCK_PATTERN.sub("", answer).strip() or (
                    "Sorry, I could not reply in plain text to that request."
                )
            with DISCORD_CONTEXT_LOCK:
                DISCORD_CONTEXTS[context_key].append(
                    {
                        "role": "assistant",
                        "content": answer,
                        "message_id": str(uuid.uuid4()),
                    }
                )
                conversation_id = DISCORD_CONVERSATION_IDS.setdefault(
                    context_key, str(uuid.uuid4())
                )
                history_messages = list(DISCORD_CONTEXTS[context_key])
            save_discord_turn(
                conversation_id,
                f"Discord · {channel_title}"[:100],
                history_messages,
            )
            log_event(
                "discord.message", "Replied to a Discord message", channel=context_key
            )
            if fallback_used:
                log_event(
                    "discord.fallback",
                    "Used the fallback model for Discord",
                    model=fallback_used,
                    channel=context_key,
                )
            return answer
        except Exception as exc:
            log_event(
                "discord.error",
                "Could not reply to the Discord message",
                error=str(exc),
            )
            return "Sorry, the AI could not be reached right now. Check the settings on the web page."

    @command_tree.command(
        name="clear", description="Clear this channel's conversation context"
    )
    async def clear_command(interaction: Any) -> None:
        """Handle the /clear slash command."""
        context_key = str(interaction.channel_id)
        with DISCORD_CONTEXT_LOCK:
            DISCORD_CONTEXTS.pop(context_key, None)
            DISCORD_CONVERSATION_IDS.pop(context_key, None)
            DISCORD_PENDING_SKILLS.pop(context_key, None)
        await interaction.response.send_message(
            "This channel's conversation context has been cleared."
        )

    @command_tree.command(
        name="new",
        description="Start a new chat and create a new history entry on the web",
    )
    async def new_command(interaction: Any) -> None:
        """Handle the /new slash command."""
        context_key = str(interaction.channel_id)
        channel_title = getattr(interaction.channel, "name", "Discord")
        conversation_id = str(uuid.uuid4())
        with DISCORD_CONTEXT_LOCK:
            DISCORD_CONTEXTS.pop(context_key, None)
            DISCORD_CONVERSATION_IDS[context_key] = conversation_id
            DISCORD_PENDING_SKILLS.pop(context_key, None)
        record = save_history(
            {
                "id": conversation_id,
                "title": f"Discord · {channel_title}"[:100],
                "messages": [],
            }
        )
        await interaction.response.send_message(
            f"Started a new chat; the history appears on the web immediately (ID: `{record['id'][:8]}`)"
        )

    async def model_autocomplete(interaction: Any, current_text: str) -> list[Any]:
        """Provide model id autocomplete choices for Discord commands."""
        settings = load_settings()
        selected = getattr(getattr(interaction, "namespace", None), "provider", None)
        # Namespace returns None for an option the user has not filled in yet.
        selected = getattr(selected, "value", selected) or settings.get(
            "provider", "openai"
        )
        selected_provider = normalize_provider(selected)
        try:
            # Answers from memory: a provider fetch would risk Discord's 3s limit.
            names = model_names_for_autocomplete(selected_provider, settings)
        except Exception as exc:
            log_event(
                "discord.models", "Model autocomplete failed", error=str(exc)[:200]
            )
            names = list(FALLBACK_MODELS.get(selected_provider, []))
        # The web page only offers models ticked in Settings, so the Discord
        # choices come from the same shortlist.
        ticked = ticked_models(selected_provider, settings)
        if ticked is not None:
            allowed = set(ticked)
            names = [name for name in names if name in allowed]
        query = str(current_text or "").strip().lower()
        return [
            discord.app_commands.Choice(name=name[:100], value=name[:100])
            for name in names
            if not query or query in name.lower()
        ][:25]

    async def provider_autocomplete(interaction: Any, current_text: str) -> list[Any]:
        """Offer the providers shown on the Providers and models page."""
        settings = load_settings()
        query = str(current_text or "").strip().lower()
        choices: list[Any] = []
        for provider_id in shown_providers(settings):
            label = PROVIDER_LABELS[provider_id]
            if not query or query in provider_id.lower() or query in label.lower():
                choices.append(
                    discord.app_commands.Choice(name=label[:100], value=provider_id)
                )
        return choices[:25]

    @command_tree.command(
        name="models", description="Change the AI agent's provider and model"
    )
    @discord.app_commands.autocomplete(
        provider=provider_autocomplete, model=model_autocomplete
    )
    async def models_command(
        interaction: Any,
        provider: str | None = None,
        model: str | None = None,
    ) -> None:
        """Handle the /models slash command."""
        settings = load_settings()
        if provider:
            # Autocomplete still lets someone type an id, so the page stays the
            # only source of providers.
            wanted = str(provider).strip().lower()
            if wanted not in shown_providers(settings):
                await interaction.response.send_message(
                    "That provider is not shown on the Providers and models page. "
                    "Pick one from the autocomplete list, or tick it on that page first.",
                    ephemeral=True,
                )
                return
        selected_provider = normalize_provider(provider or settings.get("provider"))
        if model and not await require_server_admin(interaction):
            return
        await interaction.response.defer()
        if not model or not model.strip():
            await interaction.followup.send(await model_listing(selected_provider))
            return
        # The web picker offers only the ticked models, so /models refuses any
        # other id instead of switching to a model the page hides.
        wanted_model = model.strip()[:200]
        refusal = unticked_model_message(selected_provider, wanted_model, settings)
        if refusal:
            await interaction.followup.send(refusal)
            return
        # Read-modify-write under the same lock as /api/settings and /fallback,
        # so a concurrent settings change is not overwritten.
        with SETTINGS_LOCK:
            current = load_settings()
            # A base URL belongs to one provider; clearing it keeps the new
            # provider's key from being sent to the previous endpoint (the same
            # rule /api/settings applies).
            if normalize_provider(current.get("provider")) != selected_provider:
                current["base_url"] = ""
            current["provider"] = selected_provider
            current["model"] = model.strip()[:200]
            save_settings(current)
        STATUS_CACHE.clear()
        availability = await check_model_availability(
            selected_provider, current["model"], current
        )
        state = (
            "ready"
            if availability.get("ready")
            else f"not available yet: {availability.get('reason', 'check failed')}"
        )
        await interaction.followup.send(
            f"Agent changed to `{PROVIDER_LABELS[selected_provider]}` / `{current['model']}` · {state}"
        )

    @command_tree.command(name="ping", description="Check the Discord bot latency")
    async def ping_command(interaction: Any) -> None:
        """Handle the /ping slash command."""
        latency_ms = round(client.latency * 1000)
        await interaction.response.send_message(
            f"Pong! Discord latency: `{latency_ms} ms`"
        )

    @command_tree.command(name="skills", description="List available skills")
    async def skills_command(interaction: Any) -> None:
        """Handle the /skills slash command."""
        names = [str(item["name"]) for item in list_skills()]
        text = (
            "Available skills:\n" + "\n".join(f"• `/skill {name}`" for name in names)
            if names
            else "No skills found in the skills folder."
        )
        await interaction.response.defer()
        for chunk in split_discord_message(text):
            await interaction.followup.send(chunk)

    async def skill_autocomplete(interaction: Any, current_text: str) -> list[Any]:
        """Offer the skills found in the skills folder."""
        query = str(current_text or "").strip().lower()
        return [
            discord.app_commands.Choice(name=name[:100], value=name[:100])
            for name in (str(item["name"]) for item in list_skills())
            if not query or query in name.lower()
        ][:25]

    @command_tree.command(
        name="skill", description="Apply a skill to the next message or a given prompt"
    )
    @discord.app_commands.autocomplete(name=skill_autocomplete)
    async def skill_command(
        interaction: Any, name: str, prompt: str | None = None
    ) -> None:
        """Handle the /skill slash command."""
        wanted = str(name or "").strip()
        available = [str(item["name"]) for item in list_skills()]
        resolved = next((item for item in available if item == wanted), "") or next(
            (item for item in available if item.lower() == wanted.lower()), ""
        )
        if not resolved:
            await interaction.response.send_message(
                f"Skill `{wanted}` was not found. Use /skills to list available skills.",
                ephemeral=True,
            )
            return
        context_key = str(interaction.channel_id)
        if prompt and prompt.strip():
            await interaction.response.defer()
            answer = await ask_agent(
                context_key,
                prompt.strip(),
                getattr(interaction.channel, "name", "Discord"),
                allow_schedule_tools=is_server_admin(interaction),
                skills=[resolved],
            )
            for chunk in split_discord_message(answer):
                await interaction.followup.send(chunk)
            return
        with DISCORD_CONTEXT_LOCK:
            DISCORD_PENDING_SKILLS[context_key] = resolved
        await interaction.response.send_message(
            f"Skill `{resolved}` will apply to the next message in this channel."
        )

    @command_tree.command(
        name="fallback", description="Set a fallback model for this Discord channel"
    )
    @discord.app_commands.autocomplete(model=model_autocomplete)
    async def fallback_command(interaction: Any, model: str | None = None) -> None:
        """Handle the /fallback slash command for a channel."""
        current = load_settings()
        channel_key = str(interaction.channel_id)
        channel_fallbacks = current.get("discord_fallback_models")
        if not isinstance(channel_fallbacks, dict):
            channel_fallbacks = {}
        if not model or not model.strip():
            await interaction.response.defer()
            # The channel override wins over the global fallback, so only the
            # model that would actually be used is shown and checked.
            provider = normalize_provider(current.get("provider", "openai"))
            channel_model = channel_fallbacks.get(channel_key)
            global_model = (
                str(current.get("fallback_model") or "").strip()
                if current.get("fallback_enabled")
                else ""
            )
            fallback_model = channel_model or global_model
            if not fallback_model:
                fallback_line = "Fallback: not configured"
            else:
                fallback_provider = (
                    provider
                    if channel_model
                    else normalize_provider(current.get("fallback_provider"))
                )
                availability = await check_model_availability(
                    fallback_provider, fallback_model, current
                )
                state = (
                    "ready"
                    if availability.get("ready")
                    else availability.get("reason", "check failed")
                )
                scope = " · channel" if channel_model else ""
                fallback_line = f"Fallback: {PROVIDER_LABELS[fallback_provider]} / `{fallback_model}`{scope} · {state}"
            await interaction.followup.send(
                f"{fallback_line}\n"
                f"Provider: {PROVIDER_LABELS[provider]}\n"
                f"Model: `{current.get('model') or 'not selected'}`"
            )
            return
        if not await require_server_admin(interaction):
            return
        await interaction.response.defer()
        wanted_model = model.strip()[:200]
        # A channel fallback runs on the current provider, so the page's
        # shortlist for that provider applies here too. The off words below are
        # not model ids and always pass.
        if wanted_model.lower() not in FALLBACK_OFF_WORDS:
            refusal = unticked_model_message(
                normalize_provider(current.get("provider", "openai")),
                wanted_model,
                load_settings(),
            )
            if refusal:
                await interaction.followup.send(refusal)
                return
        # Reload after the defer and change only this key, so a concurrent
        # /api/settings save (allowlists etc.) is not overwritten by the stale
        # snapshot captured before the awaits.
        with SETTINGS_LOCK:
            latest = load_settings()
            latest_fallbacks = latest.get("discord_fallback_models")
            if not isinstance(latest_fallbacks, dict):
                latest_fallbacks = {}
            if wanted_model.lower() in FALLBACK_OFF_WORDS:
                latest_fallbacks.pop(channel_key, None)
                message = "Fallback is off for this channel (the main fallback is used if one is set)."
            else:
                latest_fallbacks[channel_key] = wanted_model
                message = f"Fallback model for this channel set to `{latest_fallbacks[channel_key]}`."
            latest["discord_fallback_models"] = latest_fallbacks
            save_settings(latest)
        if channel_key in latest_fallbacks:
            availability = await check_model_availability(
                latest.get("provider", "openai"), latest_fallbacks[channel_key], latest
            )
            state = (
                "ready"
                if availability.get("ready")
                else f"not available yet: {availability.get('reason', 'check failed')}"
            )
            message += f" · {state}"
        await interaction.followup.send(message)

    @command_tree.command(name="status", description="Check the AI agent status")
    async def status_command(interaction: Any) -> None:
        """Handle the /status slash command."""
        await interaction.response.defer()
        current = load_settings()
        availability = await check_model_availability(
            current.get("provider", "openai"), current.get("model", ""), current
        )
        state = (
            "ready"
            if availability.get("ready")
            else f"unavailable: {availability.get('reason', 'check failed')}"
        )
        await interaction.followup.send(
            f"Discord: connected\nProvider: {current.get('provider', 'openai')}\nModel: {current.get('model', 'not selected')}\nAI status: {state}"
        )

    @command_tree.command(
        name="model", description="Show or change the model the agent uses"
    )
    @discord.app_commands.autocomplete(model=model_autocomplete)
    async def model_command(interaction: Any, model: str | None = None) -> None:
        """Handle the /model slash command."""
        if model and model.strip() and not await require_server_admin(interaction):
            return
        await interaction.response.defer()
        current = load_settings()
        provider = normalize_provider(current.get("provider", "openai"))
        if not model or not model.strip():
            # The same three lines the web page prints for /model.
            availability = await check_model_availability(
                provider, str(current.get("model") or ""), current
            )
            state = (
                "ready"
                if availability.get("ready")
                else f"not ready: {availability.get('reason', 'check failed')}"
            )
            await interaction.followup.send(
                f"Provider: {PROVIDER_LABELS[provider]}\n"
                f"Model: `{current.get('model') or 'not selected'}`\n"
                f"Status: {state}"
            )
            return
        # The page's shortlist applies here too, so /model cannot pick a model
        # the web picker hides.
        wanted_model = model.strip()[:200]
        refusal = unticked_model_message(provider, wanted_model, current)
        if refusal:
            await interaction.followup.send(refusal)
            return
        # Only the model changes: the provider and its base URL stay as they are.
        with SETTINGS_LOCK:
            latest = load_settings()
            latest["model"] = wanted_model
            save_settings(latest)
        STATUS_CACHE.clear()
        availability = await check_model_availability(provider, latest["model"], latest)
        state = (
            "ready"
            if availability.get("ready")
            else f"not available yet: {availability.get('reason', 'check failed')}"
        )
        await interaction.followup.send(
            f"Model changed to `{latest['model']}` on `{PROVIDER_LABELS[provider]}` · {state}"
        )

    def _music_state(guild_id: int) -> GuildMusicState:
        """Return the per-server music state, creating it on first use."""
        state = MUSIC_PLAYERS.get(guild_id)
        if state is None:
            state = GuildMusicState()
            MUSIC_PLAYERS[guild_id] = state
        return state

    async def _notify_music(guild_id: int, text: str) -> None:
        """Send a playback notice to the text channel that started the queue."""
        state = MUSIC_PLAYERS.get(guild_id)
        if state is None or not state.notify_channel_id:
            return
        channel = None
        getter = getattr(client, "get_channel", None)
        if callable(getter):
            channel = getter(state.notify_channel_id)
        if channel is None:
            fetcher = getattr(client, "fetch_channel", None)
            if callable(fetcher):
                try:
                    channel = await fetcher(state.notify_channel_id)
                except Exception:
                    channel = None
        if channel is None:
            return
        for chunk in split_discord_message(text):
            try:
                await channel.send(chunk)
            except Exception as exc:
                log_event(
                    "discord.music",
                    "Could not send a music notice",
                    error=str(exc)[:200],
                )
                return

    async def _guild_music_state(interaction: Any) -> GuildMusicState | None:
        """Return the server music state, refusing commands outside a server."""
        guild = getattr(interaction, "guild", None)
        guild_id = getattr(guild, "id", None)
        if guild is None or guild_id is None:
            await interaction.response.send_message(
                "Music commands work only in a server voice channel.", ephemeral=True
            )
            return None
        return _music_state(int(guild_id))

    async def _ensure_music_voice(
        interaction: Any, *, join: bool
    ) -> GuildMusicState | None:
        """Find the server voice client, joining the author's channel when asked."""
        guild = getattr(interaction, "guild", None)
        guild_id = getattr(guild, "id", None)
        if guild is None or guild_id is None:
            await interaction.response.send_message(
                "Music commands work only in a server voice channel.", ephemeral=True
            )
            return None
        state = _music_state(int(guild_id))
        voice_client = getattr(guild, "voice_client", None)
        if voice_client is not None:
            connected = getattr(voice_client, "is_connected", lambda: True)
            if not connected():
                voice_client = None
        if join:
            member = getattr(interaction, "user", None)
            channel = getattr(getattr(member, "voice", None), "channel", None)
            if channel is None:
                await interaction.response.send_message(
                    "Join a voice channel first, then use /play.", ephemeral=True
                )
                return None
            if voice_client is None:
                try:
                    voice_client = await channel.connect()
                except Exception as exc:
                    log_event(
                        "discord.music",
                        "Could not join the voice channel",
                        error=str(exc)[:200],
                    )
                    await interaction.response.send_message(
                        "I could not join your voice channel. Check that I can Connect and Speak there.",
                        ephemeral=True,
                    )
                    return None
                if voice_client is None:
                    voice_client = getattr(guild, "voice_client", None)
                if voice_client is None:
                    await interaction.response.send_message(
                        "I could not join your voice channel.", ephemeral=True
                    )
                    return None
            else:
                current_channel = getattr(voice_client, "channel", None)
                if current_channel is not None and getattr(
                    current_channel, "id", None
                ) != getattr(channel, "id", None):
                    mover = getattr(voice_client, "move_to", None)
                    if callable(mover):
                        try:
                            await mover(channel)
                        except Exception as exc:
                            log_event(
                                "discord.music",
                                "Could not move to the voice channel",
                                error=str(exc)[:200],
                            )
                            await interaction.response.send_message(
                                "I could not move to your voice channel. Check my Connect and Speak permissions.",
                                ephemeral=True,
                            )
                            return None
        if voice_client is None:
            await interaction.response.send_message(
                "I am not in a voice channel. Use /play first.", ephemeral=True
            )
            return None
        state.voice_client = voice_client
        state.event_loop = asyncio.get_running_loop()
        channel_id = getattr(interaction, "channel_id", None)
        try:
            if channel_id is not None:
                state.notify_channel_id = int(channel_id)
        except (TypeError, ValueError):
            pass
        return state

    def _cancel_autoplay_prefetch(state: GuildMusicState) -> None:
        """Stop a background autoplay lookup and drop its result."""
        task = state.autoplay_prefetch
        state.autoplay_prefetch = None
        state.autoplay_prefetch_source = None
        if task is not None and not task.done():
            task.cancel()

    def _autoplay_exclude(state: GuildMusicState) -> tuple[Track, ...]:
        """Snapshot the recently played tracks for an autoplay lookup."""
        return tuple(state.recently_played)

    def _start_autoplay_prefetch(state: GuildMusicState, track: Track) -> None:
        """Look up the related autoplay track while *track* is still playing."""
        if (
            state.loop != "off"
            or state.queue
            or not youtube_video_id(track.webpage_url)
        ):
            _cancel_autoplay_prefetch(state)
            return
        if state.autoplay_prefetch is not None:
            source = state.autoplay_prefetch_source
            if source is track or (
                source is not None
                and youtube_video_id(source.webpage_url)
                == youtube_video_id(track.webpage_url)
            ):
                state.autoplay_prefetch_source = track
                return
        _cancel_autoplay_prefetch(state)
        loop = state.event_loop or asyncio.get_running_loop()

        exclude = _autoplay_exclude(state)

        async def prefetch() -> Track | None:
            try:
                return await asyncio.to_thread(
                    resolve_related_track,
                    track,
                    track.requester,
                    exclude,
                    deadline=time.monotonic() + AUTOPLAY_PREFETCH_BUDGET,
                )
            except Exception as exc:
                log_event(
                    "discord.music",
                    "Could not prefetch an autoplay track",
                    error=str(exc)[:200],
                )
                return None

        state.autoplay_prefetch_source = track
        state.autoplay_prefetch = loop.create_task(prefetch())

    def _maybe_start_autoplay_prefetch(state: GuildMusicState) -> None:
        """Start the prefetch again after the queue or loop mode changes."""
        if state.current is None:
            _cancel_autoplay_prefetch(state)
            return
        _start_autoplay_prefetch(state, state.current)

    def _cancel_queue_prefetch(state: GuildMusicState) -> None:
        """Stop a background stream lookup for queued playlist tracks."""
        task = state.queue_prefetch
        state.queue_prefetch = None
        if task is not None and not task.done():
            task.cancel()

    def _start_queue_prefetch(state: GuildMusicState) -> None:
        """Resolve stream URLs for the next queued tracks in the background."""
        _cancel_queue_prefetch(state)
        pending = [track for track in state.queue[:3] if not track.stream_url.strip()]
        if not pending:
            return
        loop = state.event_loop or asyncio.get_running_loop()

        async def resolve_one(track: Track) -> tuple[Track, Track | None]:
            try:
                return track, await asyncio.to_thread(resolve_track_stream, track)
            except Exception as exc:
                log_event(
                    "discord.music",
                    "Could not prefetch a queued stream",
                    error=str(exc)[:200],
                )
                return track, None

        async def worker() -> None:
            results = await asyncio.gather(*(resolve_one(track) for track in pending))
            for original, resolved in results:
                if resolved is None:
                    continue
                for index, item in enumerate(state.queue):
                    if item is original:
                        state.queue[index] = resolved
                        break

        state.queue_prefetch = loop.create_task(worker())

    def _play_track_on_client(
        guild_id: int,
        state: GuildMusicState,
        voice_client: Any,
        track: Track,
        start_seconds: int = 0,
    ) -> None:
        """Start one track and register the completion callback."""
        loop = state.event_loop or asyncio.get_running_loop()
        state.event_loop = loop
        state.generation += 1
        token = state.generation
        state.current = track
        state.remember_played(track)
        state.mark_started(start_seconds)
        before_parts: list[str] = []
        if track.user_agent.strip():
            before_parts.append(f"-user_agent {shlex.quote(track.user_agent.strip())}")
        if start_seconds > 0:
            before_parts.append(f"-ss {int(start_seconds)}")
        before_parts.append("-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5")
        audio = discord.FFmpegPCMAudio(
            track.stream_url,
            before_options=" ".join(before_parts),
            options="-vn",
        )
        source: Any = audio
        transformer = getattr(discord, "PCMVolumeTransformer", None)
        if transformer is not None:
            source = transformer(audio, volume=state.volume)

        def after(error: Any, playback_token: int = token) -> None:
            if error is not None:
                log_event(
                    "discord.music",
                    "Playback stopped with an error",
                    error=str(error)[:200],
                )
            if loop.is_closed():
                return

            def schedule() -> None:
                loop.create_task(_handle_track_end(guild_id, playback_token))

            loop.call_soon_threadsafe(schedule)

        voice_client.play(source, after=after)
        _start_autoplay_prefetch(state, track)

    async def _play_next(guild_id: int, *, manual: bool = False) -> Track | None:
        """Advance the queue and start the next playable track."""
        state = MUSIC_PLAYERS.get(guild_id)
        if state is None:
            return None
        voice_client = state.voice_client
        if voice_client is None:
            state.current = None
            return None
        connected = getattr(voice_client, "is_connected", lambda: True)
        if not connected():
            state.current = None
            return None
        attempts = len(state.queue) * 2 + 4
        advance_manually = manual
        retry_pending: Track | None = None
        for _ in range(attempts):
            if retry_pending is not None:
                pending = retry_pending
                retry_pending = None
                can_retry = False
            else:
                pending = state.next_track(manual=advance_manually)
                # After a failure and its retry, advance past the track so loop
                # modes cannot repeat it forever.
                advance_manually = True
                can_retry = True
            state.current = pending
            if pending is None:
                return None
            try:
                track = pending
                if not pending.stream_url.strip():
                    track = await asyncio.wait_for(
                        asyncio.to_thread(resolve_track_stream, pending),
                        timeout=MUSIC_HANDOFF_TIMEOUT,
                    )
                    if state.current is not pending:
                        return None
                    state.current = track
                _play_track_on_client(guild_id, state, voice_client, track)
                _start_queue_prefetch(state)
                return track
            except asyncio.TimeoutError:
                log_event(
                    "discord.music",
                    "Timed out starting a track",
                    timeout=str(MUSIC_HANDOFF_TIMEOUT),
                )
                if can_retry:
                    retry_pending = pending
            except Exception as exc:
                log_event(
                    "discord.music",
                    "Could not start a track",
                    error=str(exc)[:200],
                )
                if can_retry:
                    retry_pending = pending
        state.current = None
        return None

    async def _wait_autoplay_prefetch(
        state: GuildMusicState,
        voice_client: Any,
        finished: Track,
        token: int,
    ) -> tuple[Track | None, str | None]:
        """Return a prefetched related track and the failure reason if any."""
        task = state.autoplay_prefetch
        if task is not None and state.autoplay_prefetch_source is finished:
            state.autoplay_prefetch = None
            state.autoplay_prefetch_source = None
            if task.done():
                if task.cancelled():
                    log_event(
                        "discord.music",
                        "Autoplay prefetch was cancelled",
                        reason="prefetch_cancelled",
                    )
                    return None, "prefetch_cancelled"
                error = task.exception()
                if error is not None:
                    log_event(
                        "discord.music",
                        "Could not load an autoplay track",
                        reason="prefetch_error",
                        error=str(error)[:200],
                    )
                    return None, "prefetch_error"
                related = task.result()
                if related is None:
                    log_event(
                        "discord.music",
                        "Autoplay prefetch returned no track",
                        reason="prefetch_empty",
                    )
                    return None, "prefetch_empty"
                return related, None
            timeout = AUTOPLAY_LOOKUP_TIMEOUT
            try:
                related = await asyncio.wait_for(task, timeout=timeout)
            except asyncio.TimeoutError:
                log_event(
                    "discord.music",
                    "Timed out waiting for an autoplay prefetch",
                    timeout=str(timeout),
                    reason="prefetch_timeout",
                )
                if state.generation != token or state.voice_client is not voice_client:
                    return None, "state_changed"
                return None, "prefetch_timeout"
            except asyncio.CancelledError:
                log_event(
                    "discord.music",
                    "Autoplay prefetch was cancelled",
                    reason="prefetch_cancelled",
                )
                return None, "prefetch_cancelled"
            except Exception as exc:
                log_event(
                    "discord.music",
                    "Could not load an autoplay track",
                    reason="prefetch_error",
                    error=str(exc)[:200],
                )
                if state.generation != token or state.voice_client is not voice_client:
                    return None, "state_changed"
                return None, "prefetch_error"
            if state.generation != token or state.voice_client is not voice_client:
                log_event(
                    "discord.music",
                    "Skipped autoplay because playback state changed",
                    reason="state_changed",
                )
                return None, "state_changed"
            if related is None:
                log_event(
                    "discord.music",
                    "Autoplay prefetch returned no track",
                    reason="prefetch_empty",
                )
                return None, "prefetch_empty"
            return related, None
        if task is not None:
            log_event(
                "discord.music",
                "Dropped an autoplay prefetch for a different track",
                reason="prefetch_source_mismatch",
            )
        _cancel_autoplay_prefetch(state)
        log_event(
            "discord.music",
            "Started a new related track lookup",
            reason="prefetch_missing",
        )
        return None, "prefetch_missing"

    async def _lookup_related_autoplay(
        state: GuildMusicState, finished: Track
    ) -> tuple[Track | None, str | None]:
        """Resolve a related track now and return the failure reason if any."""
        timeout = AUTOPLAY_LOOKUP_TIMEOUT
        try:
            exclude = _autoplay_exclude(state)
            related = await asyncio.wait_for(
                asyncio.to_thread(
                    resolve_related_track,
                    finished,
                    finished.requester,
                    exclude,
                    deadline=time.monotonic() + timeout,
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            log_event(
                "discord.music",
                "Timed out loading an autoplay track",
                timeout=str(timeout),
                reason="autoplay_timeout",
            )
            return None, "autoplay_timeout"
        except Exception as exc:
            log_event(
                "discord.music",
                "Could not load an autoplay track",
                reason="autoplay_error",
                error=str(exc)[:200],
            )
            return None, "autoplay_error"
        if related is None:
            log_event(
                "discord.music",
                "No related autoplay track was available",
                reason="no_related_track",
            )
            return None, "no_related_track"
        return related, None

    async def _handle_track_end(guild_id: int, token: int) -> None:
        """Move to the next track, autoplay a related one, or disconnect."""
        state = MUSIC_PLAYERS.get(guild_id)
        if state is None or state.generation != token:
            log_event(
                "discord.music",
                "Ignored a stale track-end callback",
                reason="missing_state" if state is None else "stale_generation",
            )
            return
        voice_client = state.voice_client
        finished = state.current
        track = await _play_next(guild_id)
        if track is not None:
            await _notify_music(guild_id, render_nowplaying(state))
            return
        queue_generation = state.queue_generation
        leave_reason = "queue_empty"

        async def play_new_queue() -> bool:
            """Start tracks added while a lookup was pending, keeping user order."""
            if not state.queue:
                return False
            started = await _play_next(guild_id)
            if started is not None:
                await _notify_music(guild_id, render_nowplaying(state))
                return True
            if state.queue:
                log_event(
                    "discord.music",
                    "Could not start queued tracks after playback ended",
                    queued=str(len(state.queue)),
                )
                return True
            return False

        autoplay_allowed = (
            finished is not None
            and state.loop == "off"
            and voice_client is not None
            and getattr(voice_client, "is_connected", lambda: False)()
        )
        if autoplay_allowed:
            related, reason = await _wait_autoplay_prefetch(
                state, voice_client, finished, token
            )
            if reason == "state_changed":
                return
            if reason is not None:
                leave_reason = reason
            if await play_new_queue():
                return
            if related is None:
                related, reason = await _lookup_related_autoplay(state, finished)
                if reason is not None:
                    leave_reason = reason
            if state.generation != token or state.voice_client is not voice_client:
                log_event(
                    "discord.music",
                    "Skipped autoplay because playback state changed",
                    reason="state_changed",
                )
                return
            if await play_new_queue():
                return
            if state.current is None and related is not None:
                connected = getattr(voice_client, "is_connected", lambda: False)
                if connected():
                    state.enqueue([related])
                    started = await _play_next(guild_id)
                    if started is not None:
                        await _notify_music(
                            guild_id,
                            f"🎵 Autoplay next:\n{render_nowplaying(state)}",
                        )
                        return
                    leave_reason = "autoplay_start_failed"
                    log_event(
                        "discord.music",
                        "Could not start the related autoplay track",
                        reason=leave_reason,
                    )
                else:
                    leave_reason = "voice_disconnected"
                    log_event(
                        "discord.music",
                        "Autoplay stopped because the voice connection closed",
                        reason=leave_reason,
                    )
            elif related is not None:
                leave_reason = "playback_already_active"
                log_event(
                    "discord.music",
                    "Autoplay skipped because another track is active",
                    reason=leave_reason,
                )
        else:
            if finished is None:
                leave_reason = "no_current_track"
            elif state.loop != "off":
                leave_reason = "loop_mode_enabled"
            elif voice_client is None:
                leave_reason = "no_voice_client"
            else:
                leave_reason = "voice_disconnected"
            log_event(
                "discord.music",
                "Autoplay skipped",
                reason=leave_reason,
                loop=state.loop,
            )
        if state.generation != token:
            log_event(
                "discord.music",
                "Ignored track end after playback changed",
                reason="stale_generation",
            )
            return
        if await play_new_queue():
            return
        if state.queue_generation != queue_generation and state.queue:
            log_event(
                "discord.music",
                "Playback handed off to newly queued tracks",
                reason="queue_changed",
            )
            return
        log_event(
            "discord.music",
            "Queue finished. Leaving the voice channel.",
            reason=leave_reason,
            loop=state.loop,
            queued=str(len(state.queue)),
        )
        _cancel_autoplay_prefetch(state)
        _cancel_queue_prefetch(state)
        state.queue.clear()
        state.current = None
        state.clear_recently_played()
        if state.notify_channel_id:
            await _notify_music(guild_id, "Queue finished. Leaving the voice channel.")
        if voice_client is not None:
            connected = getattr(voice_client, "is_connected", lambda: False)
            if connected():
                try:
                    await voice_client.disconnect()
                except Exception as exc:
                    log_event(
                        "discord.music",
                        "Could not leave the voice channel",
                        error=str(exc)[:200],
                    )
        state.voice_client = None

    async def _send_music_notice(interaction: Any, text: str) -> None:
        """Send a possibly long music reply after the interaction is deferred."""
        for chunk in split_discord_message(text):
            await interaction.followup.send(chunk)

    @command_tree.command(
        name="play", description="Play a song, playlist or stream from a name or link"
    )
    async def play_command(interaction: Any, query: str) -> None:
        """Handle the /play slash command."""
        dependency_error = music_environment_error(discord)
        if dependency_error:
            await interaction.response.send_message(dependency_error, ephemeral=True)
            return
        if not str(query or "").strip():
            await interaction.response.send_message(
                "Give a song name or a link.", ephemeral=True
            )
            return
        state = await _ensure_music_voice(interaction, join=True)
        if state is None:
            return
        guild_id = int(interaction.guild.id)
        member = getattr(interaction, "user", None)
        requester = str(
            getattr(member, "display_name", None)
            or getattr(member, "name", None)
            or getattr(member, "id", "")
        )
        await interaction.response.defer()
        text = str(query).strip()
        try:
            if is_playlist_url(text):
                tracks = await asyncio.to_thread(resolve_playlist, text, requester, 50)
            else:
                tracks = await asyncio.to_thread(
                    resolve_music_tracks, text, requester, 50
                )
        except MusicError as exc:
            await interaction.followup.send(f"Could not play that: {exc}")
            return
        except Exception as exc:
            log_event(
                "discord.music",
                "Could not resolve a music request",
                error=str(exc)[:200],
            )
            await interaction.followup.send(
                "Could not load that track. Check the link and try again."
            )
            return
        state = _music_state(guild_id)
        voice_client = state.voice_client
        active = bool(
            voice_client and (voice_client.is_playing() or voice_client.is_paused())
        )
        state.enqueue(tracks)
        started: Track | None = None
        if not active:
            started = await _play_next(guild_id)
            if started is None and not state.queue:
                await interaction.followup.send(
                    "Could not start playback for that track."
                )
                return
        if active:
            _start_queue_prefetch(state)
        if started is not None:
            await _send_music_notice(interaction, render_nowplaying(state))
            return
        if len(tracks) == 1:
            title = sanitize_discord_text(tracks[0].title)
            await interaction.followup.send(
                f"Added **{title}** to the queue · `{len(state.queue)}` queued"
            )
        else:
            await interaction.followup.send(
                f"Added `{len(tracks)}` tracks to the queue · `{len(state.queue)}` queued"
            )

    @command_tree.command(name="pause", description="Pause the current song")
    async def pause_command(interaction: Any) -> None:
        """Handle the /pause slash command."""
        state = await _ensure_music_voice(interaction, join=False)
        if state is None:
            return
        voice_client = state.voice_client
        if not voice_client.is_playing():
            await interaction.response.send_message(
                "Nothing is playing right now.", ephemeral=True
            )
            return
        voice_client.pause()
        state.mark_paused()
        await interaction.response.send_message("Paused playback.")

    @command_tree.command(name="resume", description="Resume a paused song")
    async def resume_command(interaction: Any) -> None:
        """Handle the /resume slash command."""
        state = await _ensure_music_voice(interaction, join=False)
        if state is None:
            return
        voice_client = state.voice_client
        if not voice_client.is_paused():
            await interaction.response.send_message(
                "Playback is not paused.", ephemeral=True
            )
            return
        voice_client.resume()
        state.mark_resumed()
        await interaction.response.send_message("Resumed playback.")

    @command_tree.command(name="skip", description="Skip the current song")
    async def skip_command(interaction: Any) -> None:
        """Handle the /skip slash command."""
        state = await _ensure_music_voice(interaction, join=False)
        if state is None:
            return
        voice_client = state.voice_client
        if not (voice_client.is_playing() or voice_client.is_paused()):
            await interaction.response.send_message(
                "Nothing is playing right now.", ephemeral=True
            )
            return
        await interaction.response.defer()
        guild_id = int(interaction.guild.id)
        skipped = state.current
        state.generation += 1
        token = state.generation
        voice_client.stop()
        next_track = await _play_next(guild_id, manual=True)
        autoplay_used = False
        leave_reason: str | None = None
        if next_track is None:
            related: Track | None = None
            if (
                skipped is not None
                and getattr(voice_client, "is_connected", lambda: False)()
            ):
                state.queue.clear()
                related, reason = await _wait_autoplay_prefetch(
                    state, voice_client, skipped, token
                )
                if reason == "state_changed":
                    skipped_title = sanitize_discord_text(skipped.title)
                    await interaction.followup.send(f"Skipped **{skipped_title}**.")
                    return
                if reason is not None:
                    leave_reason = reason
                if related is None and state.generation == token:
                    related, reason = await _lookup_related_autoplay(state, skipped)
                    if reason is not None:
                        leave_reason = reason
                if state.generation != token or state.voice_client is not voice_client:
                    log_event(
                        "discord.music",
                        "Skipped autoplay because playback state changed",
                        reason="state_changed",
                    )
                    skipped_title = sanitize_discord_text(skipped.title)
                    await interaction.followup.send(f"Skipped **{skipped_title}**.")
                    return
                if related is not None:
                    connected = getattr(voice_client, "is_connected", lambda: False)
                    if connected():
                        state.enqueue([related])
                        next_track = await _play_next(guild_id, manual=True)
                        if next_track is not None:
                            autoplay_used = True
                        else:
                            leave_reason = "autoplay_start_failed"
                            log_event(
                                "discord.music",
                                "Could not start the related autoplay track",
                                reason=leave_reason,
                            )
                    else:
                        leave_reason = "voice_disconnected"
                        log_event(
                            "discord.music",
                            "Autoplay stopped because the voice connection closed",
                            reason=leave_reason,
                        )
            elif skipped is not None:
                leave_reason = "voice_disconnected"
            else:
                leave_reason = "no_current_track"
        if next_track is None:
            log_event(
                "discord.music",
                "Skipped the last track and left the voice channel",
                reason=leave_reason or "no_related_track",
                loop=state.loop,
            )
            _cancel_autoplay_prefetch(state)
            _cancel_queue_prefetch(state)
            state.queue.clear()
            state.current = None
            state.clear_recently_played()
            state.voice_client = None
            connected = getattr(voice_client, "is_connected", lambda: False)
            if connected():
                try:
                    await voice_client.disconnect()
                except Exception as exc:
                    log_event(
                        "discord.music",
                        "Could not leave the voice channel",
                        error=str(exc)[:200],
                    )
            skipped_title = sanitize_discord_text(skipped.title) if skipped else "track"
            reason = leave_reason or "no_related_track"
            if reason in {"autoplay_timeout", "prefetch_timeout"}:
                detail = "autoplay timed out"
            elif reason in {"no_related_track", "prefetch_empty"}:
                detail = "no related track was found"
            elif reason == "not_youtube":
                detail = "the track has no YouTube autoplay source"
            elif reason == "voice_disconnected":
                detail = "the voice connection closed"
            else:
                detail = "no autoplay track could be started"
            await interaction.followup.send(
                f"Skipped **{skipped_title}**. The queue is empty and {detail}, "
                "so I left the voice channel."
            )
            return
        skipped_title = sanitize_discord_text(skipped.title) if skipped else "track"
        if autoplay_used:
            await _send_music_notice(
                interaction,
                f"Skipped **{skipped_title}**.\n🎵 Autoplay next:\n"
                f"{render_nowplaying(state)}",
            )
            return
        await _send_music_notice(
            interaction,
            f"Skipped **{skipped_title}**.\n{render_nowplaying(state)}",
        )

    @command_tree.command(name="stop", description="Stop playback and clear the queue")
    async def stop_command(interaction: Any) -> None:
        """Handle the /stop slash command."""
        state = await _ensure_music_voice(interaction, join=False)
        if state is None:
            return
        voice_client = state.voice_client
        state.generation += 1
        if voice_client.is_playing() or voice_client.is_paused():
            voice_client.stop()
        _cancel_autoplay_prefetch(state)
        _cancel_queue_prefetch(state)
        state.queue.clear()
        state.current = None
        state.loop = "off"
        state.clear_recently_played()
        state.mark_started(0)
        await interaction.response.send_message(
            "Stopped playback and cleared the queue."
        )

    @command_tree.command(
        name="leave",
        description="Disconnect from the voice channel and clear the queue",
    )
    async def leave_command(interaction: Any) -> None:
        """Handle the /leave slash command."""
        state = await _guild_music_state(interaction)
        if state is None:
            return
        guild = interaction.guild
        voice_client = state.voice_client or getattr(guild, "voice_client", None)
        if voice_client is None:
            await interaction.response.send_message(
                "I am not in a voice channel.", ephemeral=True
            )
            return
        connected = getattr(voice_client, "is_connected", lambda: False)
        if not connected():
            state.voice_client = None
            await interaction.response.send_message(
                "I am not in a voice channel.", ephemeral=True
            )
            return
        state.generation += 1
        if voice_client.is_playing() or voice_client.is_paused():
            voice_client.stop()
        _cancel_autoplay_prefetch(state)
        _cancel_queue_prefetch(state)
        state.queue.clear()
        state.current = None
        state.loop = "off"
        state.clear_recently_played()
        try:
            await voice_client.disconnect()
        except Exception as exc:
            log_event(
                "discord.music",
                "Could not leave the voice channel",
                error=str(exc)[:200],
            )
        state.voice_client = None
        await interaction.response.send_message(
            "Left the voice channel and cleared the queue."
        )

    @command_tree.command(
        name="nowplaying", description="Show the current song and player settings"
    )
    async def nowplaying_command(interaction: Any) -> None:
        """Handle the /nowplaying slash command."""
        state = await _guild_music_state(interaction)
        if state is None:
            return
        if state.current is None:
            await interaction.response.send_message("Nothing is playing right now.")
            return
        await interaction.response.defer()
        await _send_music_notice(
            interaction, render_nowplaying(state, elapsed=state.elapsed())
        )

    @command_tree.command(name="queue", description="Show the music queue")
    async def queue_command(interaction: Any) -> None:
        """Handle the /queue slash command."""
        state = await _guild_music_state(interaction)
        if state is None:
            return
        await interaction.response.defer()
        await _send_music_notice(interaction, render_queue(state))

    @command_tree.command(
        name="volume", description="Show or set the volume (0-200 percent)"
    )
    async def volume_command(interaction: Any, percent: int | None = None) -> None:
        """Handle the /volume slash command."""
        state = await _guild_music_state(interaction)
        if state is None:
            return
        if percent is None:
            await interaction.response.send_message(
                f"Volume is `{state.volume_percent()}%`."
            )
            return
        try:
            value = state.set_volume(percent)
        except MusicError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        voice_client = state.voice_client
        if voice_client is not None:
            source = getattr(voice_client, "source", None)
            if source is not None and hasattr(source, "volume"):
                try:
                    source.volume = value / 100
                except Exception:
                    pass
        await interaction.response.send_message(f"Volume set to `{value}%`.")

    @command_tree.command(
        name="loop", description="Set repeat mode: off, track or queue"
    )
    async def loop_command(interaction: Any, mode: str | None = None) -> None:
        """Handle the /loop slash command."""
        state = await _guild_music_state(interaction)
        if state is None:
            return
        if mode is None or not str(mode).strip():
            await interaction.response.send_message(f"Loop mode is `{state.loop}`.")
            return
        try:
            selected = state.set_loop(mode)
        except MusicError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        _maybe_start_autoplay_prefetch(state)
        await interaction.response.send_message(f"Loop mode set to `{selected}`.")

    @command_tree.command(name="shuffle", description="Shuffle the queued songs")
    async def shuffle_command(interaction: Any) -> None:
        """Handle the /shuffle slash command."""
        state = await _guild_music_state(interaction)
        if state is None:
            return
        if not state.queue:
            await interaction.response.send_message(
                "The queue is empty.", ephemeral=True
            )
            return
        count = state.shuffle()
        await interaction.response.send_message(f"Shuffled `{count}` queued tracks.")

    @command_tree.command(
        name="remove", description="Remove a song from the queue by its position"
    )
    async def remove_command(interaction: Any, position: int) -> None:
        """Handle the /remove slash command."""
        state = await _guild_music_state(interaction)
        if state is None:
            return
        try:
            removed = state.remove(position)
        except MusicError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        _maybe_start_autoplay_prefetch(state)
        title = sanitize_discord_text(removed.title)
        await interaction.response.send_message(f"Removed **{title}** from the queue.")

    @command_tree.command(
        name="seek",
        description="Jump to a time in the current song (seconds or mm:ss)",
    )
    async def seek_command(interaction: Any, time: str) -> None:
        """Handle the /seek slash command."""
        state = await _ensure_music_voice(interaction, join=False)
        if state is None:
            return
        voice_client = state.voice_client
        track = state.current
        if track is None:
            await interaction.response.send_message(
                "Nothing is playing right now.", ephemeral=True
            )
            return
        try:
            seconds = parse_timestamp(time)
        except MusicError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        if track.duration is not None and seconds > track.duration:
            await interaction.response.send_message(
                f"That song is only {format_timestamp(track.duration)} long.",
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        try:
            seek_track = await asyncio.to_thread(refresh_stream_url, track, seconds)
        except MusicError as exc:
            await interaction.followup.send(
                f"Could not seek in that track: {exc}", ephemeral=True
            )
            return
        except Exception as exc:
            log_event(
                "discord.music",
                "Could not refresh a stream URL for seeking",
                error=str(exc)[:200],
            )
            await interaction.followup.send(
                "Could not seek in that track.", ephemeral=True
            )
            return
        was_paused = voice_client.is_paused()
        state.generation += 1
        if voice_client.is_playing() or was_paused:
            voice_client.stop()
        guild_id = int(interaction.guild.id)
        try:
            _play_track_on_client(
                guild_id, state, voice_client, seek_track, start_seconds=seconds
            )
        except Exception as exc:
            log_event(
                "discord.music",
                "Could not seek in the current track",
                error=str(exc)[:200],
            )
            state.current = None
            await interaction.followup.send(
                "Could not seek in that track.", ephemeral=True
            )
            return
        if was_paused:
            voice_client.pause()
            state.mark_paused()
        await interaction.followup.send(f"Seeked to `{format_timestamp(seconds)}`.")

    @command_tree.command(name="help", description="Show the AI agent commands")
    async def help_command(interaction: Any) -> None:
        """Handle the /help slash command."""
        await interaction.response.send_message(
            "AI agent commands:\n"
            "`/help` shows this list\n"
            "`/new` starts a new chat and creates a history entry on the web\n"
            "`/clear` clears the channel context\n"
            "`/model` shows the current model, or with a model changes only the model (admins only)\n"
            "`/models` changes the provider/model\n"
            "`/status` checks the bot status\n"
            "`/ping` checks the bot latency\n"
            "`/fallback model` sets a per-channel fallback\n"
            "`/skill name [prompt]` applies a skill to the next message or the given prompt\n"
            "`/skills` lists available skills\n\n"
            "Music commands:\n"
            "`/play name or link` joins your voice channel and plays a song, playlist or stream; related songs autoplay when the queue ends\n"
            "`/pause` pauses the current song\n"
            "`/resume` resumes a paused song\n"
            "`/skip` skips the current song\n"
            "`/stop` stops playback and clears the queue\n"
            "`/leave` disconnects from the voice channel\n"
            "`/nowplaying` shows the current song and progress\n"
            "`/queue` shows the queue\n"
            "`/volume [0-200]` shows or sets the volume\n"
            "`/loop [off|track|queue]` shows or sets the repeat mode\n"
            "`/shuffle` shuffles the queue\n"
            "`/remove position` removes a queued song\n"
            "`/seek time` jumps to a time in the current song (`seconds` or `mm:ss`)\n\n"
            f"You can also mention the bot or type `{prefix} message`."
        )

    DISCORD_BOT = client
    DISCORD_ACTIVE_TOKEN = token

    def run_client() -> None:
        """Run the Discord client in its own event loop for the bot thread."""
        global DISCORD_LOOP
        import asyncio

        DISCORD_LOOP = asyncio.new_event_loop()
        asyncio.set_event_loop(DISCORD_LOOP)
        try:
            DISCORD_LOOP.run_until_complete(client.start(token))
        except Exception as exc:
            log_event("discord.error", "Discord bot stopped", error=str(exc))
        finally:
            DISCORD_LOOP.close()

    DISCORD_THREAD = threading.Thread(
        target=run_client, name="discord-bot", daemon=True
    )
    DISCORD_THREAD.start()
