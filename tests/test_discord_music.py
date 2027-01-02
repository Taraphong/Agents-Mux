"""Queue, resolution and formatting tests for the Discord music commands."""

import subprocess
import sys
import time
import types
from typing import Any

import pytest

import services.discord_music as music


def _track(
    title: str, duration: int | None = 120, url: str = "https://x.test/a"
) -> music.Track:
    return music.Track(
        title=title,
        stream_url=f"{url}-stream",
        webpage_url=url,
        duration=duration,
        requester="Tester",
    )


def _fake_yt_dlp(monkeypatch: Any, result: Any) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            self.options = options
            calls.append({"options": options, "target": ""})

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            calls[-1]["target"] = target
            calls[-1]["download"] = download
            if isinstance(result, Exception):
                raise result
            return result

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    return calls


def test_track_from_info_reads_metadata_and_rejects_missing_stream():
    track = music.track_from_info(
        {
            "title": "  Song  ",
            "url": " https://cdn.test/audio ",
            "webpage_url": "https://example.test/watch",
            "duration": "245.7",
            "thumbnail": "https://img.test/t.jpg",
        },
        "Alice",
    )
    assert track is not None
    assert track.title == "Song"
    assert track.stream_url == "https://cdn.test/audio"
    assert track.duration == 245
    assert track.requester == "Alice"
    assert music.track_from_info({"title": "No URL"}) is None
    assert music.track_from_info("not a dict") is None
    with_headers = music.track_from_info(
        {
            "title": "Headers",
            "url": "https://cdn.test/audio",
            "http_headers": {"User-Agent": " Browser/1.0 "},
        }
    )
    assert with_headers is not None and with_headers.user_agent == "Browser/1.0"


def test_resolve_tracks_searches_youtube_for_a_plain_query(monkeypatch):
    calls = _fake_yt_dlp(
        monkeypatch,
        {
            "title": "Found Song",
            "url": "https://cdn.test/audio",
            "webpage_url": "https://youtube.test/watch?v=1",
            "duration": 90,
        },
    )
    tracks = music.resolve_tracks("some song", "Bob")
    assert [track.title for track in tracks] == ["Found Song"]
    assert tracks[0].requester == "Bob"
    assert calls[0]["target"] == "ytsearch1:some song"
    assert calls[0]["download"] is False
    assert calls[0]["options"]["format"] == "bestaudio/best"


def test_resolve_tracks_reads_a_playlist_up_to_the_limit(monkeypatch):
    entries = [
        {"title": f"Track {index}", "url": f"https://cdn.test/{index}"}
        for index in range(4)
    ]
    entries.append({"title": "Broken"})
    _fake_yt_dlp(monkeypatch, {"_type": "playlist", "entries": entries})
    tracks = music.resolve_tracks("https://youtube.test/playlist?list=1", "Bob", 3)
    assert [track.title for track in tracks] == ["Track 0", "Track 1", "Track 2"]


def test_resolve_tracks_reports_yt_dlp_errors(monkeypatch):
    _fake_yt_dlp(monkeypatch, RuntimeError("ERROR: Video unavailable"))
    with pytest.raises(music.MusicError, match="Video unavailable"):
        music.resolve_tracks("missing song")


def test_resolve_tracks_reports_a_missing_yt_dlp_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "yt_dlp", None)
    with pytest.raises(music.MusicError, match="yt-dlp"):
        music.resolve_tracks("song")


def test_resolve_tracks_rejects_empty_local_and_non_http_targets():
    with pytest.raises(music.MusicError, match="song name"):
        music.resolve_tracks("   ")
    with pytest.raises(music.MusicError, match="http"):
        music.resolve_tracks("ftp://example.test/file.mp3")
    with pytest.raises(music.MusicError, match="local"):
        music.resolve_tracks("http://127.0.0.1/audio")
    with pytest.raises(music.MusicError, match="local"):
        music.resolve_tracks("http://localhost/audio")


def test_youtube_video_id_parses_watch_short_and_music_urls():
    assert (
        music.youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        == "dQw4w9WgXcQ"
    )
    assert (
        music.youtube_video_id("https://youtu.be/dQw4w9WgXcQ?si=abc") == "dQw4w9WgXcQ"
    )
    assert (
        music.youtube_video_id(
            "https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ"
        )
        == "dQw4w9WgXcQ"
    )
    assert music.youtube_video_id("https://example.com/watch?v=dQw4w9WgXcQ") is None
    assert music.youtube_video_id("https://www.youtube.com/watch?v=bad") is None
    assert music.youtube_video_id("") is None


