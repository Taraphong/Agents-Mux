"""Queue, search and formatting helpers for the Discord music commands.

The module is independent of ``discord.py`` at import time so the queue rules
and formatting can be tested without a voice connection.  Track resolution uses
``yt-dlp`` lazily; the bot reports a clear message when the optional media
dependencies are missing on the host.
"""

from __future__ import annotations

import ipaddress
import random
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any
from urllib.parse import parse_qs, urlsplit

from core.log import log_event

LOOP_MODES = ("off", "track", "queue")
DEFAULT_VOLUME = 100
MAX_SEARCH_RESULTS = 50
MAX_PLAYLIST_TRACKS = 50
MAX_CONCURRENT_EXTRACTIONS = 4
MAX_CONCURRENT_PROBES = 2
STREAM_CACHE_TTL = 600.0
STREAM_FAILURE_CACHE_TTL = 30.0
STREAM_PROBE_TIMEOUT = 6.0
STREAM_RESOLUTION_BUDGET = 10.0
MAX_QUEUE_DISPLAY = 10
MAX_RECENT_TRACKS = 25
_RELATED_MIX_LIMIT = 12
_MAX_RELATED_CANDIDATES = 5

_URL_SCHEME_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_STREAM_CACHE: dict[str, tuple[float, Track]] = {}
_STREAM_FAILURE_CACHE: dict[str, tuple[float, str]] = {}
_STREAM_CACHE_LOCK = threading.Lock()
_STREAM_INFLIGHT: dict[str, threading.Event] = {}
_EXTRACTION_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_EXTRACTIONS)
_PROBE_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_PROBES)


class ProbeResult(str, Enum):
    """Outcome of checking whether FFmpeg can open a stream URL."""

    PLAYABLE = "playable"
    REJECTED = "rejected"
    INCONCLUSIVE = "inconclusive"


class MusicError(Exception):
    """Raised when a music request cannot be resolved or applied."""


@dataclass(frozen=True)
class Track:
    """One playable audio item taken from a yt-dlp result."""

    title: str
    stream_url: str
    webpage_url: str = ""
    duration: int | None = None
    requester: str = ""
    thumbnail: str = ""
    user_agent: str = ""


@dataclass
class GuildMusicState:
    """Runtime queue and playback settings for one Discord server."""

    queue: list[Track] = field(default_factory=list)
    current: Track | None = None
    loop: str = "off"
    volume: float = DEFAULT_VOLUME / 100
    started_at: float = 0.0
    paused_at: float | None = None
    generation: int = 0
    queue_generation: int = 0
    voice_client: Any = None
    event_loop: Any = None
    notify_channel_id: int | None = None
    autoplay_prefetch: Any = None
    autoplay_prefetch_source: Any = None
    queue_prefetch: Any = None
    recently_played: list[Track] = field(default_factory=list)

    def enqueue(self, tracks: list[Track]) -> None:
        """Add tracks to the end of the queue."""
        self.queue_generation += 1
        self.queue.extend(tracks)

    def next_track(self, *, manual: bool = False) -> Track | None:
        """Advance to the next track and return it, or None when the queue ends.

        A manual skip always moves forward, even when a track or queue repeat
        mode is on.  A natural track end repeats or requeues according to the
        loop mode.
        """
        if self.current is not None and not manual:
            if self.loop == "track":
                return self.current
            if self.loop == "queue":
                self.queue.append(self.current)
                self.queue_generation += 1
        if self.queue:
            self.queue_generation += 1
            self.current = self.queue.pop(0)
        else:
            self.current = None
        return self.current

    def set_volume(self, percent: int) -> int:
        """Set the playback volume (0-200 percent) and return the stored value."""
        if isinstance(percent, bool) or not isinstance(percent, int):
            raise MusicError("Volume must be a whole number from 0 to 200.")
        if percent < 0 or percent > 200:
            raise MusicError("Volume must be from 0 to 200.")
        self.volume = percent / 100
        return percent

    def volume_percent(self) -> int:
        """Return the current volume as an integer percentage."""
        return int(round(self.volume * 100))

    def set_loop(self, mode: str) -> str:
        """Set the loop mode to off, track or queue."""
        wanted = str(mode or "").strip().lower()
        if wanted not in LOOP_MODES:
            raise MusicError("Loop mode must be one of: off, track, queue.")
        self.loop = wanted
        return wanted

    def shuffle(self) -> int:
        """Shuffle the queued tracks and return how many were shuffled."""
        random.shuffle(self.queue)
        self.queue_generation += 1
        return len(self.queue)

    def remove(self, position: int) -> Track:
        """Remove and return the 1-based queue entry at *position*."""
        if not self.queue:
            raise MusicError("The queue is empty.")
        if isinstance(position, bool) or not isinstance(position, int):
            raise MusicError("Queue position must be a whole number.")
        if position < 1 or position > len(self.queue):
            raise MusicError(f"Queue position must be between 1 and {len(self.queue)}.")
        self.queue_generation += 1
        return self.queue.pop(position - 1)

    def remember_played(self, track: Track) -> None:
        """Record a played track so autoplay avoids repeating it."""
        identity = track_identity(track)
        self.recently_played = [
            item for item in self.recently_played if track_identity(item) != identity
        ]
        self.recently_played.append(track)
        if len(self.recently_played) > MAX_RECENT_TRACKS:
            del self.recently_played[: len(self.recently_played) - MAX_RECENT_TRACKS]

    def clear_recently_played(self) -> None:
        """Start a new listening session with no autoplay history."""
        self.recently_played.clear()

    def mark_started(self, start_seconds: int = 0, now: float | None = None) -> None:
        """Record the playback start time, optionally after a seek."""
        moment = time.monotonic() if now is None else now
        self.started_at = moment - max(0, start_seconds)
        self.paused_at = None

    def mark_paused(self, now: float | None = None) -> None:
        """Freeze the elapsed-time clock while playback is paused."""
        if self.paused_at is None:
            self.paused_at = time.monotonic() if now is None else now

    def mark_resumed(self, now: float | None = None) -> None:
        """Continue the elapsed-time clock after a pause."""
        if self.paused_at is not None:
            moment = time.monotonic() if now is None else now
            self.started_at += moment - self.paused_at
            self.paused_at = None

    def elapsed(self, now: float | None = None) -> int:
        """Return the number of seconds the current track has been playing."""
        if self.started_at <= 0:
            return 0
        moment = time.monotonic() if now is None else now
        end = self.paused_at if self.paused_at is not None else moment
        return max(0, int(end - self.started_at))


