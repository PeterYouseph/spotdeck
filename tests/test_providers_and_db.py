"""Comprehensive tests for multi-provider DB linking, all 6 new providers, Web Speaker Range/YouTube, and adaptive TUI UX."""

from __future__ import annotations

import sqlite3
import time
import wave
from pathlib import Path

import httpx
import pytest
from textual.widgets import Button, Input, Select, Static

from spotdeck.cli import build_parser
from spotdeck.config import AppConfig, load_config, save_config
from spotdeck.db import HistoryDB, PlayRecord
from spotdeck.providers import (
    InternetArchiveClient,
    JellyfinClient,
    LocalMusicClient,
    RadioBrowserClient,
    SubsonicClient,
    YouTubeClient,
    authenticate_jellyfin,
)
from spotdeck.spotify import DemoSpotifyClient
from spotdeck.tui import SpotDeckApp
from spotdeck.webplayer import WebPlayerServer
from spotdeck.wrapped_export import render_wrapped_html


def test_db_legacy_migration_provider_filter_and_canonical_track_linking(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_history.db"
    # Create a legacy pre-provider schema (without `provider` column)
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE plays (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_id TEXT NOT NULL,
            track_uri TEXT NOT NULL,
            track_name TEXT NOT NULL,
            artist_name TEXT NOT NULL,
            album_name TEXT NOT NULL DEFAULT '',
            duration_ms INTEGER NOT NULL DEFAULT 0,
            played_ms INTEGER NOT NULL DEFAULT 0,
            skipped INTEGER NOT NULL DEFAULT 0,
            device_name TEXT NOT NULL DEFAULT '',
            context_uri TEXT NOT NULL DEFAULT '',
            started_at REAL NOT NULL,
            ended_at REAL NOT NULL
        );
        """
    )
    now = time.time()
    conn.execute(
        """
        INSERT INTO plays (
            track_id, track_uri, track_name, artist_name, album_name,
            duration_ms, played_ms, skipped, device_name, context_uri, started_at, ended_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ("sp_1", "spotify:track:sp_1", "Midnight City", "M83", "Hurry Up", 240_000, 240_000, 0, "Web Speaker", "", now - 300, now - 60),
    )
    conn.commit()
    conn.close()

    # Opening with HistoryDB migrates & backfills `provider='spotify'`
    db = HistoryDB(db_path)
    # Record same song from Local Music and Audius -> canonical track linking!
    db.record_play(
        PlayRecord(
            track_id="loc_abc",
            track_uri="local:track:loc_abc",
            track_name="Midnight City",
            artist_name="M83",
            album_name="Local FLAC",
            duration_ms=240_000,
            played_ms=240_000,
            skipped=False,
            device_name="Local Music Web Speaker",
            context_uri="local:playlist:all",
            started_at=now - 120,
            ended_at=now - 20,
        )
    )
    db.record_play(
        PlayRecord(
            track_id="au_99",
            track_uri="audius:track:au_99",
            track_name="Warehouse Dub",
            artist_name="Signals",
            album_name="Electronic",
            duration_ms=180_000,
            played_ms=180_000,
            skipped=False,
            device_name="Audius Web Speaker",
            context_uri="audius:playlist:trending",
            started_at=now - 60,
            ended_at=now,
        )
    )

    all_stats = db.get_stats(days=7)
    assert all_stats.total_plays == 3
    # Midnight City on Spotify + Local links into 1 canonical track (unique_tracks = 2, not 3!)
    assert all_stats.unique_tracks == 2
    assert all_stats.top_tracks[0][0] == "Midnight City"
    assert all_stats.top_tracks[0][2] == 2  # combined 2 plays across Spotify + Local!

    breakdown_map = {p: cnt for p, cnt, _ in all_stats.provider_breakdown}
    assert breakdown_map == {"spotify": 1, "local": 1, "audius": 1}

    local_only = db.get_stats(days=7, provider="local")
    assert local_only.total_plays == 1
    assert local_only.provider_filter == "local"
    assert local_only.recent_plays[0]["provider"] == "local"

    html_out = render_wrapped_html(all_stats)
    assert "Music Services Breakdown" in html_out
    assert "Spotify" in html_out
    assert "Local" in html_out
    assert "Audius" in html_out


def test_radio_browser_client_live_stream_and_search(tmp_path: Path) -> None:
    srv = WebPlayerServer(port=0, demo_mode=False)
    srv.start(open_browser=False)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "stationuuid": "st_uuid_1",
                    "name": "SomaFM Groove Salad",
                    "countrycode": "US",
                    "tags": "ambient,chill",
                    "bitrate": 128,
                    "codec": "MP3",
                    "url_resolved": "https://ice.somafm.com/groovesalad",
                    "homepage": "https://somafm.com/groovesalad",
                }
            ],
        )

    try:
        client = RadioBrowserClient(library_path=tmp_path / "radio.json", web_player=srv)
        client._http = httpx.Client(transport=httpx.MockTransport(handler))
        tracks = client.search_tracks("ambient", limit=5)
        assert len(tracks) == 1
        assert tracks[0].name == "SomaFM Groove Salad"
        assert tracks[0].uri == "radio:station:st_uuid_1"

        client.play(uris=[tracks[0].uri])
        pb = client.get_playback()
        assert pb is not None and pb.track is not None and pb.is_playing is True
        # Seek on live stream is a safe no-op
        client.seek(30_000)
        assert client.get_playback() is not None and client.get_playback().progress_ms == 0  # type: ignore[union-attr]
        client.close()
    finally:
        srv.stop()