def test_resolve_related_track_skips_current_video_and_resolves_candidate(monkeypatch):
    calls: list[dict[str, Any]] = []

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            self.options = options
            calls.append({"options": options, "target": ""})

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            calls[-1]["target"] = target
            if "list=RD" in target:
                return {
                    "_type": "playlist",
                    "entries": [
                        {
                            "id": "dQw4w9WgXcQ",
                            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                            "title": "Current Song",
                        },
                        {
                            "id": "next1234567",
                            "url": "https://www.youtube.com/watch?v=next1234567",
                            "title": "Next Song",
                        },
                    ],
                }
            return {
                "title": "Related Song",
                "url": "https://cdn.test/related",
                "webpage_url": target,
                "duration": 123,
            }

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    monkeypatch.setattr(
        music, "probe_stream_url", lambda url, **kwargs: music.ProbeResult.PLAYABLE
    )
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Alice",
    )

    related = music.resolve_related_track(current, "Bob")

    assert related is not None
    assert related.title == "Related Song"
    assert related.requester == "Bob"
    assert related.stream_url == "https://cdn.test/related"
    assert calls[0]["target"] == (
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ"
    )
    assert calls[0]["options"]["extract_flat"] is True
    assert calls[0]["options"]["playlistend"] == 12
    assert calls[1]["target"] == "https://www.youtube.com/watch?v=next1234567"


def test_resolve_related_track_falls_back_to_title_search_when_url_fails(
    monkeypatch,
):
    calls: list[str] = []

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            calls.append(target)
            if "list=RD" in target:
                return {
                    "entries": [
                        {
                            "id": "current1234",
                            "url": "https://www.youtube.com/watch?v=current1234",
                            "title": "Current Song",
                        },
                        {
                            "id": "next1234567",
                            "url": "https://www.youtube.com/watch?v=next1234567",
                            "title": "Blocked Song",
                        },
                    ]
                }
            if target == "https://www.youtube.com/watch?v=next1234567":
                raise RuntimeError("ERROR: Sign in to confirm you're not a bot")
            return {
                "title": "Search Fallback Song",
                "url": "https://cdn.test/search-fallback",
                "webpage_url": target,
                "duration": 100,
            }

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    monkeypatch.setattr(
        music, "probe_stream_url", lambda url, **kwargs: music.ProbeResult.PLAYABLE
    )
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=current1234",
    )

    related = music.resolve_related_track(current)

    assert related is not None and related.title == "Search Fallback Song"
    assert calls[1] == "https://www.youtube.com/watch?v=next1234567"
    assert calls[2] == "ytsearch1:Blocked Song"


def test_resolve_related_track_tries_next_candidate_when_first_fails(monkeypatch):
    calls: list[str] = []

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            calls.append(target)
            if "list=RD" in target:
                return {
                    "entries": [
                        {
                            "id": "current1234",
                            "url": "https://www.youtube.com/watch?v=current1234",
                        },
                        {
                            "id": "first123456",
                            "url": "https://www.youtube.com/watch?v=first123456",
                            "title": "First Candidate",
                        },
                        {
                            "id": "second12345",
                            "url": "https://www.youtube.com/watch?v=second12345",
                            "title": "Second Candidate",
                        },
                    ]
                }
            if target in {
                "ytsearch1:First Candidate",
                "https://www.youtube.com/watch?v=first123456",
            }:
                raise RuntimeError("ERROR: Video unavailable")
            return {
                "title": "Fallback Song",
                "url": "https://cdn.test/fallback",
                "webpage_url": "https://www.youtube.com/watch?v=second12345",
                "duration": 100,
            }

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    monkeypatch.setattr(
        music, "probe_stream_url", lambda url, **kwargs: music.ProbeResult.PLAYABLE
    )
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=current1234",
    )

    related = music.resolve_related_track(current)

    assert related is not None and related.title == "Fallback Song"
    assert "https://www.youtube.com/watch?v=second12345" in calls


def test_resolve_related_track_rejects_a_stream_ffmpeg_cannot_open(monkeypatch):
    calls: list[str] = []

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            calls.append(target)
            if "list=RD" in target:
                return {
                    "entries": [
                        {
                            "id": "current1234",
                            "url": "https://www.youtube.com/watch?v=current1234",
                        },
                        {
                            "id": "next1234567",
                            "url": "https://www.youtube.com/watch?v=next1234567",
                            "title": "Blocked Song",
                        },
                    ]
                }
            return {
                "title": "Related Song",
                "url": "https://cdn.test/bad"
                if "next1234567" in target
                else "https://cdn.test/good",
                "webpage_url": target,
                "duration": 100,
            }

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    checked: list[str] = []

    def playable(url: str, **kwargs: Any) -> music.ProbeResult:
        checked.append(url)
        return (
            music.ProbeResult.REJECTED
            if url == "https://cdn.test/bad"
            else music.ProbeResult.PLAYABLE
        )

    monkeypatch.setattr(music, "probe_stream_url", playable)
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=current1234",
    )

    related = music.resolve_related_track(current)

    assert related is not None
    assert related.stream_url == "https://cdn.test/good"
    assert checked == ["https://cdn.test/bad", "https://cdn.test/good"]
    assert calls[1] == "https://www.youtube.com/watch?v=next1234567"
    assert calls[2] == "ytsearch1:Blocked Song"