def sanitize_discord_text(text: str) -> str:
    """Neutralise mention and everyone pings in user-provided track text."""
    value = str(text or "")
    value = value.replace("@everyone", "@\u200beveryone")
    value = value.replace("@here", "@\u200bhere")
    value = re.sub(r"<(@[!&]?|#)", lambda match: "<\u200b" + match.group(1), value)
    return value


def format_timestamp(seconds: int | None) -> str:
    """Format a duration in seconds as m:ss or h:mm:ss."""
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def parse_timestamp(value: str) -> int:
    """Parse seconds, mm:ss or hh:mm:ss into a non-negative number of seconds."""
    text = str(value or "").strip()
    error = MusicError("Use seconds or mm:ss, for example 90 or 1:30.")
    if not text:
        raise error
    if re.fullmatch(r"\d+", text):
        return int(text)
    parts = text.split(":")
    if len(parts) not in (2, 3) or any(
        not re.fullmatch(r"\d+", part) for part in parts
    ):
        raise error
    numbers = [int(part) for part in parts]
    if len(numbers) == 2:
        minutes, seconds = numbers
        if seconds >= 60:
            raise error
        return minutes * 60 + seconds
    hours, minutes, seconds = numbers
    if minutes >= 60 or seconds >= 60:
        raise error
    return hours * 3600 + minutes * 60 + seconds


def format_track_line(track: Track, *, prefix: str = "") -> str:
    """Format one track as a short Discord line."""
    title = sanitize_discord_text(track.title)
    duration = format_timestamp(track.duration)
    requester = sanitize_discord_text(track.requester).strip()
    suffix = f" · {requester}" if requester else ""
    return f"{prefix}**{title}** `[{duration}]`{suffix}"


def render_nowplaying(state: GuildMusicState, elapsed: int | None = None) -> str:
    """Render the current track and player settings for a Discord reply."""
    if state.current is None:
        return "Nothing is playing right now."
    track = state.current
    lines = [f"🎵 Now playing: {format_track_line(track)}"]
    if elapsed is not None and track.duration:
        lines.append(
            f"Progress: `{format_timestamp(elapsed)} / {format_timestamp(track.duration)}`"
        )
    elif elapsed is not None:
        lines.append(f"Elapsed: `{format_timestamp(elapsed)}`")
    lines.append(
        f"Loop: `{state.loop}` · Volume: `{state.volume_percent()}%` · "
        f"Queue: `{len(state.queue)}`"
    )
    if track.webpage_url:
        lines.append(track.webpage_url)
    return "\n".join(lines)


