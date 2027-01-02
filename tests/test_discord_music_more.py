"""Edge-case tests for queue state, URL checks and stream resolution helpers."""

import sys
import threading
import time
import types
from typing import Any

import pytest

import services.discord_music as music


def _track(
    title: str,
    duration: int | None = 120,
    url: str = "https://x.test/a",
    requester: str = "Tester",
) -> music.Track:
    return music.Track(
        title=title,
        stream_url=f"{url}-stream",
        webpage_url=url,
        duration=duration,
        requester=requester,
    )


def _fake_yt_dlp(monkeypatch: Any, result: Any) -> None:
    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            self.options = options

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            if isinstance(result, Exception):
                raise result
            return result

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)


def test_state_remove_validates_bool_and_non_int_positions():
    state = music.GuildMusicState(queue=[_track("A")])
    with pytest.raises(music.MusicError, match="whole number"):
        state.remove(True)
    with pytest.raises(music.MusicError, match="whole number"):
        state.remove("1")  # type: ignore[arg-type]
    with pytest.raises(music.MusicError, match="empty"):
        music.GuildMusicState().remove(1)


def test_state_pause_resume_and_elapsed_edge_cases():
    idle = music.GuildMusicState()
    assert idle.elapsed(now=50.0) == 0

    state = music.GuildMusicState()
    state.mark_paused(now=10.0)
    state.mark_paused(now=20.0)
    assert state.paused_at == 10.0
    state.mark_resumed(now=30.0)
    assert state.started_at == 20.0
    state.mark_resumed(now=40.0)
    assert state.started_at == 20.0


def test_render_nowplaying_handles_empty_and_unknown_duration():
    assert (
        music.render_nowplaying(music.GuildMusicState())
        == "Nothing is playing right now."
    )
    track = music.Track("Live", "https://cdn.test/live", duration=None)
    state = music.GuildMusicState(current=track)
    rendered = music.render_nowplaying(state, elapsed=65)
    assert "Elapsed: `1:05`" in rendered


def test_render_queue_truncates_long_queues_without_total_duration():
    queue = [_track(f"Track {index}", duration=None) for index in range(12)]
    state = music.GuildMusicState(queue=queue)
    rendered = music.render_queue(state)
    assert "… and 2 more" in rendered
    assert "Queue length" not in rendered
    assert "The queue is empty." in music.render_queue(music.GuildMusicState())


def test_safe_media_url_rejects_invalid_urls_and_missing_hosts():
    assert music.is_safe_media_url("http://[::1") is False
    assert music.is_safe_media_url("https:///path") is False


def test_track_from_info_handles_bad_metadata_types():
    track = music.track_from_info(
        {
            "title": "  Song  ",
            "url": "https://cdn.test/audio",
            "webpage_url": 123,
            "duration": "oops",
            "thumbnail": 456,
            "http_headers": {"user-agent": " Browser/2.0 "},
        }
    )
    assert track is not None
    assert track.webpage_url == ""
    assert track.duration is None
    assert track.thumbnail == ""
    assert track.user_agent == "Browser/2.0"

    negative = music.track_from_info(
        {"url": "https://cdn.test/audio", "duration": "-5", "http_headers": "bad"}
    )
    assert negative is not None
    assert negative.duration is None
    assert negative.user_agent == ""


def test_resolve_tracks_rejects_long_query_and_odd_results(monkeypatch):
    with pytest.raises(music.MusicError, match="too long"):
        music.resolve_tracks("a" * 501)

    _fake_yt_dlp(monkeypatch, RuntimeError("weird failure"))
    with pytest.raises(music.MusicError, match="weird failure"):
        music.resolve_tracks("song")

    _fake_yt_dlp(monkeypatch, RuntimeError())
    with pytest.raises(music.MusicError, match="Could not find or load"):
        music.resolve_tracks("song")

    _fake_yt_dlp(monkeypatch, ["not", "a", "dict"])
    with pytest.raises(music.MusicError, match="No playable track"):
        music.resolve_tracks("song")

    _fake_yt_dlp(
        monkeypatch,
        {"entries": [{"title": "No URL"}, "not a dict"]},
    )
    with pytest.raises(music.MusicError, match="No playable track"):
        music.resolve_tracks("song")