def test_probe_stream_url_runs_ffmpeg_and_classifies_results(monkeypatch):
    seen: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: Any) -> Any:
        seen.append(args)
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(music.shutil, "which", lambda name: "/bin/ffmpeg")
    monkeypatch.setattr(music.subprocess, "run", fake_run)
    assert (
        music.probe_stream_url("https://cdn.test/audio") is music.ProbeResult.PLAYABLE
    )
    assert seen[-1][0] == "/bin/ffmpeg"
    assert "https://cdn.test/audio" in seen[-1]
    assert "-ss" not in seen[-1]
    assert music.stream_url_playable("https://cdn.test/audio") is True
    assert (
        music.probe_stream_url("https://cdn.test/audio", start_seconds=105)
        is music.ProbeResult.PLAYABLE
    )
    assert seen[-1][seen[-1].index("-ss") + 1] == "105"
    assert (
        music.probe_stream_url("https://cdn.test/audio", user_agent="Browser/1.0")
        is music.ProbeResult.PLAYABLE
    )
    assert seen[-1][seen[-1].index("-user_agent") + 1] == "Browser/1.0"

    monkeypatch.setattr(
        music.subprocess, "run", lambda args, **kw: types.SimpleNamespace(returncode=1)
    )
    assert (
        music.probe_stream_url("https://cdn.test/audio") is music.ProbeResult.REJECTED
    )
    assert music.stream_url_playable("https://cdn.test/audio") is False

    def raise_timeout(args: list[str], **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(args, kwargs.get("timeout", 1))

    monkeypatch.setattr(music.subprocess, "run", raise_timeout)
    assert (
        music.probe_stream_url("https://cdn.test/audio")
        is music.ProbeResult.INCONCLUSIVE
    )
    assert music.stream_url_playable("https://cdn.test/audio") is False

    def raise_os_error(args: list[str], **kwargs: Any) -> Any:
        raise OSError("transient failure")

    monkeypatch.setattr(music.subprocess, "run", raise_os_error)
    assert (
        music.probe_stream_url("https://cdn.test/audio")
        is music.ProbeResult.INCONCLUSIVE
    )

    monkeypatch.setattr(music.shutil, "which", lambda name: None)
    assert (
        music.probe_stream_url("https://cdn.test/audio")
        is music.ProbeResult.INCONCLUSIVE
    )
    assert music.stream_url_playable("https://cdn.test/audio") is False


def test_resolve_related_track_skips_recently_played_tracks_and_duplicate_titles(
    monkeypatch,
):
    calls: list[str] = []

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            calls.append(target)
            if "list=RD" in target:
                return {
                    "entries": [
                        {
                            "id": "current1234",
                            "url": "https://www.youtube.com/watch?v=current1234",
                            "title": "Current Song",
                        },
                        {
                            "id": "previous12",
                            "url": "https://www.youtube.com/watch?v=previous12",
                            "title": "Previous Song (Official Video)",
                        },
                        {
                            "id": "reupload12",
                            "url": "https://www.youtube.com/watch?v=reupload12",
                            "title": "Current Song [Altare Remix]",
                        },
                        {
                            "id": "fresh12345",
                            "url": "https://www.youtube.com/watch?v=fresh12345",
                            "title": "Fresh Related Song",
                        },
                    ]
                }
            return {
                "title": "Fresh Related Song"
                if "fresh12345" in target
                else "Unexpected Song",
                "url": "https://cdn.test/fresh"
                if "fresh12345" in target
                else "https://cdn.test/unexpected",
                "webpage_url": target,
                "duration": 100,
            }

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    monkeypatch.setattr(
        music, "probe_stream_url", lambda url, **kwargs: music.ProbeResult.PLAYABLE
    )
    current = music.Track(
        "Current Song (Official Video)",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=current1234",
    )
    previous = music.Track(
        "Previous Song",
        "https://cdn.test/previous",
        webpage_url="https://www.youtube.com/watch?v=previous12",
    )

    related = music.resolve_related_track(current, exclude=(previous,))

    assert related is not None
    assert related.title == "Fresh Related Song"
    assert not any("previous12" in target for target in calls)
    assert not any("reupload12" in target for target in calls)
    assert calls[1] == "https://www.youtube.com/watch?v=fresh12345"


def test_resolve_related_track_skips_resolved_duplicate_title(monkeypatch):
    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            if "list=RD" in target:
                return {
                    "entries": [
                        {
                            "id": "current1234",
                            "url": "https://www.youtube.com/watch?v=current1234",
                        },
                        {
                            "id": "dupe1234567",
                            "url": "https://www.youtube.com/watch?v=dupe1234567",
                            "title": "Current Song (Official Video)",
                        },
                        {
                            "id": "fresh12345",
                            "url": "https://www.youtube.com/watch?v=fresh12345",
                            "title": "Fresh Song",
                        },
                    ]
                }
            if "fresh12345" in target:
                return {
                    "title": "Fresh Song",
                    "url": "https://cdn.test/fresh",
                    "webpage_url": target,
                    "duration": 100,
                }
            return {
                "title": "Current Song",
                "url": "https://cdn.test/dupe",
                "webpage_url": target,
                "duration": 100,
            }

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    monkeypatch.setattr(
        music, "probe_stream_url", lambda url, **kwargs: music.ProbeResult.PLAYABLE
    )
    current = music.Track(
        "Current Song [Altare Remix]",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=current1234",
    )

    related = music.resolve_related_track(current)

    assert related is not None
    assert related.title == "Fresh Song"


def test_state_remembers_played_tracks_and_clears_history():
    state = music.GuildMusicState()
    first = _track("First", url="https://x.test/first")
    second = _track("Second", url="https://x.test/second")
    state.remember_played(first)
    state.remember_played(second)
    state.remember_played(first)
    assert state.recently_played == [second, first]
    for index in range(music.MAX_RECENT_TRACKS + 5):
        state.remember_played(_track(f"Track {index}", url=f"https://x.test/{index}"))
    assert len(state.recently_played) == music.MAX_RECENT_TRACKS
    state.clear_recently_played()
    assert state.recently_played == []


def test_refresh_stream_url_resolves_a_fresh_url_and_probes_at_position(
    monkeypatch,
):
    calls: list[str] = []
    probes: list[tuple[str, int]] = []
    current = music.Track(
        "Current Song",
        "https://cdn.test/old",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Tester",
    )

    def resolve_tracks(query: str, requester: str = "", limit: int = 50):
        calls.append(query)
        return [
            music.Track(
                "Current Song",
                "https://cdn.test/fresh",
                webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                requester=requester,
            )
        ]

    def playable(url: str, start_seconds: int = 0, **kwargs: Any) -> music.ProbeResult:
        probes.append((url, start_seconds))
        return music.ProbeResult.PLAYABLE

    monkeypatch.setattr(music, "resolve_tracks", resolve_tracks)
    monkeypatch.setattr(music, "probe_stream_url", playable)

    fresh = music.refresh_stream_url(current, start_seconds=105)

    assert fresh.stream_url == "https://cdn.test/fresh"
    assert fresh.webpage_url == current.webpage_url
    assert calls == ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"]
    assert probes == [("https://cdn.test/fresh", 105)]


def test_refresh_stream_url_falls_back_to_title_and_old_url(monkeypatch):
    current = music.Track(
        "Current Song",
        "https://cdn.test/old",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Tester",
    )
    calls: list[str] = []

    def resolve_tracks(query: str, requester: str = "", limit: int = 50):
        calls.append(query)
        if query.startswith("http"):
            raise music.MusicError("ERROR: bot check")
        return [
            music.Track(
                "Another Video",
                "https://cdn.test/other",
                webpage_url="https://www.youtube.com/watch?v=other123456",
            )
        ]

    def playable(url: str, start_seconds: int = 0, **kwargs: Any) -> music.ProbeResult:
        if url == "https://cdn.test/old" and start_seconds == 90:
            return music.ProbeResult.PLAYABLE
        return music.ProbeResult.REJECTED

    monkeypatch.setattr(music, "resolve_tracks", resolve_tracks)
    monkeypatch.setattr(music, "probe_stream_url", playable)

    refreshed = music.refresh_stream_url(current, start_seconds=90)

    assert refreshed is current
    assert calls == [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "Current Song",
    ]


def test_refresh_stream_url_raises_when_nothing_opens_at_position(monkeypatch):
    current = music.Track(
        "Current Song",
        "https://cdn.test/old",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    monkeypatch.setattr(
        music,
        "resolve_tracks",
        lambda q, requester="", limit=50: (_ for _ in ()).throw(
            music.MusicError("missing")
        ),
    )
    monkeypatch.setattr(
        music,
        "probe_stream_url",
        lambda url, start_seconds=0, **k: music.ProbeResult.REJECTED,
    )
    with pytest.raises(music.MusicError, match="reopen that stream"):
        music.refresh_stream_url(current, start_seconds=30)

    external = music.Track("External", "https://cdn.test/live", "https://cdn.test/live")
    monkeypatch.setattr(
        music,
        "probe_stream_url",
        lambda url, start_seconds=0, **k: music.ProbeResult.PLAYABLE,
    )
    assert music.refresh_stream_url(external, start_seconds=5) is external


def test_resolve_related_track_logs_when_every_candidate_is_filtered(monkeypatch):
    events: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        music,
        "log_event",
        lambda event, message, **details: events.append((message, details)),
    )
    _fake_yt_dlp(
        monkeypatch,
        {
            "entries": [
                {
                    "id": "current1234",
                    "url": "https://www.youtube.com/watch?v=current1234",
                    "title": "Current Song",
                },
                {
                    "id": "previous123",
                    "url": "https://www.youtube.com/watch?v=previous123",
                    "title": "Previous Song",
                },
            ]
        },
    )
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=current1234",
    )
    previous = music.Track(
        "Previous Song",
        "https://cdn.test/previous",
        webpage_url="https://www.youtube.com/watch?v=previous123",
    )
    assert music.resolve_related_track(current, exclude=(previous,)) is None
    assert any(
        message == "No related autoplay candidates were found"
        and details.get("reason") == "no_candidates"
        and details.get("excluded") == "1"
        for message, details in events
    )


