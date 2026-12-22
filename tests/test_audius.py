"""Tests for Audius open REST API client, local library, Web Speaker MP3 bridge, CLI, and TUI switcher."""

from pathlib import Path

import httpx
import pytest
from textual.widgets import Select, Static

from spotdeck.audius import TRENDING_PLAYLIST_ID, AudiusClient
from spotdeck.cli import build_parser
from spotdeck.cli import main as cli_main
from spotdeck.config import AppConfig, load_config, save_config
from spotdeck.db import HistoryDB
from spotdeck.spotify import DemoSpotifyClient, SpotifyAPIError
from spotdeck.tui import SpotDeckApp
from spotdeck.webplayer import WebPlayerServer


def test_audius_config_roundtrip(tmp_path: Path, monkeypatch) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg = AppConfig(active_provider="audius")
    cfg.audius.handle = "djperes"
    cfg.audius.api_key = "free_key_123"
    cfg.audius.audio_backend = "mpv"
    saved = save_config(cfg, path=cfg_path)
    assert saved == cfg_path

    reloaded = load_config(path=cfg_path)
    assert reloaded.active_provider == "audius"
    assert reloaded.audius.handle == "djperes"
    assert reloaded.audius.api_key == "free_key_123"
    assert reloaded.audius.audio_backend == "mpv"

    monkeypatch.setenv("SPOTDECK_AUDIUS_HANDLE", "@override_artist")
    env_loaded = load_config(path=cfg_path)
    assert env_loaded.audius.handle == "override_artist"


def test_audius_client_search_trending_local_library_and_web_speaker_bridge(tmp_path: Path) -> None:
    lib_path = tmp_path / "audius_library.json"
    srv = WebPlayerServer(token_getter=None, port=0, demo_mode=False)
    srv.start(open_browser=False)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params.get("app_name") == "SpotDeck"
        if request.url.path == "/v1/tracks/search":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "tr_1",
                            "title": "Midnight Synthwave",
                            "duration": 215,
                            "genre": "Electronic",
                            "permalink": "/synthartist/midnight-synthwave",
                            "release_date": "2026-02-10T00:00:00Z",
                            "artwork": {"480x480": "https://cdn.audius.co/art/tr_1_480.jpg"},
                            "user": {"id": "u_1", "name": "Synth Artist", "handle": "synthartist"},
                        },
                        {
                            "id": "tr_2",
                            "title": "Acid Warehouse",
                            "duration": 180,
                            "genre": "Techno",
                            "permalink": "/acidcrew/acid-warehouse",
                            "user": {"id": "u_2", "name": "Acid Crew", "handle": "acidcrew"},
                        },
                    ]
                },
            )
        if request.url.path == "/v1/tracks/trending":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "tr_1",
                            "title": "Midnight Synthwave",
                            "duration": 215,
                            "genre": "Electronic",
                            "user": {"id": "u_1", "name": "Synth Artist"},
                        },
                        {
                            "id": "tr_2",
                            "title": "Acid Warehouse",
                            "duration": 180,
                            "genre": "Techno",
                            "user": {"id": "u_2", "name": "Acid Crew"},
                        },
                    ]
                },
            )
        if request.url.path == "/v1/playlists/trending":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "pl_99",
                            "playlist_name": "Top Underground",
                            "track_count": 12,
                            "user": {"name": "Curator"},
                        }
                    ]
                },
            )
        if request.url.path == "/v1/tracks/tr_1/stream":
            return httpx.Response(
                302,
                headers={"location": "https://content-node.audius.co/tracks/cid_tr_1.mp3"},
            )
        if request.url.path == "/v1/tracks/tr_2/stream":
            return httpx.Response(
                302,
                headers={"location": "https://content-node.audius.co/tracks/cid_tr_2.mp3"},
            )
        return httpx.Response(404)

    try:
        client = AudiusClient(
            library_path=lib_path,
            web_player=srv,
            audio_backend="web_speaker",
        )
        client._http = httpx.Client(
            base_url="https://api.audius.co/v1",
            transport=httpx.MockTransport(handler),
        )

        # Search + metadata mapping (seconds -> ms, permalink -> full URL, artwork)
        tracks = client.search_tracks("synth", limit=10)
        assert len(tracks) == 2
        assert tracks[0].duration_ms == 215_000
        assert tracks[0].image_url == "https://cdn.audius.co/art/tr_1_480.jpg"
        assert tracks[0].share_url == "https://audius.co/synthartist/midnight-synthwave"

        # Like/unlike persists locally without needing OAuth
        assert client.check_saved_tracks(["tr_1", "tr_2"]) == [False, False]
        client.save_tracks(["tr_1"])
        assert client.check_saved_tracks(["tr_1", "tr_2"]) == [True, False]
        assert len(client.get_saved_tracks()) == 1

        # Local playlist creation & persistence
        custom_pl = client.create_playlist("My Audius Crate")
        client.add_items_to_playlist(custom_pl.id, ["audius:track:tr_1", "audius:track:tr_2"])
        assert len(client.get_playlist_tracks(custom_pl.id)) == 2

        # Trending playlist + local playlist + trending discovery playlists
        pls = client.get_user_playlists()
        pl_names = [p.name for p in pls]
        assert "Audius Trending Now" in pl_names
        assert "My Audius Crate" in pl_names
        assert "Top Underground" in pl_names

        # Play Audius Trending -> dispatches direct MP3 URL to Web Speaker & queues next track
        client.play(context_uri=TRENDING_PLAYLIST_ID)
        pb = client.get_playback()
        assert pb is not None and pb.track is not None
        assert pb.track.id == "tr_1"
        assert [t.id for t in client.get_queue()] == ["tr_2"]

        headers = {"X-SpotDeck-Nonce": srv.session_nonce}
        cmds = httpx.get(f"{srv.url}api/commands", headers=headers, timeout=5.0).json()["commands"]
        assert cmds[0]["action"] == "audio_play"
        assert cmds[0]["value"]["url"] == "https://content-node.audius.co/tracks/cid_tr_1.mp3"

        # Browser reports track ended -> auto-advances to tr_2
        hb = httpx.post(
            f"{srv.url}api/audio/status",
            headers=headers,
            json={
                "ready": True,
                "track_id": "tr_1",
                "playing": False,
                "position_ms": 215_000,
                "duration_ms": 215_000,
                "volume_percent": 60,
                "ended": True,
            },
            timeout=5.0,
        )
        assert hb.status_code == 200
        pb_next = client.get_playback()
        assert pb_next is not None and pb_next.track is not None
        assert pb_next.track.id == "tr_2"

        # Reload local library on a fresh client -> likes & local playlists persisted!
        client2 = AudiusClient(library_path=lib_path)
        assert client2.check_saved_tracks(["tr_1"]) == [True]
        assert len(client2.get_playlist_tracks(custom_pl.id)) == 2
        client2.close()

        # Switching to missing mpv binary raises clear 503
        client._mpv.binary = "nonexistent-mpv-binary-xyz"
        with pytest.raises(SpotifyAPIError) as exc_info:
            client.transfer_playback("audius_mpv", play=True)
        assert exc_info.value.status_code == 503
        client.close()
    finally:
        srv.stop()