def test_is_playlist_url_handles_bad_urls_and_youtube_channel_paths():
    assert music.is_playlist_url("http://[::1") is False
    assert music.is_playlist_url("https://www.youtube.com/@channel") is False
    assert music.is_playlist_url("https://www.youtube.com/c/name") is False
    assert music.is_playlist_url("https://www.youtube.com/playlist") is True
    assert music.is_playlist_url("https://example.com/watch?v=1") is False


def test_flat_entry_webpage_url_reads_urls_and_ids():
    assert (
        music._flat_entry_webpage_url(
            {"webpage_url": " https://example.com/watch ", "url": "https://other"}
        )
        == "https://example.com/watch"
    )
    assert (
        music._flat_entry_webpage_url({"id": "djV11Xbc914"})
        == "https://www.youtube.com/watch?v=djV11Xbc914"
    )
    assert music._flat_entry_webpage_url({"url": 123, "id": "bad"}) == ""


def test_resolve_playlist_validates_input_and_rejects_bad_entries(monkeypatch):
    with pytest.raises(music.MusicError, match="song name"):
        music.resolve_playlist("   ")
    with pytest.raises(music.MusicError, match="too long"):
        music.resolve_playlist("a" * 501)
    with pytest.raises(music.MusicError, match="http"):
        music.resolve_playlist("not a link")
    with pytest.raises(music.MusicError, match="local"):
        music.resolve_playlist("http://127.0.0.1/list")
    monkeypatch.setitem(sys.modules, "yt_dlp", None)
    with pytest.raises(music.MusicError, match="yt-dlp"):
        music.resolve_playlist("https://example.com/list")

    _fake_yt_dlp(monkeypatch, RuntimeError("ERROR: Playlist gone"))
    with pytest.raises(music.MusicError, match="playlist: Playlist gone"):
        music.resolve_playlist("https://example.com/list")

    _fake_yt_dlp(monkeypatch, ["not", "a", "dict"])
    with pytest.raises(music.MusicError, match="No playable track"):
        music.resolve_playlist("https://example.com/list")

    _fake_yt_dlp(
        monkeypatch,
        {
            "entries": [
                "not a dict",
                {"title": "No URL"},
                {"url": "ftp://example.com/file", "title": "Bad scheme"},
                {"id": "djV11Xbc914", "title": "Bad duration", "duration": "oops"},
                {
                    "id": "OMOGaugKpzs",
                    "title": "Negative",
                    "duration": -2,
                    "thumbnail": 123,
                },
                {"id": "dQw4w9WgXcQ", "title": ""},
            ]
        },
    )
    tracks = music.resolve_playlist("https://example.com/list", "Bob", 10)
    assert [track.title for track in tracks] == [
        "Bad duration",
        "Negative",
        "Unknown title",
    ]
    assert tracks[0].duration is None and tracks[1].duration is None
    assert tracks[1].thumbnail == ""

    _fake_yt_dlp(monkeypatch, {"entries": [{"title": "broken"}]})
    with pytest.raises(music.MusicError, match="No playable track"):
        music.resolve_playlist("https://example.com/list")


def test_track_stream_key_uses_url_or_title_when_not_youtube():
    assert (
        music.track_stream_key(
            music.Track("Song", "", webpage_url="https://example.com/song")
        )
        == "url:https://example.com/song"
    )
    assert music.track_stream_key(music.Track("My Song", "")) == "title:my song"
    assert (
        music.track_stream_key(
            music.Track(
                "Song", "", webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ"
            )
        )
        == "yt:dQw4w9WgXcQ"
    )