def test_resolve_related_track_logs_when_no_candidate_is_playable(monkeypatch):
    events: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        music,
        "log_event",
        lambda event, message, **details: events.append((message, details)),
    )

    def extract_track(target: str, download: bool = False) -> Any:
        return {
            "title": "Blocked Song",
            "url": "https://cdn.test/bad",
            "webpage_url": target,
            "duration": 100,
        }

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            if "list=RD" in target:
                return {
                    "entries": [
                        {
                            "id": "next1234567",
                            "url": "https://www.youtube.com/watch?v=next1234567",
                            "title": "Blocked Song",
                        }
                    ]
                }
            return extract_track(target)

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    monkeypatch.setattr(
        music,
        "probe_stream_url",
        lambda url, start_seconds=0, **kwargs: music.ProbeResult.REJECTED,
    )
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=current1234",
    )
    assert music.resolve_related_track(current) is None
    assert any(
        message == "No playable related autoplay track was found"
        and details.get("reason") == "no_playable_candidate"
        and details.get("rejected_probes") == "2"
        for message, details in events
    )


def test_resolve_related_track_returns_none_for_non_youtube_tracks(monkeypatch):
    monkeypatch.setitem(sys.modules, "yt_dlp", None)
    track = music.Track(
        "External", "https://cdn.test/a", webpage_url="https://vimeo.com/1"
    )
    assert music.resolve_related_track(track) is None