def test_local_music_client_scans_files_and_streams_with_http_range(tmp_path: Path) -> None:
    music_dir = tmp_path / "Music" / "Synth Album"
    music_dir.mkdir(parents=True)
    wav_file = music_dir / "01 - Neon Artist - Night Drive.wav"
    with wave.open(str(wav_file), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * 8000)  # 1 second of silence

    srv = WebPlayerServer(port=0, demo_mode=False)
    srv.start(open_browser=False)
    try:
        client = LocalMusicClient(
            music_dirs=[str(tmp_path / "Music")],
            library_path=tmp_path / "local.json",
            web_player=srv,
        )
        tracks = client.search_tracks("night")
        assert len(tracks) == 1
        assert tracks[0].name == "Night Drive"
        assert tracks[0].artists == ["Neon Artist"]
        assert tracks[0].album == "Synth Album"
        assert tracks[0].duration_ms == 1000

        client.play(uris=[tracks[0].uri])
        headers = {"X-SpotDeck-Nonce": srv.session_nonce}
        cmds = httpx.get(f"{srv.url}api/commands", headers=headers, timeout=5.0).json()["commands"]
        assert cmds[0]["action"] == "audio_play"
        local_url = cmds[0]["value"]["url"]
        assert "/api/local/file?" in local_url

        # Reject without nonce
        bad_url = local_url.split("&nonce=")[0]
        assert httpx.get(bad_url, timeout=5.0).status_code == 403

        # HTTP Range request returns 206 Partial Content
        r = httpx.get(local_url, headers={"Range": "bytes=0-15"}, timeout=5.0)
        assert r.status_code == 206
        assert len(r.content) == 16
        assert r.headers.get("Accept-Ranges") == "bytes"
        client.close()
    finally:
        srv.stop()


def test_internet_archive_client_search_and_mp3_resolution(tmp_path: Path) -> None:
    srv = WebPlayerServer(port=0, demo_mode=False)
    srv.start(open_browser=False)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/advancedsearch.php":
            return httpx.Response(
                200,
                json={
                    "response": {
                        "docs": [
                            {
                                "identifier": "live_set_2026",
                                "title": "Berlin Live Set 2026",
                                "creator": "Open DJ",
                                "year": "2026",
                                "collection": ["netlabels"],
                            }
                        ]
                    }
                },
            )
        if request.url.path == "/metadata/live_set_2026":
            return httpx.Response(
                200,
                json={
                    "metadata": {"title": "Berlin Live Set 2026", "creator": "Open DJ"},
                    "files": [
                        {"name": "01_intro.mp3", "title": "Intro", "length": "03:30"},
                        {"name": "02_peak.mp3", "title": "Peak Hour", "length": "240"},
                    ],
                },
            )
        return httpx.Response(404)

    try:
        client = InternetArchiveClient(library_path=tmp_path / "arc.json", web_player=srv)
        client._http = httpx.Client(base_url="https://archive.org", transport=httpx.MockTransport(handler))
        tracks = client.search_tracks("berlin", limit=5)
        assert len(tracks) == 1
        assert tracks[0].id == "live_set_2026"

        client.play(uris=[tracks[0].uri])
        headers = {"X-SpotDeck-Nonce": srv.session_nonce}
        cmds = httpx.get(f"{srv.url}api/commands", headers=headers, timeout=5.0).json()["commands"]
        assert cmds[0]["value"]["url"] == "https://archive.org/download/live_set_2026/01_intro.mp3"
        # Remaining file in the archive item was auto-queued!
        assert [t.name for t in client.get_queue()] == ["Peak Hour"]
        client.close()
    finally:
        srv.stop()