def render_queue(state: GuildMusicState) -> str:
    """Render the current track and the first queued tracks for Discord."""
    lines: list[str] = []
    if state.current is not None:
        lines.append(f"**Now playing:** {format_track_line(state.current)}")
    if state.queue:
        lines.append("**Up next:**")
        shown = state.queue[:MAX_QUEUE_DISPLAY]
        for index, track in enumerate(shown, start=1):
            lines.append(format_track_line(track, prefix=f"{index}. "))
        remaining = len(state.queue) - len(shown)
        if remaining > 0:
            lines.append(f"… and {remaining} more")
        total = sum(track.duration or 0 for track in state.queue)
        if total:
            lines.append(
                f"Queue length: `{len(state.queue)}` · `{format_timestamp(total)}`"
            )
    if not lines:
        return "The queue is empty."
    lines.append(f"Loop: `{state.loop}` · Volume: `{state.volume_percent()}%`")
    return "\n".join(lines)


def is_safe_media_url(value: str) -> bool:
    """Allow public HTTP(S) URLs and reject local or non-HTTP targets."""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


def track_from_info(info: Any, requester: str = "") -> Track | None:
    """Build a Track from one yt-dlp info dictionary, or None when unplayable."""
    if not isinstance(info, dict):
        return None
    stream_url = info.get("url")
    if not isinstance(stream_url, str) or not stream_url.strip():
        return None
    webpage_url = info.get("webpage_url") or info.get("original_url") or ""
    if not isinstance(webpage_url, str):
        webpage_url = ""
    raw_duration = info.get("duration")
    duration: int | None
    try:
        duration = int(float(raw_duration)) if raw_duration is not None else None
    except (TypeError, ValueError):
        duration = None
    if duration is not None and duration < 0:
        duration = None
    thumbnail = info.get("thumbnail") or ""
    if not isinstance(thumbnail, str):
        thumbnail = ""
    title = str(info.get("title") or "Unknown title").strip() or "Unknown title"
    headers = info.get("http_headers")
    user_agent = ""
    if isinstance(headers, dict):
        raw_agent = headers.get("User-Agent") or headers.get("user-agent") or ""
        if isinstance(raw_agent, str):
            user_agent = raw_agent.strip()
    return Track(
        title=title[:300],
        stream_url=stream_url.strip(),
        webpage_url=webpage_url.strip(),
        duration=duration,
        requester=str(requester or "").strip()[:100],
        thumbnail=thumbnail.strip(),
        user_agent=user_agent,
    )


def resolve_tracks(
    query: str, requester: str = "", limit: int = MAX_SEARCH_RESULTS
) -> list[Track]:
    """Resolve a search term or media URL into playable tracks with yt-dlp."""
    text = str(query or "").strip()
    if not text:
        raise MusicError("Give a song name or a link.")
    if len(text) > 500:
        raise MusicError("That search is too long.")
    if _URL_SCHEME_PATTERN.match(text) and not text.lower().startswith(
        ("http://", "https://")
    ):
        raise MusicError("Only http or https links are supported.")
    if text.lower().startswith(("http://", "https://")) and not is_safe_media_url(text):
        raise MusicError("That link points to a local or unsupported address.")
    try:
        import yt_dlp  # type: ignore[import-not-found]
    except ImportError as exc:
        raise MusicError(
            "YouTube support is not installed on the host (pip install yt-dlp)."
        ) from exc

    target = (
        text
        if text.lower().startswith(("http://", "https://"))
        else f"ytsearch1:{text}"
    )
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": False,
        "default_search": "ytsearch1",
        "format": "bestaudio/best",
        "skip_download": True,
        "extract_flat": False,
        "playlistend": max(1, int(limit)),
        "socket_timeout": 20,
        "retries": 2,
        "fragment_retries": 2,
    }
    try:
        with _EXTRACTION_SEMAPHORE, yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(target, download=False)
    except Exception as exc:
        message = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
        if message.lower().startswith("error:"):
            message = message[6:].strip()
        detail = f": {message[:180]}" if message else ""
        raise MusicError(f"Could not find or load that track{detail}") from exc

    if not isinstance(info, dict):
        raise MusicError("No playable track was found.")
    entries = info.get("entries")
    if entries is not None:
        tracks: list[Track] = []
        for entry in entries:
            if len(tracks) >= max(1, int(limit)):
                break
            track = track_from_info(entry, requester)
            if track is not None:
                tracks.append(track)
    else:
        single = track_from_info(info, requester)
        tracks = [single] if single is not None else []
    if not tracks:
        raise MusicError("No playable track was found.")
    return tracks