def test_resolve_related_track_reports_mix_errors_and_missing_yt_dlp(monkeypatch):
    current = music.Track(
        "Song",
        "https://cdn.test/a",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    _fake_yt_dlp(monkeypatch, RuntimeError("ERROR: Mix unavailable"))
    with pytest.raises(music.MusicError, match="related tracks: Mix unavailable"):
        music.resolve_related_track(current)

    monkeypatch.setitem(sys.modules, "yt_dlp", None)
    with pytest.raises(music.MusicError, match="yt-dlp"):
        music.resolve_related_track(current)


def test_is_safe_media_url_checks_scheme_and_private_hosts():
    assert music.is_safe_media_url("https://example.com/watch?v=1")
    assert not music.is_safe_media_url("file:///etc/passwd")
    assert not music.is_safe_media_url("http://10.0.0.5/stream")
    assert not music.is_safe_media_url("http://[::1]/stream")
    assert not music.is_safe_media_url("http://sub.localhost/stream")


def test_state_loops_the_current_track_and_queue():
    first = _track("First")
    second = _track("Second")
    state = music.GuildMusicState()
    state.enqueue([first, second])
    assert state.next_track() is first
    state.set_loop("track")
    assert state.next_track() is first
    state.set_loop("queue")
    assert state.next_track() is second
    assert state.queue == [first]
    assert state.next_track() is first
    assert state.queue == [second]
    assert state.next_track() is second
    assert state.queue == [first]
    state.set_loop("off")
    assert state.next_track() is first
    assert state.queue == []
    assert state.next_track() is None


def test_manual_skip_ignores_repeat_modes():
    first = _track("First")
    second = _track("Second")
    state = music.GuildMusicState(queue=[first, second])
    assert state.next_track() is first
    state.set_loop("track")
    assert state.next_track(manual=True) is second
    assert state.next_track(manual=True) is None


def test_state_volume_remove_shuffle_and_elapsed():
    tracks = [_track("A"), _track("B"), _track("C")]
    state = music.GuildMusicState(queue=list(tracks))
    assert state.set_volume(150) == 150
    assert state.volume_percent() == 150
    with pytest.raises(music.MusicError):
        state.set_volume(201)
    with pytest.raises(music.MusicError):
        state.set_volume(True)  # type: ignore[arg-type]
    removed = state.remove(2)
    assert removed.title == "B"
    with pytest.raises(music.MusicError):
        state.remove(5)
    with pytest.raises(music.MusicError):
        state.set_loop("forever")
    assert state.shuffle() == 2
    assert {track.title for track in state.queue} == {"A", "C"}
    state.mark_started(10, now=100.0)
    assert state.elapsed(now=105.0) == 15
    state.mark_paused(now=106.0)
    assert state.elapsed(now=120.0) == 16
    state.mark_resumed(now=130.0)
    assert state.elapsed(now=131.0) == 17


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("0", 0),
        ("90", 90),
        ("0:30", 30),
        ("01:30", 90),
        ("1:45", 105),
        ("1:45:03", 6303),
        (" 1:05 ", 65),
    ],
)
def test_parse_timestamp_accepts_seconds_and_clock_formats(text, seconds):
    assert music.parse_timestamp(text) == seconds


@pytest.mark.parametrize(
    "text",
    ["", "   ", "abc", "-1", "1:60", "1:-5", "1:2:60", "1:2:3:4", ":30", "1:"],
)
def test_parse_timestamp_rejects_invalid_formats(text):
    with pytest.raises(music.MusicError, match="Use seconds or mm:ss"):
        music.parse_timestamp(text)


def test_formatting_sanitizes_mentions_and_shows_progress():
    assert music.format_timestamp(None) == "--:--"
    assert music.format_timestamp(65) == "1:05"
    assert music.format_timestamp(3661) == "1:01:01"
    track = music.Track(
        title="@everyone <@123> Song",
        stream_url="https://cdn.test/a",
        webpage_url="https://example.test/a",
        duration=200,
        requester="@here Tester",
    )
    state = music.GuildMusicState(queue=[track], volume=1.5, loop="queue")
    state.next_track()
    rendered = music.render_nowplaying(state, elapsed=65)
    assert "@everyone" not in rendered
    assert "@here" not in rendered
    assert "<@123>" not in rendered
    assert "1:05 / 3:20" in rendered
    assert "Loop: `queue`" in rendered
    assert "Volume: `150%`" in rendered
    queue_text = music.render_queue(state)
    assert "Now playing" in queue_text
    assert "The queue is empty." in music.render_queue(music.GuildMusicState())