def test_stream_caches_prune_expired_entries(monkeypatch):
    music.clear_stream_cache()
    now = time.monotonic()
    try:
        with music._STREAM_CACHE_LOCK:
            music._STREAM_CACHE["old"] = (
                now - music.STREAM_CACHE_TTL - 1,
                _track("Old"),
            )
            music._STREAM_FAILURE_CACHE["old"] = (
                now - music.STREAM_FAILURE_CACHE_TTL - 1,
                "old failure",
            )
            music._prune_stream_caches_locked(now)
            assert "old" not in music._STREAM_CACHE
            assert "old" not in music._STREAM_FAILURE_CACHE

        stored = _track("Cached")
        music._STREAM_CACHE["key"] = (now, stored)
        assert music._cached_stream("key", "") is stored
        assert music._cached_stream("key", "Ann").requester == "Ann"
    finally:
        music.clear_stream_cache()


def test_probe_candidate_and_probe_stream_url_branches(monkeypatch):
    assert (
        music._probe_candidate("https://cdn.test/a", time.monotonic() - 1)
        is music.ProbeResult.INCONCLUSIVE
    )

    monkeypatch.setattr(music.shutil, "which", lambda name: "/bin/ffmpeg")
    assert (
        music.probe_stream_url("https://cdn.test/a", timeout=0)
        is music.ProbeResult.INCONCLUSIVE
    )

    class BusySemaphore:
        def acquire(self, timeout: float) -> bool:
            return False

        def release(self) -> None:
            return None

    monkeypatch.setattr(music, "_PROBE_SEMAPHORE", BusySemaphore())
    assert (
        music.probe_stream_url("https://cdn.test/a") is music.ProbeResult.INCONCLUSIVE
    )

    class WeirdSemaphore:
        def acquire(self, timeout: float) -> bool:
            return True

        def release(self) -> None:
            return None

    monkeypatch.setattr(music, "_PROBE_SEMAPHORE", WeirdSemaphore())
    monkeypatch.setattr(
        music,
        "time",
        types.SimpleNamespace(monotonic=lambda: 5.0),
    )
    assert (
        music.probe_stream_url("https://cdn.test/a", timeout=0.5)
        is music.ProbeResult.INCONCLUSIVE
    )


def test_lookup_track_stream_fallback_without_requester(monkeypatch):
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    candidate = music.Track(
        "First",
        "https://cdn.test/slow",
        webpage_url=stub.webpage_url,
    )
    monkeypatch.setattr(
        music, "resolve_tracks", lambda query, requester="", limit=1: [candidate]
    )
    monkeypatch.setattr(
        music,
        "probe_stream_url",
        lambda url, **kwargs: music.ProbeResult.INCONCLUSIVE,
    )

    result = music._lookup_track_stream(stub)

    assert result is candidate
    assert result.requester == ""


def test_lookup_track_stream_expires_before_first_attempt(monkeypatch):
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    with pytest.raises(music.MusicError, match="Timed out"):
        music._lookup_track_stream(stub, deadline=time.monotonic() - 1)