def is_playlist_url(url: str) -> bool:
    """Return True when *url* points to a playlist or multi-item collection."""
    try:
        parsed = urlsplit(str(url or "").strip())
    except ValueError:
        return False
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    query = parse_qs(parsed.query)
    if host == "youtube.com" or host.endswith(".youtube.com"):
        if query.get("list"):
            return True
        path = parsed.path.rstrip("/")
        if path == "/playlist":
            return True
        if path.startswith(("/channel/", "/c/", "/user/", "/@")):
            return False
    if "/sets/" in parsed.path:
        return True
    return False


def _flat_entry_webpage_url(entry: dict[str, Any]) -> str:
    """Return the webpage URL of one flat playlist entry."""
    raw_url = entry.get("webpage_url") or entry.get("url") or ""
    if isinstance(raw_url, str):
        raw_url = raw_url.strip()
        if raw_url.startswith(("http://", "https://")):
            return raw_url
    video_id = entry.get("id")
    if isinstance(video_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
        return f"https://www.youtube.com/watch?v={video_id}"
    return ""


def resolve_playlist(
    query: str, requester: str = "", limit: int = MAX_PLAYLIST_TRACKS
) -> list[Track]:
    """Return playlist entries quickly without resolving each stream URL.

    The tracks carry a webpage URL but an empty stream URL.  The stream URL is
    resolved lazily only when the track is about to play.
    """
    text = str(query or "").strip()
    if not text:
        raise MusicError("Give a song name or a link.")
    if len(text) > 500:
        raise MusicError("That search is too long.")
    if not text.lower().startswith(("http://", "https://")):
        raise MusicError("Only http or https links are supported.")
    if not is_safe_media_url(text):
        raise MusicError("That link points to a local or unsupported address.")
    try:
        import yt_dlp  # type: ignore[import-not-found]
    except ImportError as exc:
        raise MusicError(
            "YouTube support is not installed on the host (pip install yt-dlp)."
        ) from exc

    wanted = max(1, int(limit))
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": False,
        "skip_download": True,
        "extract_flat": True,
        "playlistend": wanted,
        "socket_timeout": 20,
        "retries": 2,
    }
    try:
        with _EXTRACTION_SEMAPHORE, yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(text, download=False)
    except Exception as exc:
        message = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
        if message.lower().startswith("error:"):
            message = message[6:].strip()
        detail = f": {message[:180]}" if message else ""
        raise MusicError(f"Could not find or load that playlist{detail}") from exc

    if not isinstance(info, dict):
        raise MusicError("No playable track was found.")
    entries = info.get("entries")
    if entries is None:
        # A single item slipped through the playlist path; resolve it fully.
        return resolve_tracks(text, requester, wanted)
    tracks: list[Track] = []
    for entry in entries:
        if len(tracks) >= wanted:
            break
        if not isinstance(entry, dict):
            continue
        webpage_url = _flat_entry_webpage_url(entry)
        if not webpage_url:
            continue
        title = str(entry.get("title") or "Unknown title").strip()[:300]
        raw_duration = entry.get("duration")
        try:
            duration = int(float(raw_duration)) if raw_duration is not None else None
        except (TypeError, ValueError):
            duration = None
        if duration is not None and duration < 0:
            duration = None
        thumbnail = entry.get("thumbnail") or ""
        if not isinstance(thumbnail, str):
            thumbnail = ""
        tracks.append(
            Track(
                title=title or "Unknown title",
                stream_url="",
                webpage_url=webpage_url,
                duration=duration,
                requester=str(requester or "").strip()[:100],
                thumbnail=thumbnail.strip(),
            )
        )
    if not tracks:
        raise MusicError("No playable track was found.")
    return tracks


def track_stream_key(track: Track) -> str:
    """Return the cache key used for a track's resolved stream URL."""
    video_id = youtube_video_id(track.webpage_url)
    if video_id:
        return f"yt:{video_id}"
    if track.webpage_url:
        return f"url:{track.webpage_url}"
    return f"title:{normalize_track_title(track.title)}"


def clear_stream_cache() -> None:
    """Drop all cached stream URLs and failures (used by tests)."""
    with _STREAM_CACHE_LOCK:
        _STREAM_CACHE.clear()
        _STREAM_FAILURE_CACHE.clear()


def _prune_stream_caches_locked(now: float) -> None:
    expired = [
        stored_key
        for stored_key, (stored_at, _) in _STREAM_CACHE.items()
        if now - stored_at >= STREAM_CACHE_TTL
    ]
    for stored_key in expired:
        _STREAM_CACHE.pop(stored_key, None)
    expired_failures = [
        stored_key
        for stored_key, (stored_at, _) in _STREAM_FAILURE_CACHE.items()
        if now - stored_at >= STREAM_FAILURE_CACHE_TTL
    ]
    for stored_key in expired_failures:
        _STREAM_FAILURE_CACHE.pop(stored_key, None)