def test_is_playlist_url_detects_playlists_only():
    assert music.is_playlist_url("https://www.youtube.com/playlist?list=PL123")
    assert music.is_playlist_url(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ"
    )
    assert music.is_playlist_url("https://soundcloud.com/user/sets/mix")
    assert not music.is_playlist_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert not music.is_playlist_url("https://youtu.be/dQw4w9WgXcQ")
    assert not music.is_playlist_url("some song name")
    assert not music.is_playlist_url("ftp://example.test/playlist?list=1")


def test_resolve_playlist_returns_lazy_tracks_without_stream_urls(monkeypatch):
    entries = [
        {
            "id": "dQw4w9WgXcQ",
            "title": "First",
            "duration": 213,
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        },
        {"id": "djV11Xbc914", "title": "Second", "duration": "245.5"},
        {"title": "Broken"},
        {"id": "OMOGaugKpzs", "title": "Third"},
    ]
    calls = _fake_yt_dlp(monkeypatch, {"_type": "playlist", "entries": entries})

    tracks = music.resolve_playlist(
        "https://www.youtube.com/playlist?list=PL123", "Bob", 2
    )

    assert [track.title for track in tracks] == ["First", "Second"]
    assert all(track.stream_url == "" for track in tracks)
    assert tracks[0].webpage_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert tracks[1].webpage_url == "https://www.youtube.com/watch?v=djV11Xbc914"
    assert tracks[0].duration == 213 and tracks[1].duration == 245
    assert all(track.requester == "Bob" for track in tracks)
    assert calls[0]["options"]["extract_flat"] is True
    assert calls[0]["options"]["playlistend"] == 2
    assert calls[0]["options"]["skip_download"] is True


def test_resolve_tracks_limits_concurrent_extractions(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    lock = threading.Lock()
    active = 0
    peak = 0

    class SlowYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "SlowYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.1)
            with lock:
                active -= 1
            return {"title": target, "url": "https://cdn.test/1"}

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = SlowYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda i: music.resolve_tracks(f"song {i}"), range(6)))
    assert all(len(tracks) == 1 for tracks in results)
    assert 1 < peak <= music.MAX_CONCURRENT_EXTRACTIONS


def test_resolve_playlist_falls_back_when_a_single_item_is_returned(monkeypatch):
    _fake_yt_dlp(monkeypatch, {"title": "Single", "url": "https://cdn.test/1"})
    tracks = music.resolve_playlist(
        "https://www.youtube.com/playlist?list=PL123", "Bob", 2
    )
    assert len(tracks) == 1
    assert tracks[0].stream_url == "https://cdn.test/1"


def test_resolve_track_stream_caches_and_reuses_the_resolved_url(monkeypatch):
    music.clear_stream_cache()
    calls: list[str] = []
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Bob",
    )

    def resolve_tracks(query: str, requester: str = "", limit: int = 1):
        calls.append(query)
        return [
            music.Track(
                "First",
                "https://cdn.test/fresh",
                webpage_url=stub.webpage_url,
                requester=requester,
            )
        ]

    monkeypatch.setattr(music, "resolve_tracks", resolve_tracks)
    monkeypatch.setattr(
        music, "probe_stream_url", lambda url, **k: music.ProbeResult.PLAYABLE
    )
    try:
        first = music.resolve_track_stream(stub)
        second = music.resolve_track_stream(
            music.Track("First", "", webpage_url=stub.webpage_url, requester="Alice")
        )
    finally:
        music.clear_stream_cache()
    assert first.stream_url == "https://cdn.test/fresh"
    assert second.stream_url == "https://cdn.test/fresh"
    assert second.requester == "Alice"
    assert calls == ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"]


def test_resolve_track_stream_single_flights_concurrent_requests(monkeypatch):
    import threading

    music.clear_stream_cache()
    started = threading.Event()
    release = threading.Event()
    calls: list[str] = []
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Bob",
    )

    def resolve_tracks(query: str, requester: str = "", limit: int = 1):
        calls.append(query)
        started.set()
        assert release.wait(timeout=5)
        return [
            music.Track(
                "First",
                "https://cdn.test/fresh",
                webpage_url=stub.webpage_url,
                requester=requester,
            )
        ]

    monkeypatch.setattr(music, "resolve_tracks", resolve_tracks)
    monkeypatch.setattr(
        music, "probe_stream_url", lambda url, **k: music.ProbeResult.PLAYABLE
    )
    results: list[music.Track] = []
    first = threading.Thread(
        target=lambda: results.append(music.resolve_track_stream(stub))
    )
    second = threading.Thread(
        target=lambda: results.append(music.resolve_track_stream(stub))
    )
    try:
        first.start()
        assert started.wait(timeout=5)
        second.start()
        release.set()
        first.join(timeout=5)
        second.join(timeout=5)
    finally:
        release.set()
        music.clear_stream_cache()
    assert len(results) == 2
    assert all(result.stream_url == "https://cdn.test/fresh" for result in results)
    assert calls == ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"]