def test_lookup_track_stream_stops_when_deadline_passes_during_candidates(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(music, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    first = music.Track("First", "https://cdn.test/1", webpage_url=stub.webpage_url)
    second = music.Track("First", "https://cdn.test/2", webpage_url=stub.webpage_url)
    monkeypatch.setattr(
        music, "resolve_tracks", lambda query, requester="", limit=1: [first, second]
    )

    def probe(url: str, **kwargs: Any) -> music.ProbeResult:
        now[0] = 200.0
        return music.ProbeResult.INCONCLUSIVE

    monkeypatch.setattr(music, "probe_stream_url", probe)
    with pytest.raises(music.MusicError, match="Timed out"):
        music._lookup_track_stream(stub, deadline=110.0)


def test_resolve_track_stream_returns_cached_stream_inside_lock(monkeypatch):
    music.clear_stream_cache()
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Ann",
    )
    key = music.track_stream_key(stub)
    stored = music.Track(
        "First", "https://cdn.test/cached", webpage_url=stub.webpage_url
    )
    with music._STREAM_CACHE_LOCK:
        music._STREAM_CACHE[key] = (time.monotonic(), stored)
    try:
        monkeypatch.setattr(music, "_cached_stream", lambda k, r: None)
        result = music.resolve_track_stream(stub)
    finally:
        music.clear_stream_cache()
    assert result.stream_url == "https://cdn.test/cached"
    assert result.requester == "Ann"


def test_resolve_track_stream_returns_cached_failure_inside_lock(monkeypatch):
    music.clear_stream_cache()
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    key = music.track_stream_key(stub)
    with music._STREAM_CACHE_LOCK:
        music._STREAM_FAILURE_CACHE[key] = (time.monotonic(), "broken stream")
    try:
        monkeypatch.setattr(music, "_cached_stream", lambda k, r: None)
        monkeypatch.setattr(music, "_cached_stream_failure", lambda k: None)
        with pytest.raises(music.MusicError, match="broken stream"):
            music.resolve_track_stream(stub)
    finally:
        music.clear_stream_cache()


def test_resolve_track_stream_waits_for_other_owner_and_uses_result(monkeypatch):
    music.clear_stream_cache()
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Ann",
    )
    key = music.track_stream_key(stub)
    event = threading.Event()
    event.set()
    with music._STREAM_CACHE_LOCK:
        music._STREAM_INFLIGHT[key] = event
    try:
        monkeypatch.setattr(music, "_cached_stream", lambda k, r: None)
        monkeypatch.setattr(music, "_cached_stream_failure", lambda k: None)
        monkeypatch.setattr(
            music,
            "_lookup_track_stream",
            lambda track, *, deadline=None: music.Track(
                "First", "https://cdn.test/looked", webpage_url=track.webpage_url
            ),
        )
        result = music.resolve_track_stream(stub, deadline=time.monotonic() + 5)
    finally:
        with music._STREAM_CACHE_LOCK:
            music._STREAM_INFLIGHT.pop(key, None)
        music.clear_stream_cache()
    assert result.stream_url == "https://cdn.test/looked"


def test_resolve_track_stream_waits_for_other_owner_and_uses_cache(monkeypatch):
    music.clear_stream_cache()
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Ann",
    )
    key = music.track_stream_key(stub)
    event = threading.Event()
    event.set()
    stored = music.Track(
        "First", "https://cdn.test/shared", webpage_url=stub.webpage_url
    )
    with music._STREAM_CACHE_LOCK:
        music._STREAM_INFLIGHT[key] = event
    try:
        monkeypatch.setattr(
            music, "_cached_stream", lambda k, r: None if r == "Ann" else stored
        )
        # The first lookup and the lookup after waiting both run in this test,
        # so return the cached track only on the second call.
        calls = {"count": 0}

        def cached(k: str, r: str) -> music.Track | None:
            calls["count"] += 1
            return stored if calls["count"] > 1 else None

        monkeypatch.setattr(music, "_cached_stream", cached)
        monkeypatch.setattr(music, "_cached_stream_failure", lambda k: None)
        result = music.resolve_track_stream(stub, deadline=time.monotonic() + 5)
    finally:
        with music._STREAM_CACHE_LOCK:
            music._STREAM_INFLIGHT.pop(key, None)
        music.clear_stream_cache()
    assert result.stream_url == "https://cdn.test/shared"


def test_resolve_track_stream_waits_for_other_owner_and_uses_failure(monkeypatch):
    music.clear_stream_cache()
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    key = music.track_stream_key(stub)
    event = threading.Event()
    event.set()
    with music._STREAM_CACHE_LOCK:
        music._STREAM_INFLIGHT[key] = event
    try:
        monkeypatch.setattr(music, "_cached_stream", lambda k, r: None)
        calls = {"count": 0}

        def failure(k: str) -> str | None:
            calls["count"] += 1
            return "later failure" if calls["count"] > 1 else None

        monkeypatch.setattr(music, "_cached_stream_failure", failure)
        with pytest.raises(music.MusicError, match="later failure"):
            music.resolve_track_stream(stub, deadline=time.monotonic() + 5)
    finally:
        with music._STREAM_CACHE_LOCK:
            music._STREAM_INFLIGHT.pop(key, None)
        music.clear_stream_cache()