def _cached_stream(key: str, requester: str) -> Track | None:
    now = time.monotonic()
    with _STREAM_CACHE_LOCK:
        _prune_stream_caches_locked(now)
        cached = _STREAM_CACHE.get(key)
        if cached is None:
            return None
        _, track = cached
        if requester:
            return replace(track, requester=requester)
        return track


def _cached_stream_failure(key: str) -> str | None:
    now = time.monotonic()
    with _STREAM_CACHE_LOCK:
        _prune_stream_caches_locked(now)
        cached = _STREAM_FAILURE_CACHE.get(key)
        return cached[1] if cached is not None else None


def _resolution_deadline(deadline: float | None) -> float:
    if deadline is None:
        return time.monotonic() + STREAM_RESOLUTION_BUDGET
    return float(deadline)


def _probe_candidate(
    url: str,
    deadline: float,
    *,
    start_seconds: int = 0,
    user_agent: str = "",
) -> ProbeResult:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return ProbeResult.INCONCLUSIVE
    return probe_stream_url(
        url,
        start_seconds=start_seconds,
        user_agent=user_agent,
        timeout=min(STREAM_PROBE_TIMEOUT, remaining),
    )


def _lookup_track_stream(track: Track, *, deadline: float | None = None) -> Track:
    """Resolve the stream URL for a lazily queued track."""
    deadline = _resolution_deadline(deadline)
    video_id = youtube_video_id(track.webpage_url)
    attempts: list[str] = []
    if track.webpage_url.startswith(("http://", "https://")):
        attempts.append(track.webpage_url)
    if video_id and track.title:
        attempts.append(track.title)
    fallback: Track | None = None
    expired = False
    for target in attempts:
        if time.monotonic() >= deadline:
            expired = True
            break
        for _ in range(3):
            if time.monotonic() >= deadline:
                expired = True
                break
            try:
                tracks = resolve_tracks(target, track.requester, 1)
            except MusicError:
                break
            candidates = [
                candidate
                for candidate in tracks
                if candidate.stream_url.strip()
                and (
                    not video_id or youtube_video_id(candidate.webpage_url) == video_id
                )
            ]
            if not candidates:
                break
            for candidate in candidates:
                if time.monotonic() >= deadline:
                    expired = True
                    break
                result = _probe_candidate(
                    candidate.stream_url,
                    deadline,
                    user_agent=candidate.user_agent,
                )
                if result is ProbeResult.PLAYABLE:
                    if track.requester:
                        candidate = replace(candidate, requester=track.requester)
                    return candidate
                if result is ProbeResult.INCONCLUSIVE:
                    if fallback is None:
                        fallback = candidate
                    log_event(
                        "discord.music",
                        "Stream probe was inconclusive while resolving a track",
                        stage="lookup",
                    )
            if expired:
                break
        if expired:
            break
    if not expired and time.monotonic() >= deadline:
        expired = True
    if expired:
        log_event(
            "discord.music",
            "Stream resolution exceeded its time budget",
            stage="lookup",
        )
        raise MusicError("Timed out resolving a playable stream for that track.")
    if fallback is not None:
        log_event(
            "discord.music",
            "Using an unverified stream after inconclusive probes",
            stage="lookup",
        )
        if track.requester:
            return replace(fallback, requester=track.requester)
        return fallback
    raise MusicError("Could not resolve a playable stream for that track.")