def test_resolve_track_stream_falls_back_to_title_and_skips_other_videos(monkeypatch):
    music.clear_stream_cache()
    calls: list[str] = []
    stub = music.Track(
        "First Song",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Bob",
    )

    def resolve_tracks(query: str, requester: str = "", limit: int = 1):
        calls.append(query)
        if query.startswith("http"):
            raise music.MusicError("ERROR: bot check")
        return [
            music.Track(
                "Wrong Video",
                "https://cdn.test/wrong",
                webpage_url="https://www.youtube.com/watch?v=other123456",
            )
        ]

    monkeypatch.setattr(music, "resolve_tracks", resolve_tracks)
    monkeypatch.setattr(
        music, "probe_stream_url", lambda url, **k: music.ProbeResult.PLAYABLE
    )
    try:
        with pytest.raises(music.MusicError, match="playable stream"):
            music.resolve_track_stream(stub)
    finally:
        music.clear_stream_cache()
    assert calls[:2] == [
        stub.webpage_url,
        "First Song",
    ]

    ready = music.Track("Ready", "https://cdn.test/ready", "https://cdn.test/ready")
    assert music.resolve_track_stream(ready) is ready


def test_resolve_track_stream_retries_when_the_stream_probe_fails(monkeypatch):
    music.clear_stream_cache()
    attempts = 0
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Bob",
    )

    def resolve_tracks(query: str, requester: str = "", limit: int = 1):
        nonlocal attempts
        attempts += 1
        return [
            music.Track(
                "First",
                f"https://cdn.test/stream-{attempts}",
                webpage_url=stub.webpage_url,
                requester=requester,
                user_agent="Browser/1.0",
            )
        ]

    probes: list[tuple[str, str]] = []

    def playable(url: str, **kwargs: Any) -> music.ProbeResult:
        probes.append((url, kwargs.get("user_agent", "")))
        if url.endswith("stream-2"):
            return music.ProbeResult.PLAYABLE
        return music.ProbeResult.REJECTED

    monkeypatch.setattr(music, "resolve_tracks", resolve_tracks)
    monkeypatch.setattr(music, "probe_stream_url", playable)
    try:
        track = music.resolve_track_stream(stub)
    finally:
        music.clear_stream_cache()
    assert track.stream_url == "https://cdn.test/stream-2"
    assert track.user_agent == "Browser/1.0"
    assert attempts == 2
    assert probes == [
        ("https://cdn.test/stream-1", "Browser/1.0"),
        ("https://cdn.test/stream-2", "Browser/1.0"),
    ]


def test_state_enqueue_advances_queue_generation_without_playback_generation():
    state = music.GuildMusicState()
    first = _track("First")
    before = state.queue_generation
    state.enqueue([first])
    assert state.queue_generation == before + 1
    assert state.generation == 0
    state.next_track()
    assert state.queue_generation == before + 2
    assert state.generation == 0


def test_lookup_track_stream_skips_a_rejected_candidate(monkeypatch):
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Bob",
    )
    bad = music.Track(
        "First, alternate",
        "https://cdn.test/bad",
        webpage_url=stub.webpage_url,
    )
    good = music.Track(
        "First",
        "https://cdn.test/good",
        webpage_url=stub.webpage_url,
    )
    probes: list[str] = []

    monkeypatch.setattr(
        music, "resolve_tracks", lambda query, requester="", limit=1: [bad, good]
    )

    def probe(url: str, **kwargs: Any) -> music.ProbeResult:
        probes.append(url)
        if url == bad.stream_url:
            return music.ProbeResult.REJECTED
        return music.ProbeResult.PLAYABLE

    monkeypatch.setattr(music, "probe_stream_url", probe)
    result = music._lookup_track_stream(stub)

    assert result.stream_url == "https://cdn.test/good"
    assert result.requester == "Bob"
    assert probes == ["https://cdn.test/bad", "https://cdn.test/good"]


def test_lookup_track_stream_continues_after_an_inconclusive_candidate(monkeypatch):
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    slow = music.Track(
        "First",
        "https://cdn.test/slow",
        webpage_url=stub.webpage_url,
    )
    good = music.Track(
        "First",
        "https://cdn.test/good",
        webpage_url=stub.webpage_url,
    )
    probes: list[str] = []

    monkeypatch.setattr(
        music, "resolve_tracks", lambda query, requester="", limit=1: [slow, good]
    )

    def probe(url: str, **kwargs: Any) -> music.ProbeResult:
        probes.append(url)
        if url == slow.stream_url:
            return music.ProbeResult.INCONCLUSIVE
        return music.ProbeResult.PLAYABLE

    monkeypatch.setattr(music, "probe_stream_url", probe)
    result = music._lookup_track_stream(stub)

    assert result is good
    assert probes[:2] == ["https://cdn.test/slow", "https://cdn.test/good"]