def test_youtube_subsonic_and_jellyfin_clients(tmp_path: Path, monkeypatch) -> None:
    srv = WebPlayerServer(port=0, demo_mode=False)
    srv.start(open_browser=False)
    headers = {"X-SpotDeck-Nonce": srv.session_nonce}

    try:
        # 1. YouTube Data API v3 + Web Speaker Official IFrame bridge
        def yt_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/youtube/v3/search":
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": {"videoId": "vid_abc"},
                                "snippet": {
                                    "title": "Synthwave Mix &amp; Chill",
                                    "channelTitle": "RetroFM",
                                    "channelId": "UC_1",
                                    "publishedAt": "2026-01-15T00:00:00Z",
                                },
                            },
                            {
                                "id": {"videoId": "vid_def"},
                                "snippet": {"title": "Next Set", "channelTitle": "RetroFM"},
                            },
                        ]
                    },
                )
            if request.url.path == "/youtube/v3/videos":
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {"id": "vid_abc", "contentDetails": {"duration": "PT3M25S"}},
                            {"id": "vid_def", "contentDetails": {"duration": "PT4M00S"}},
                        ]
                    },
                )
            return httpx.Response(404)

        yt = YouTubeClient("yt_key_123", library_path=tmp_path / "yt.json", web_player=srv)
        yt._http = httpx.Client(
            base_url="https://www.googleapis.com/youtube/v3",
            transport=httpx.MockTransport(yt_handler),
        )
        yt_tracks = yt.search_tracks("synthwave", limit=5)
        assert yt_tracks[0].name == "Synthwave Mix & Chill"
        assert yt_tracks[0].duration_ms == 205_000
        yt.play(uris=[yt_tracks[0].uri, yt_tracks[1].uri])
        cmds = httpx.get(f"{srv.url}api/commands", headers=headers, timeout=5.0).json()["commands"]
        assert cmds[0]["action"] == "yt_play"
        assert cmds[0]["value"]["video_id"] == "vid_abc"

        # Browser reports YouTube ended -> auto-advances to vid_def
        httpx.post(
            f"{srv.url}api/yt/status",
            headers=headers,
            json={"ready": True, "video_id": "vid_abc", "playing": False, "ended": True},
            timeout=5.0,
        )
        pb_yt = yt.get_playback()
        assert pb_yt is not None and pb_yt.track is not None and pb_yt.track.id == "vid_def"
        yt.close()

        # 2. Subsonic / Navidrome REST API
        starred_songs: set[str] = set()

        def sub_handler(request: httpx.Request) -> httpx.Response:
            assert request.url.params.get("u") == "alice"
            assert request.url.params.get("t") and request.url.params.get("s")
            if request.url.path == "/rest/search3.view":
                return httpx.Response(
                    200,
                    json={
                        "subsonic-response": {
                            "status": "ok",
                            "searchResult3": {
                                "song": [
                                    {
                                        "id": "s1",
                                        "title": "Navidrome Song",
                                        "artist": "Homelab Band",
                                        "album": "Self Hosted",
                                        "albumId": "alb1",
                                        "duration": 200,
                                    }
                                ]
                            },
                        }
                    },
                )
            if request.url.path == "/rest/star.view":
                starred_songs.add(str(request.url.params.get("id") or ""))
                return httpx.Response(200, json={"subsonic-response": {"status": "ok"}})
            if request.url.path == "/rest/unstar.view":
                starred_songs.discard(str(request.url.params.get("id") or ""))
                return httpx.Response(200, json={"subsonic-response": {"status": "ok"}})
            if request.url.path == "/rest/getStarred2.view":
                return httpx.Response(
                    200,
                    json={
                        "subsonic-response": {
                            "status": "ok",
                            "starred2": {
                                "song": [{"id": sid, "title": "Navidrome Song", "artist": "Homelab Band"} for sid in starred_songs]
                            },
                        }
                    },
                )
            return httpx.Response(404)

        sub = SubsonicClient("http://navidrome.local:4533", "alice", "secret", web_player=srv)
        sub._http = httpx.Client(base_url="http://navidrome.local:4533", transport=httpx.MockTransport(sub_handler))
        sub_tracks = sub.search_tracks("navidrome")
        assert len(sub_tracks) == 1 and sub_tracks[0].duration_ms == 200_000
        sub.save_tracks(["s1"])
        assert sub.check_saved_tracks(["s1"]) == [True]
        assert "stream.view?" in sub._resolve_stream_url(sub_tracks[0])
        sub.close()

        # 3. Jellyfin REST API + login helper
        def jf_handler(request: httpx.Request) -> httpx.Response:
            assert request.headers.get("X-Emby-Token") == "jf_tok"
            if request.url.path == "/Users/u1/Items":
                return httpx.Response(
                    200,
                    json={
                        "Items": [
                            {
                                "Id": "jf_item_1",
                                "Name": "Jellyfin Lossless",
                                "Artists": ["NAS Band"],
                                "Album": "Flac Vault",
                                "AlbumId": "jf_alb_1",
                                "RunTimeTicks": 1_800_000_000,
                                "UserData": {"IsFavorite": True},
                            }
                        ]
                    },
                )
            if request.url.path.startswith("/Users/u1/FavoriteItems/"):
                return httpx.Response(200, json={})
            return httpx.Response(404)

        jf = JellyfinClient("http://jellyfin.local:8096", "jf_tok", "u1", web_player=srv)
        jf._http = httpx.Client(base_url="http://jellyfin.local:8096", transport=httpx.MockTransport(jf_handler))
        jf_tracks = jf.search_tracks("lossless")
        assert len(jf_tracks) == 1 and jf_tracks[0].duration_ms == 180_000
        assert "/Audio/jf_item_1/stream?" in jf._resolve_stream_url(jf_tracks[0])
        jf.save_tracks(["jf_item_1"])
        jf.close()

        monkeypatch.setattr(
            "spotdeck.providers.jellyfin.httpx.post",
            lambda *a, **kw: httpx.Response(200, json={"AccessToken": "tok_9", "User": {"Id": "uid_9"}}),
        )
        assert authenticate_jellyfin("http://jf.local:8096", "bob", "pw") == ("tok_9", "uid_9")
    finally:
        srv.stop()