def resolve_track_stream(track: Track, *, deadline: float | None = None) -> Track:
    """Return *track* with a stream URL, resolving it once and caching briefly.

    A short in-memory cache with a per-track lock prevents duplicate yt-dlp
    calls when prefetch and playback ask for the same track at the same time.
    Failures are cached briefly too so a retry does not repeat slow probes.
    """
    deadline = _resolution_deadline(deadline)
    if track.stream_url.strip():
        return track
    key = track_stream_key(track)
    cached = _cached_stream(key, track.requester)
    if cached is not None:
        return cached
    failure = _cached_stream_failure(key)
    if failure is not None:
        raise MusicError(failure)
    owner = False
    with _STREAM_CACHE_LOCK:
        now = time.monotonic()
        _prune_stream_caches_locked(now)
        cached = _STREAM_CACHE.get(key)
        if cached is not None:
            stored = cached[1]
            return (
                replace(stored, requester=track.requester)
                if track.requester
                else stored
            )
        failure_entry = _STREAM_FAILURE_CACHE.get(key)
        if failure_entry is not None:
            raise MusicError(failure_entry[1])
        event = _STREAM_INFLIGHT.get(key)
        if event is None:
            event = threading.Event()
            _STREAM_INFLIGHT[key] = event
            owner = True
    if not owner:
        remaining = max(0.0, deadline - time.monotonic())
        if remaining > 0:
            event.wait(timeout=min(60.0, remaining))
        cached = _cached_stream(key, track.requester)
        if cached is not None:
            return cached
        failure = _cached_stream_failure(key)
        if failure is not None:
            raise MusicError(failure)
        if time.monotonic() >= deadline:
            raise MusicError("Timed out resolving a playable stream for that track.")
        return _lookup_track_stream(track, deadline=deadline)
    try:
        resolved = _lookup_track_stream(track, deadline=deadline)
        with _STREAM_CACHE_LOCK:
            now = time.monotonic()
            _prune_stream_caches_locked(now)
            _STREAM_CACHE[key] = (now, resolved)
            _STREAM_FAILURE_CACHE.pop(key, None)
        return resolved
    except Exception as exc:
        if isinstance(exc, MusicError):
            with _STREAM_CACHE_LOCK:
                _STREAM_FAILURE_CACHE[key] = (time.monotonic(), str(exc))
        raise
    finally:
        with _STREAM_CACHE_LOCK:
            _STREAM_INFLIGHT.pop(key, None)
        event.set()