@pytest.mark.asyncio
async def test_tui_live_provider_switcher_between_spotify_and_audius(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))

    cfg = AppConfig(poll_interval_seconds=60.0)
    db = HistoryDB(cfg.db_path)
    sp_client = DemoSpotifyClient()

    app = SpotDeckApp(
        client=sp_client,
        config=cfg,
        db=db,
        demo_mode=True,
        open_web_speaker_browser=False,
    )
    async with app.run_test(size=(124, 42)) as pilot:
        await pilot.pause()

        assert app._active_provider == "spotify"
        assert "Midnight Compile" in str(app.query_one("#track-title", Static).render())

        # Press 'm' to switch live to Audius
        await pilot.press("m")
        await pilot.pause(0.2)

        assert app._active_provider == "audius"
        assert app.query_one("#provider-select", Select).value == "audius"
        assert "Warehouse Dubplate" in str(app.query_one("#track-title", Static).render())
        assert "AUDIUS" in str(app.query_one("#status-strip", Static).render())
        assert "Late Night Baile Flip" in str(app.query_one("#queue-content", Static).render())

        # Like toggle works on Audius too
        await pilot.press("h")
        await pilot.pause()
        assert app.client.check_saved_tracks(["au_1"]) == [False]
        await pilot.press("h")
        await pilot.pause()
        assert app.client.check_saved_tracks(["au_1"]) == [True]

        # Switch back to Spotify via provider switcher
        await app._switch_provider("spotify")
        await pilot.pause(0.2)
        assert app._active_provider == "spotify"
        assert "Midnight Compile" in str(app.query_one("#track-title", Static).render())


def test_cli_provider_flag_and_auth_audius_parser() -> None:
    parser = build_parser()
    args_ui = parser.parse_args(["--provider", "audius", "--demo"])
    assert args_ui.provider == "audius"
    assert args_ui.demo is True

    args_auth = parser.parse_args(["auth", "audius", "--handle", "@djperes"])
    assert args_auth.command == "auth"
    assert args_auth.service == "audius"
    assert args_auth.handle == "@djperes"

    # Default `spotdeck auth` remains Spotify
    args_sp = parser.parse_args(["auth"])
    assert args_sp.service == "spotify"

    # CLI like works in Audius demo mode
    rc = cli_main(["like", "--provider", "audius", "--demo"])
    assert rc == 0