@pytest.mark.asyncio
async def test_tui_adaptive_ux_across_services_and_wrapped_provider_filter(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))

    cfg = AppConfig(poll_interval_seconds=60.0)
    db = HistoryDB(cfg.db_path)
    sp = DemoSpotifyClient()

    app = SpotDeckApp(
        client=sp,
        config=cfg,
        db=db,
        demo_mode=True,
        open_web_speaker_browser=False,
    )
    async with app.run_test(size=(124, 42)) as pilot:
        await pilot.pause()

        # Switch to Radio Browser -> adaptive live-stream UX!
        await app._switch_provider("radio")
        await pilot.pause(0.2)
        assert app._active_provider == "radio"
        assert "LIVE" in str(app.query_one("#time-label", Static).render())
        assert app.query_one("#btn-radio", Button).disabled is True
        assert str(app.query_one("#btn-album", Button).label) == "Tag"
        assert "40k+ live stations" in app.query_one("#search-input", Input).placeholder

        # Seek on live radio reports clean adaptive message instead of failing
        await pilot.press("]")
        await pilot.pause()
        assert "live radio" in str(app.query_one("#status-strip", Static).render()).lower()

        # Switch to Local Music -> adapts placeholder, album button & playlists title
        await app._switch_provider("local")
        await pilot.pause(0.2)
        assert app.query_one("#btn-radio", Button).disabled is False
        assert str(app.query_one("#btn-album", Button).label) == "Album"
        assert "LOCAL FOLDERS" in str(app.query_one("#playlists-panel-title", Static).render())

        # Switch to YouTube -> adapts album button to Channel
        await app._switch_provider("youtube")
        await pilot.pause(0.2)
        assert str(app.query_one("#btn-album", Button).label) == "Channel"

        # Switch to Tab 3 Wrapped and filter by provider via #stats-provider-select
        await pilot.press("3")
        await pilot.pause()
        sel = app.query_one("#stats-provider-select", Select)
        sel.value = "spotify"
        await pilot.pause()
        assert "Spotify" in str(app.query_one("#stats-summary", Static).render())