def test_resolve_track_stream_does_not_cache_unexpected_errors(monkeypatch):
    music.clear_stream_cache()
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    key = music.track_stream_key(stub)
    try:
        monkeypatch.setattr(
            music,
            "_lookup_track_stream",
            lambda track, *, deadline=None: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        with pytest.raises(RuntimeError, match="boom"):
            music.resolve_track_stream(stub)
        assert key not in music._STREAM_FAILURE_CACHE
        assert key not in music._STREAM_INFLIGHT
    finally:
        music.clear_stream_cache()


def test_youtube_video_id_handles_invalid_url():
    assert music.youtube_video_id("http://[::1") is None


def test_refresh_stream_url_times_out_before_probing(monkeypatch):
    current = music.Track(
        "Current Song",
        "https://cdn.test/old",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    with pytest.raises(music.MusicError, match="Timed out reopening"):
        music.refresh_stream_url(current, deadline=time.monotonic() - 1)


def test_refresh_stream_url_times_out_when_deadline_passes_during_candidates(
    monkeypatch,
):
    now = [100.0]
    monkeypatch.setattr(music, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    current = music.Track(
        "Current Song",
        "https://cdn.test/old",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    empty = music.Track("Current Song", "", webpage_url=current.webpage_url)
    good = music.Track(
        "Current Song", "https://cdn.test/new", webpage_url=current.webpage_url
    )

    def resolve(query: str, requester: str = "", limit: int = 50) -> list[music.Track]:
        now[0] = 200.0
        return [empty, good]

    monkeypatch.setattr(music, "resolve_tracks", resolve)
    monkeypatch.setattr(
        music, "probe_stream_url", lambda *args, **kwargs: music.ProbeResult.PLAYABLE
    )
    with pytest.raises(music.MusicError, match="Timed out reopening"):
        music.refresh_stream_url(current, start_seconds=10, deadline=110.0)


def test_refresh_stream_url_uses_inconclusive_candidate_then_keeps_playable_old(
    monkeypatch,
):
    current = music.Track(
        "Current Song",
        "https://cdn.test/old",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    candidate = music.Track(
        "Current Song", "https://cdn.test/candidate", webpage_url=current.webpage_url
    )
    probes: list[str] = []
    monkeypatch.setattr(
        music, "resolve_tracks", lambda query, requester="", limit=50: [candidate]
    )

    def probe(url: str, start_seconds: int = 0, **kwargs: Any) -> music.ProbeResult:
        probes.append(url)
        if url == candidate.stream_url:
            return music.ProbeResult.INCONCLUSIVE
        return music.ProbeResult.PLAYABLE

    monkeypatch.setattr(music, "probe_stream_url", probe)
    result = music.refresh_stream_url(current, start_seconds=15)
    assert result is current
    assert current.stream_url in probes


def test_refresh_stream_url_returns_old_stream_after_inconclusive_probe(monkeypatch):
    current = music.Track(
        "Current Song",
        "https://cdn.test/old",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    monkeypatch.setattr(
        music,
        "resolve_tracks",
        lambda query, requester="", limit=50: (_ for _ in ()).throw(
            music.MusicError("missing")
        ),
    )
    monkeypatch.setattr(
        music,
        "probe_stream_url",
        lambda url, start_seconds=0, **kwargs: music.ProbeResult.INCONCLUSIVE,
    )
    result = music.refresh_stream_url(current, start_seconds=5)
    assert result is current


def test_refresh_stream_url_times_out_after_inconclusive_old_probe(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(music, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    current = music.Track(
        "Current Song",
        "https://cdn.test/old",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    monkeypatch.setattr(
        music,
        "resolve_tracks",
        lambda query, requester="", limit=50: (_ for _ in ()).throw(
            music.MusicError("missing")
        ),
    )

    def probe(url: str, start_seconds: int = 0, **kwargs: Any) -> music.ProbeResult:
        now[0] = 200.0
        return music.ProbeResult.INCONCLUSIVE

    monkeypatch.setattr(music, "probe_stream_url", probe)
    with pytest.raises(music.MusicError, match="Timed out reopening"):
        music.refresh_stream_url(current, start_seconds=5, deadline=110.0)


def test_resolve_related_track_handles_errors_and_odd_entries(monkeypatch):
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    _fake_yt_dlp(monkeypatch, RuntimeError("ERROR: Mix blocked"))
    with pytest.raises(music.MusicError, match="related tracks: Mix blocked"):
        music.resolve_related_track(current)

    _fake_yt_dlp(monkeypatch, ["not", "a", "dict"])
    assert music.resolve_related_track(current) is None

    entries = [
        "not a dict",
        {"id": 123, "url": 456},
        {"id": "djV11Xbc914"},
        {"id": "dQw4w9WgXcQ"},
        {"id": "cand0000001"},
        {"id": "cand0000002"},
        {"id": "cand0000003"},
        {"id": "cand0000004"},
        {"id": "cand0000005"},
        {"id": "cand0000006"},
    ]
    _fake_yt_dlp(monkeypatch, {"entries": entries})
    monkeypatch.setattr(
        music,
        "resolve_tracks",
        lambda query, requester="", limit=1: (_ for _ in ()).throw(
            music.MusicError("missing")
        ),
    )
    assert music.resolve_related_track(current) is None


def test_resolve_related_track_skips_duplicates_and_returns_fallback(monkeypatch):
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            return {
                "entries": [
                    {
                        "id": "next1234567",
                        "url": "https://www.youtube.com/watch?v=next1234567",
                        "title": "Blocked Song",
                    }
                ]
            }

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    resolved = [
        music.Track(
            "Current Song",
            "https://cdn.test/excluded-id",
            webpage_url=current.webpage_url,
        ),
        music.Track(
            "Current Song (Official Video)",
            "https://cdn.test/excluded-title",
            webpage_url="https://www.youtube.com/watch?v=other123456",
        ),
        music.Track(
            "Good",
            "",
            webpage_url="https://www.youtube.com/watch?v=fresh12345",
        ),
        music.Track(
            "Good",
            "https://cdn.test/good",
            webpage_url="https://www.youtube.com/watch?v=fresh12345",
        ),
    ]
    monkeypatch.setattr(
        music, "resolve_tracks", lambda query, requester="", limit=1: list(resolved)
    )
    monkeypatch.setattr(
        music,
        "probe_stream_url",
        lambda url, **kwargs: music.ProbeResult.INCONCLUSIVE,
    )

    related = music.resolve_related_track(current)

    assert related is not None
    assert related.stream_url == "https://cdn.test/good"


def test_resolve_related_track_times_out_when_deadline_passes_during_lookup(
    monkeypatch,
):
    now = [100.0]
    monkeypatch.setattr(music, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    candidate = music.Track(
        "Next Song",
        "https://cdn.test/next",
        webpage_url="https://www.youtube.com/watch?v=next1234567",
    )

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            return {
                "entries": [
                    {
                        "id": "next1234567",
                        "url": "https://www.youtube.com/watch?v=next1234567",
                        "title": "Next Song",
                    }
                ]
            }

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)

    def resolve(query: str, requester: str = "", limit: int = 1) -> list[music.Track]:
        now[0] = 200.0
        return [candidate]

    monkeypatch.setattr(music, "resolve_tracks", resolve)
    monkeypatch.setattr(
        music,
        "probe_stream_url",
        lambda url, **kwargs: music.ProbeResult.PLAYABLE,
    )

    assert music.resolve_related_track(current, deadline=110.0) is None