def youtube_video_id(url: str) -> str | None:
    """Return the YouTube video id in a watch or short URL, or None."""
    try:
        parsed = urlsplit(str(url or "").strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if host == "youtu.be":
        video_id = parsed.path.strip("/").split("/")[0]
    elif host == "youtube.com" or host.endswith(".youtube.com"):
        video_id = parse_qs(parsed.query).get("v", [""])[0]
    else:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
        return None
    return video_id


def normalize_track_title(title: str) -> str:
    """Normalise a title so duplicate uploads and remix tags compare equal."""
    value = str(title or "").casefold()
    value = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", value)
    value = re.sub(r"[^\w\s]+", " ", value)
    return " ".join(value.split())


def track_identity(track: Track) -> str:
    """Return a stable key for a track: its YouTube id, URL or title."""
    video_id = youtube_video_id(track.webpage_url)
    if video_id:
        return f"yt:{video_id}"
    if track.webpage_url:
        return f"url:{track.webpage_url}"
    return f"title:{normalize_track_title(track.title)}"


def probe_stream_url(
    url: str,
    start_seconds: int = 0,
    user_agent: str = "",
    timeout: float = STREAM_PROBE_TIMEOUT,
) -> ProbeResult:
    """Check whether FFmpeg can open the stream the same way playback does.

    A non-zero FFmpeg exit is a clear rejection, while a missing executable,
    timeout or OS error is inconclusive and must not discard the stream.
    """
    executable = shutil.which("ffmpeg")
    if executable is None:
        return ProbeResult.INCONCLUSIVE
    budget = min(float(timeout), STREAM_PROBE_TIMEOUT)
    if budget <= 0:
        return ProbeResult.INCONCLUSIVE
    command = [executable, "-v", "error"]
    if start_seconds > 0:
        command.extend(["-ss", str(int(start_seconds))])
    if user_agent.strip():
        command.extend(["-user_agent", user_agent.strip()])
    command.extend(["-i", url, "-t", "2", "-f", "null", "-"])
    started = time.monotonic()
    if not _PROBE_SEMAPHORE.acquire(timeout=budget):
        return ProbeResult.INCONCLUSIVE
    try:
        remaining = budget - (time.monotonic() - started)
        if remaining <= 0:
            return ProbeResult.INCONCLUSIVE
        result = subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=remaining,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ProbeResult.INCONCLUSIVE
    except (OSError, subprocess.SubprocessError):
        return ProbeResult.INCONCLUSIVE
    finally:
        _PROBE_SEMAPHORE.release()
    return ProbeResult.PLAYABLE if result.returncode == 0 else ProbeResult.REJECTED


def stream_url_playable(
    url: str,
    start_seconds: int = 0,
    user_agent: str = "",
    timeout: float = STREAM_PROBE_TIMEOUT,
) -> bool:
    """Return True only when FFmpeg confirms that the stream is playable."""
    return (
        probe_stream_url(
            url,
            start_seconds=start_seconds,
            user_agent=user_agent,
            timeout=timeout,
        )
        is ProbeResult.PLAYABLE
    )


def refresh_stream_url(
    track: Track, start_seconds: int = 0, *, deadline: float | None = None
) -> Track:
    """Return *track* with a fresh stream URL that FFmpeg can open at a seek point.

    Cached stream URLs can expire or reject a later connection, so seeking
    resolves the video again and checks the new URL at the requested position.
    The old URL is kept only when it still opens and no fresh URL is available.
    """
    deadline = _resolution_deadline(deadline)
    video_id = youtube_video_id(track.webpage_url)
    attempts: list[str] = []
    if video_id:
        attempts.append(track.webpage_url)
        if track.title:
            attempts.append(track.title)
    fallback: Track | None = None
    expired = False
    for target in attempts:
        if time.monotonic() >= deadline:
            expired = True
            break
        try:
            tracks = resolve_tracks(target, track.requester, 1)
        except MusicError:
            continue
        for candidate in tracks:
            if video_id and youtube_video_id(candidate.webpage_url) != video_id:
                continue
            if not candidate.stream_url.strip():
                continue
            if time.monotonic() >= deadline:
                expired = True
                break
            result = _probe_candidate(
                candidate.stream_url,
                deadline,
                start_seconds=start_seconds,
                user_agent=candidate.user_agent,
            )
            if result is ProbeResult.PLAYABLE:
                return candidate
            if result is ProbeResult.INCONCLUSIVE and fallback is None:
                fallback = candidate
                log_event(
                    "discord.music",
                    "Stream probe was inconclusive while refreshing a stream",
                    stage="refresh",
                )
        if expired:
            break
    if expired:
        log_event(
            "discord.music",
            "Stream refresh exceeded its time budget",
            stage="refresh",
        )
        raise MusicError("Timed out reopening that stream at that position.")
    old_result = ProbeResult.INCONCLUSIVE
    if time.monotonic() >= deadline:
        expired = True
    elif track.stream_url.strip():
        old_result = _probe_candidate(
            track.stream_url,
            deadline,
            start_seconds=start_seconds,
            user_agent=track.user_agent,
        )
    if old_result is ProbeResult.PLAYABLE:
        return track
    if old_result is ProbeResult.INCONCLUSIVE and fallback is None:
        fallback = track
    if not expired and time.monotonic() >= deadline:
        expired = True
    if expired:
        log_event(
            "discord.music",
            "Stream refresh exceeded its time budget",
            stage="refresh",
        )
        raise MusicError("Timed out reopening that stream at that position.")
    if fallback is not None:
        log_event(
            "discord.music",
            "Using an unverified stream after inconclusive probes",
            stage="refresh",
        )
        return fallback
    raise MusicError("Could not reopen that stream at that position.")


def resolve_related_track(
    track: Track,
    requester: str = "",
    exclude: list[Track] | tuple[Track, ...] = (),
    *,
    deadline: float | None = None,
) -> Track | None:
    """Resolve one related YouTube track for autoplay, or None when unavailable.

    Videos and titles in *exclude* (recently played tracks) are skipped so
    autoplay does not loop the same song when a Mix or search returns another
    upload of it.  An already resolved stream whose FFmpeg probe was merely
    inconclusive is returned when the deadline expires; a rejected stream is
    never returned.
    """
    deadline = _resolution_deadline(deadline)
    video_id = youtube_video_id(track.webpage_url)
    if not video_id:
        log_event(
            "discord.music",
            "Autoplay skipped for a non-YouTube track",
            stage="related",
            reason="not_youtube",
        )
        return None
    excluded_ids = {video_id}
    excluded_titles = {normalize_track_title(track.title)}
    for item in exclude:
        excluded_ids.add(youtube_video_id(item.webpage_url) or "")
        excluded_titles.add(normalize_track_title(item.title))
    excluded_ids.discard("")
    try:
        import yt_dlp  # type: ignore[import-not-found]
    except ImportError as exc:
        raise MusicError(
            "YouTube support is not installed on the host (pip install yt-dlp)."
        ) from exc

    mix_url = f"https://www.youtube.com/watch?v={video_id}&list=RD{video_id}"
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": False,
        "skip_download": True,
        "extract_flat": True,
        "playlistend": _RELATED_MIX_LIMIT,
        "socket_timeout": 20,
        "retries": 2,
    }
    try:
        with _EXTRACTION_SEMAPHORE, yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(mix_url, download=False)
    except Exception as exc:
        message = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
        if message.lower().startswith("error:"):
            message = message[6:].strip()
        detail = f": {message[:180]}" if message else ""
        raise MusicError(f"Could not load related tracks{detail}") from exc

    if not isinstance(info, dict):
        log_event(
            "discord.music",
            "Related autoplay lookup returned no playlist data",
            stage="related",
            reason="invalid_mix_response",
        )
        return None
    entries = info.get("entries") or []
    entry_count = len(entries) if isinstance(entries, (list, tuple)) else 0
    candidates: list[tuple[str, str]] = []
    seen = {video_id}
    skipped_invalid = 0
    skipped_duplicate = 0
    skipped_excluded = 0
    for entry in entries:
        if not isinstance(entry, dict):
            skipped_invalid += 1
            continue
        candidate_id = entry.get("id")
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            candidate_id = ""
        candidate_id = candidate_id.strip()
        candidate_title = entry.get("title")
        if not isinstance(candidate_title, str):
            candidate_title = ""
        candidate_title = candidate_title.strip()
        raw_url = entry.get("webpage_url") or entry.get("url") or ""
        if not isinstance(raw_url, str):
            raw_url = ""
        raw_url = raw_url.strip()
        if not candidate_id:
            candidate_id = youtube_video_id(raw_url) or ""
        if not raw_url and candidate_id:
            raw_url = f"https://www.youtube.com/watch?v={candidate_id}"
        if not raw_url.startswith(("http://", "https://")):
            skipped_invalid += 1
            continue
        if not candidate_id:
            skipped_invalid += 1
            continue
        if candidate_id in seen:
            skipped_duplicate += 1
            continue
        if candidate_id in excluded_ids:
            skipped_excluded += 1
            continue
        if (
            candidate_title
            and normalize_track_title(candidate_title) in excluded_titles
        ):
            skipped_excluded += 1
            continue
        seen.add(candidate_id)
        candidates.append((candidate_title, raw_url))
        if len(candidates) >= _MAX_RELATED_CANDIDATES:
            break

    if not candidates:
        log_event(
            "discord.music",
            "No related autoplay candidates were found",
            stage="related",
            reason="no_candidates",
            entries=str(entry_count),
            excluded=str(skipped_excluded),
            duplicates=str(skipped_duplicate),
            invalid=str(skipped_invalid),
        )
        return None

    fallback: Track | None = None
    expired = False
    resolve_failures = 0
    rejected_probes = 0
    inconclusive_probes = 0
    for candidate_title, candidate_url in candidates:
        if time.monotonic() >= deadline:
            expired = True
            break
        # Resolve the real video URL first: search results can return stream
        # URLs that FFmpeg rejects with 403.  Fall back to a title search for
        # videos whose direct page is blocked by a bot check.
        attempts = [candidate_url]
        if candidate_title:
            attempts.append(candidate_title)
        for target in attempts:
            if time.monotonic() >= deadline:
                expired = True
                break
            try:
                tracks = resolve_tracks(target, requester, 1)
            except MusicError:
                resolve_failures += 1
                continue
            for candidate in tracks:
                candidate_id = youtube_video_id(candidate.webpage_url) or ""
                if candidate_id and candidate_id in excluded_ids:
                    continue
                if normalize_track_title(candidate.title) in excluded_titles:
                    continue
                if not candidate.stream_url.strip():
                    continue
                if time.monotonic() >= deadline:
                    expired = True
                    break
                result = _probe_candidate(
                    candidate.stream_url,
                    deadline,
                    user_agent=candidate.user_agent,
                )
                if result is ProbeResult.PLAYABLE:
                    return candidate
                if result is ProbeResult.INCONCLUSIVE:
                    inconclusive_probes += 1
                    if fallback is None:
                        fallback = candidate
                        log_event(
                            "discord.music",
                            "Stream probe was inconclusive while resolving related music",
                            stage="related",
                        )
                else:
                    rejected_probes += 1
            if expired:
                break
        if expired:
            break
    if not expired and time.monotonic() >= deadline:
        expired = True
    if expired:
        log_event(
            "discord.music",
            "Related track resolution exceeded its time budget",
            stage="related",
            reason="time_budget_expired",
            candidates=str(len(candidates)),
            resolve_failures=str(resolve_failures),
            rejected_probes=str(rejected_probes),
            inconclusive_probes=str(inconclusive_probes),
            fallback=str(fallback is not None),
        )
        if fallback is not None:
            # Unlike an explicitly rejected stream, an inconclusive probe can
            # just mean FFmpeg ran out of time on a slow host. Prefer trying
            # the resolved stream over ending autoplay.
            log_event(
                "discord.music",
                "Using an unverified related stream after the time budget expired",
                stage="related",
                reason="unverified_fallback",
            )
            return fallback
        return None
    if fallback is not None:
        return fallback
    log_event(
        "discord.music",
        "No playable related autoplay track was found",
        stage="related",
        reason="no_playable_candidate",
        candidates=str(len(candidates)),
        resolve_failures=str(resolve_failures),
        rejected_probes=str(rejected_probes),
        inconclusive_probes=str(inconclusive_probes),
    )
    return None