def test_config_and_cli_all_eight_providers(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg = AppConfig(active_provider="subsonic")
    cfg.local.music_dirs = ["~/Music", "/mnt/d/FLAC"]
    cfg.youtube.api_key = "yt_k"
    cfg.subsonic.server_url = "http://127.0.0.1:4533"
    cfg.subsonic.username = "u"
    cfg.subsonic.password = "p"
    cfg.jellyfin.server_url = "http://127.0.0.1:8096"
    cfg.jellyfin.api_key = "jf_k"
    save_config(cfg, path=cfg_path)

    reloaded = load_config(path=cfg_path)
    assert reloaded.active_provider == "subsonic"
    assert reloaded.local.music_dirs == ["~/Music", "/mnt/d/FLAC"]
    assert reloaded.youtube.api_key == "yt_k"
    assert reloaded.subsonic.server_url == "http://127.0.0.1:4533"
    assert reloaded.jellyfin.api_key == "jf_k"

    parser = build_parser()
    for prov in ("spotify", "audius", "radio", "local", "youtube", "archive", "subsonic", "jellyfin"):
        parsed = parser.parse_args(["--provider", prov, "--demo"])
        assert parsed.provider == prov

    st_args = parser.parse_args(["stats", "--provider", "local"])
    assert st_args.provider == "local"


def test_mpv_player_cross_platform_unix_and_windows_named_pipe_ipc(monkeypatch) -> None:
    import io
    import json
    import socket
    import tempfile
    import threading

    from spotdeck.mpv_player import MpvPlayer

    # 1. POSIX Unix socket IPC round-trip (keep path short for macOS 104-byte AF_UNIX limit)
    received_cmds: list[list[object]] = []

    class _FakeProc:
        def poll(self):
            return None

    with tempfile.TemporaryDirectory(
        dir="/tmp" if Path("/tmp").is_dir() else None,
        prefix="sd_",
    ) as sock_dir:
        sock_path = Path(sock_dir) / "mpv.sock"
        srv_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv_sock.bind(str(sock_path))
        srv_sock.listen(5)

        def fake_mpv_server() -> None:
            for _ in range(2):
                conn, _ = srv_sock.accept()
                with conn:
                    data = conn.recv(4096)
                    req = json.loads(data.decode("utf-8").strip())
                    received_cmds.append(req["command"])
                    resp = {"error": "success", "data": 42.5 if req["command"][0] == "get_property" else None}
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))

        t = threading.Thread(target=fake_mpv_server, daemon=True)
        t.start()

        mpv = MpvPlayer()
        mpv._is_windows = False
        mpv._ipc_path = sock_path
        mpv._proc = _FakeProc()  # type: ignore[assignment]
        try:
            assert mpv._ipc_command("get_property", "time-pos") == 42.5
            mpv.set_volume(55)
            t.join(timeout=2.0)
            assert received_cmds[0] == ["get_property", "time-pos"]
            assert received_cmds[1] == ["set_property", "volume", 55]
        finally:
            srv_sock.close()

    # 2. Windows Named Pipe IPC path & payload formatting
    win_mpv = MpvPlayer()
    win_mpv._is_windows = True
    win_mpv._proc = _FakeProc()  # type: ignore[assignment]
    assert win_mpv.ipc_target.startswith(r"\\.\pipe\spotdeck-mpv-")

    written_pipe: list[bytes] = []

    class _FakePipe(io.BytesIO):
        def __init__(self) -> None:
            super().__init__(b'{"error":"success","data":72}\n')

        def write(self, b) -> int:
            written_pipe.append(bytes(b))
            return len(b)

    monkeypatch.setattr("builtins.open", lambda *_a, **_kw: _FakePipe())
    assert win_mpv._ipc_command("get_property", "volume") == 72
    assert b'"get_property"' in written_pipe[0]