def test_lookup_track_stream_returns_an_inconclusive_candidate_as_fallback(
    monkeypatch,
):
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        requester="Bob",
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

    assert result.stream_url == "https://cdn.test/slow"
    assert result.requester == "Bob"


def test_lookup_track_stream_stops_at_the_deadline(monkeypatch):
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
    calls: list[str] = []
    monkeypatch.setattr(
        music, "resolve_tracks", lambda query, requester="", limit=1: [candidate]
    )

    def probe(url: str, **kwargs: Any) -> music.ProbeResult:
        calls.append(url)
        time.sleep(0.03)
        return music.ProbeResult.INCONCLUSIVE

    monkeypatch.setattr(music, "probe_stream_url", probe)
    deadline = time.monotonic() + 0.04
    with pytest.raises(music.MusicError, match="Timed out"):
        music._lookup_track_stream(stub, deadline=deadline)
    assert 1 <= len(calls) <= 2


def test_resolve_track_stream_caches_a_short_failure(monkeypatch):
    music.clear_stream_cache()
    calls: list[str] = []
    stub = music.Track(
        "First",
        "",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )

    def resolve_tracks(query: str, requester: str = "", limit: int = 1):
        calls.append(query)
        raise music.MusicError("missing")

    monkeypatch.setattr(music, "resolve_tracks", resolve_tracks)
    try:
        with pytest.raises(music.MusicError):
            music.resolve_track_stream(stub)
        first_calls = len(calls)
        with pytest.raises(music.MusicError):
            music.resolve_track_stream(stub)
        assert len(calls) == first_calls
    finally:
        music.clear_stream_cache()


def test_resolve_related_track_uses_unverified_fallback_when_deadline_expires(
    monkeypatch,
):
    probes: list[str] = []
    now = [100.0]
    monkeypatch.setattr(music, "time", types.SimpleNamespace(monotonic=lambda: now[0]))

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            if "list=RD" in target:
                return {
                    "entries": [
                        {
                            "id": "next1234567",
                            "url": "https://www.youtube.com/watch?v=next1234567",
                        },
                        {
                            "id": "other123456",
                            "url": "https://www.youtube.com/watch?v=other123456",
                            "title": "Other Song",
                        },
                    ]
                }
            if target == "https://www.youtube.com/watch?v=next1234567":
                return {
                    "title": "Related Song",
                    "url": "https://cdn.test/slow",
                    "webpage_url": target,
                    "duration": 100,
                }
            raise AssertionError("candidate should not be resolved after the deadline")

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)

    def slow_probe(url: str, **kwargs: Any) -> music.ProbeResult:
        probes.append(url)
        now[0] = 120.0
        return music.ProbeResult.INCONCLUSIVE

    monkeypatch.setattr(music, "probe_stream_url", slow_probe)
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=current1234",
    )

    related = music.resolve_related_track(current, deadline=110.0)

    assert probes == ["https://cdn.test/slow"]
    assert related is not None
    assert related.stream_url == "https://cdn.test/slow"


def test_resolve_related_track_skips_rejected_stream_when_deadline_expires(
    monkeypatch,
):
    probes: list[str] = []
    now = [100.0]
    monkeypatch.setattr(music, "time", types.SimpleNamespace(monotonic=lambda: now[0]))

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            if "list=RD" in target:
                return {
                    "entries": [
                        {
                            "id": "next1234567",
                            "url": "https://www.youtube.com/watch?v=next1234567",
                            "title": "Blocked Song",
                        },
                        {
                            "id": "other123456",
                            "url": "https://www.youtube.com/watch?v=other123456",
                            "title": "Other Song",
                        },
                    ]
                }
            if target == "https://www.youtube.com/watch?v=next1234567":
                return {
                    "title": "Blocked Song",
                    "url": "https://cdn.test/bad",
                    "webpage_url": target,
                    "duration": 100,
                }
            raise AssertionError("candidate should not be resolved after the deadline")

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)

    def rejected_probe(url: str, **kwargs: Any) -> music.ProbeResult:
        probes.append(url)
        now[0] = 120.0
        return music.ProbeResult.REJECTED

    monkeypatch.setattr(music, "probe_stream_url", rejected_probe)
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=current1234",
    )

    assert music.resolve_related_track(current, deadline=110.0) is None
    assert probes == ["https://cdn.test/bad"]


def test_resolve_related_track_returns_none_when_deadline_expires_before_lookup(
    monkeypatch,
):
    class FakeYoutubeDL:
        def __init__(self, options: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def extract_info(self, target: str, download: bool = False) -> Any:
            if "list=RD" in target:
                return {
                    "entries": [
                        {
                            "id": "next1234567",
                            "url": "https://www.youtube.com/watch?v=next1234567",
                            "title": "Related Song",
                        }
                    ]
                }
            raise AssertionError("candidate should not be resolved after the deadline")

    module = types.ModuleType("yt_dlp")
    module.YoutubeDL = FakeYoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", module)
    current = music.Track(
        "Current Song",
        "https://cdn.test/current",
        webpage_url="https://www.youtube.com/watch?v=current1234",
    )

    assert music.resolve_related_track(current, deadline=time.monotonic() - 1.0) is None
