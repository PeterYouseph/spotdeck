"""Async Textual Pilot tests verifying SpotDeck TUI workflows in demo mode."""

from pathlib import Path

import httpx
import pytest
from textual.widgets import DataTable, Input, Static, TabbedContent

from spotdeck.config import AppConfig, load_config, save_config
from spotdeck.db import HistoryDB
from spotdeck.spotify import DemoSpotifyClient
from spotdeck.tui import SpotDeckApp


@pytest.mark.asyncio
async def test_tui_boots_controls_playback_searches_and_toggles_flow(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    cfg = AppConfig(poll_interval_seconds=60.0)
    db = HistoryDB(cfg.db_path)
    client = DemoSpotifyClient()

    app = SpotDeckApp(
        client=client,
        config=cfg,
        db=db,
        demo_mode=True,
        open_web_speaker_browser=False,
    )
    async with app.run_test(size=(124, 42)) as pilot:
        await pilot.pause()

        # Cockpit loaded with demo track, visualizer, lyrics, and seeded stats
        title = str(app.query_one("#track-title", Static).render())
        assert "Midnight Compile" in title

        # Toggle play/pause with Space
        await pilot.press("space")
        await pilot.pause()
        pb = client.get_playback()
        assert pb is not None and pb.is_playing is False

        await pilot.press("space")
        await pilot.pause()
        pb = client.get_playback()
        assert pb is not None and pb.is_playing is True

        # Seek forward (']'), shuffle ('s'), repeat ('l'), karaoke ('k'), bookmark ('b')
        before_pos = pb.progress_ms
        await pilot.press("]")
        await pilot.pause()
        pb = client.get_playback()
        assert pb is not None and pb.progress_ms >= before_pos + 8_000

        await pilot.press("s")
        await pilot.pause()
        pb = client.get_playback()
        assert pb is not None and pb.shuffle_state is True

        await pilot.press("l")
        await pilot.pause()
        pb = client.get_playback()
        assert pb is not None and pb.repeat_state == "context"

        await pilot.press("k")
        await pilot.pause()
        assert app._karaoke_fullscreen is True
        await pilot.press("k")
        await pilot.pause()
        assert app._karaoke_fullscreen is False

        await pilot.press("b")
        await pilot.pause()
        assert cfg.quotes_path.exists()

        # Next track with 'n'
        await pilot.press("n")
        await pilot.pause()
        title_after = str(app.query_one("#track-title", Static).render())
        assert "Lo-Fi Kernel Panic" in title_after

        # Switch to Search tab ('/') and run a query + queue with 'a'
        await pilot.press("/")
        await pilot.pause()
        assert app.query_one("#main-tabs", TabbedContent).active == "tab-search"
        search_input = app.query_one("#search-input", Input)
        search_input.value = "Green Build"
        await pilot.press("enter")
        await pilot.pause()
        results_table = app.query_one("#search-results", DataTable)
        assert results_table.row_count >= 1

        # Press Escape to unfocus Input, press 'a' to queue highlighted track
        await pilot.press("escape")
        await pilot.pause()
        q_before = len(client.get_queue())
        await pilot.press("a")
        await pilot.pause()
        assert len(client.get_queue()) == q_before + 1

        # Test DIY Vibe DJ inside Tab 2
        vibe_input = app.query_one("#vibe-input", Input)
        vibe_input.value = "lofi coding"
        await pilot.click("#btn-vibe-queue")
        await pilot.pause()
        assert len(client.get_queue()) > q_before + 1

        # Switch to Stats tab ('3') and export Wrapped HTML
        await pilot.press("escape")
        await pilot.pause()
        await pilot.press("3")
        await pilot.pause()
        assert app.query_one("#main-tabs", TabbedContent).active == "tab-stats"
        stats_summary = str(app.query_one("#stats-summary", Static).render())
        assert "Plays:" in stats_summary
        await pilot.click("#btn-stats-export")
        await pilot.pause()
        assert (cfg.db_path.parent / "wrapped.html").exists()

        # Switch to Flow & Tools tab and toggle Flow State ('f')
        await pilot.press("4")
        await pilot.pause()
        assert app.query_one("#main-tabs", TabbedContent).active == "tab-flow"
        await pilot.press("f")
        await pilot.pause()
        assert app.flow.enabled is True
        flow_display = str(app.query_one("#flow-timer-display", Static).render())
        assert "ON" in flow_display
        assert "FOCUS" in flow_display

        # Archive & Sort Discover Weekly from Tab 4 buttons
        await pilot.click("#btn-archive-now")
        await pilot.pause()
        arch_text = str(app.query_one("#archive-status", Static).render())
        assert "Archived!" in arch_text

        await pilot.click("#btn-pl-sort-artist")
        await pilot.pause()
        sort_text = str(app.query_one("#archive-status", Static).render())
        assert "Sorted" in sort_text

        # Switch Audio Mode to Official Web Speaker right from the UI ('w')
        await pilot.press("w")
        await pilot.pause()
        assert app.web_player.is_running is True
        speaker_text = str(app.query_one("#speaker-diag", Static).render())
        assert "Web Speaker (Official DRM)" in speaker_text

        # Toggle back to Remote Control mode
        await pilot.press("w")
        await pilot.pause()
        assert app.web_player.is_running is False


@pytest.mark.asyncio
async def test_tui_all_themes_including_ansi_render_without_crash(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    cfg = AppConfig(poll_interval_seconds=60.0)
    db = HistoryDB(cfg.db_path)
    client = DemoSpotifyClient()

    app = SpotDeckApp(
        client=client,
        config=cfg,
        db=db,
        demo_mode=True,
        open_web_speaker_browser=False,
    )
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert app.theme == "spotdeck"

        # Cycle through every available theme (including ansi-dark and ansi-light!)
        for theme_name in list(app.available_themes):
            app._apply_theme(theme_name, persist=False)
            await pilot.pause()
            assert app.theme == theme_name

        # Press 't' shortcut to cycle themes interactively
        before = app.theme
        await pilot.press("t")
        await pilot.pause()
        assert app.theme != before

        # Verify theme persistence in config.toml
        cfg.theme = "ansi-dark"
        saved = save_config(cfg)
        reloaded = load_config(saved)
        assert reloaded.theme == "ansi-dark"


@pytest.mark.asyncio
async def test_web_speaker_flag_opens_browser_once_and_syncs_queue(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    opened: list[str] = []
    monkeypatch.setattr("spotdeck.webplayer.open_url_in_browser", lambda u: opened.append(u) or True)

    cfg = AppConfig(poll_interval_seconds=60.0)
    db = HistoryDB(cfg.db_path)
    client = DemoSpotifyClient()

    transfer_calls: list[str] = []
    orig_transfer = client.transfer_playback

    def spy_transfer(device_id: str, play: bool = True) -> None:
        transfer_calls.append(device_id)
        orig_transfer(device_id, play=play)

    monkeypatch.setattr(client, "transfer_playback", spy_transfer)

    app = SpotDeckApp(
        client=client,
        config=cfg,
        db=db,
        demo_mode=True,
        start_web_speaker=True,
        open_web_speaker_browser=True,
    )
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.2)
        await app._poll_spotify()
        await pilot.pause(0.2)
        await app._poll_spotify()
        await pilot.pause(0.2)

        # Browser must open EXACTLY ONCE (no tab-opening loop!)
        assert len(opened) == 1
        # Repeated device polls must NOT trigger phantom transfer_playback calls!
        assert len(transfer_calls) == 0

        # Simulate Web Playback SDK reporting live next_tracks via /api/status
        client._devices[0].id = "web_sdk_dev"
        client._devices[0].name = "SpotDeck Web Speaker"
        await app._poll_spotify()

        headers = {"X-SpotDeck-Nonce": app.web_player.session_nonce}
        resp = httpx.post(
            f"{app.web_player.url}api/status",
            headers=headers,
            json={
                "ready": True,
                "device_id": "web_sdk_dev",
                "message": "Playing",
                "current_track_id": "demo_1",
                "next_tracks": [
                    {
                        "id": "sdk_next_42",
                        "uri": "spotify:track:sdk_next_42",
                        "name": "Fresh SDK Queue Track [Live]",
                        "artists": ["Web SDK Band"],
                        "album": "Live Queue",
                        "duration_ms": 195_000,
                    }
                ],
            },
            timeout=5.0,
        )
        assert resp.status_code == 200

        app._tick_ui_clock()
        await pilot.pause(0.1)
        queue_text = str(app.query_one("#queue-content", Static).render())
        assert "Fresh SDK Queue Track [Live]" in queue_text


@pytest.mark.asyncio
async def test_tui_radio_like_album_playlist_copy_and_visual_modes(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setattr("spotdeck.tui.copy_to_clipboard", lambda _txt: True)

    cfg = AppConfig(poll_interval_seconds=60.0)
    db = HistoryDB(cfg.db_path)
    client = DemoSpotifyClient()

    app = SpotDeckApp(
        client=client,
        config=cfg,
        db=db,
        demo_mode=True,
        open_web_speaker_browser=False,
    )
    async with app.run_test(size=(124, 42)) as pilot:
        await pilot.pause()

        # Cycle through all 4 visual modes ('v') and animate a tick on each
        seen_modes = [app._visual_mode]
        for _ in range(4):
            await pilot.press("v")
            await pilot.pause()
            app._tick_ui_clock()
            seen_modes.append(app._visual_mode)
        assert {"art", "vinyl", "visualizer", "canvas"}.issubset(set(seen_modes))

        # Toggle Like ('h'): demo_1 starts liked -> unlikes -> likes again
        assert client.check_saved_tracks(["demo_1"]) == [True]
        await pilot.press("h")
        await pilot.pause()
        assert client.check_saved_tracks(["demo_1"]) == [False]
        await pilot.press("h")
        await pilot.pause()
        assert client.check_saved_tracks(["demo_1"]) == [True]

        # Copy Spotify share link ('c')
        await pilot.press("c")
        await pilot.pause()
        status = str(app.query_one("#status-strip", Static).render())
        assert "open.spotify.com/track/demo_1" in status

        # Go to Radio ('g') -> triggers DIY Seed Radio fallback & queues tracks
        q_before = len(client.get_queue())
        await pilot.press("g")
        await pilot.pause()
        assert len(client.get_queue()) > q_before

        # Go to Album ('o') -> switches to Tab 2 and loads album tracks
        await pilot.press("o")
        await pilot.pause()
        assert app.query_one("#main-tabs", TabbedContent).active == "tab-search"
        assert app.query_one("#search-results", DataTable).row_count >= 1

        # Load Liked Songs button
        await pilot.click("#btn-load-liked")
        await pilot.pause()
        assert app.query_one("#search-results", DataTable).row_count == 2

        # Add selected track to selected playlist
        before_pl_count = len(client.get_playlist_tracks("pl_focus"))
        await pilot.click("#btn-add-to-playlist")
        await pilot.pause()
        assert len(client.get_playlist_tracks("pl_focus")) == before_pl_count + 1


@pytest.mark.asyncio
async def test_first_time_playlist_play_targets_idle_device_and_reduces_poll_load(
    tmp_path: Path, monkeypatch
) -> None:
    """Verify first-time Play passes an available device_id (no 404) and skips redundant device/queue polls."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))

    cfg = AppConfig(poll_interval_seconds=60.0)
    db = HistoryDB(cfg.db_path)
    client = DemoSpotifyClient()

    # Simulate fresh startup where NO playback is active yet, only an idle device exists
    client._devices[0].is_active = False
    device_calls = {"n": 0}
    queue_calls = {"n": 0}
    play_device_ids: list[str | None] = []

    orig_devices = client.get_devices
    orig_queue = client.get_queue
    orig_play = client.play

    def spy_devices():
        device_calls["n"] += 1
        return orig_devices()

    def spy_queue():
        queue_calls["n"] += 1
        return orig_queue()

    def spy_play(context_uri=None, uris=None, device_id=None):
        play_device_ids.append(device_id)
        return orig_play(context_uri=context_uri, uris=uris, device_id=device_id)

    monkeypatch.setattr(client, "get_playback", lambda: None)
    monkeypatch.setattr(client, "get_devices", spy_devices)
    monkeypatch.setattr(client, "get_queue", spy_queue)
    monkeypatch.setattr(client, "play", spy_play)

    app = SpotDeckApp(
        client=client,
        config=cfg,
        db=db,
        demo_mode=True,
        open_web_speaker_browser=False,
    )
    async with app.run_test(size=(124, 42)) as pilot:
        await pilot.pause()

        # First-time Play Selected Playlist must pass an explicit device_id (not None!)
        await pilot.press("2")
        await pilot.pause()
        await pilot.click("#btn-play-playlist")
        await pilot.pause()
        assert play_device_ids and play_device_ids[-1] == "win_desktop"

        # Restore normal playback and verify 3 steady-state polls don't spam get_devices
        monkeypatch.setattr(client, "get_playback", DemoSpotifyClient.get_playback.__get__(client))
        dev_before = device_calls["n"]
        await app._poll_spotify()
        await app._poll_spotify()
        await app._poll_spotify()
        assert device_calls["n"] - dev_before <= 1


@pytest.mark.asyncio
async def test_tui_responsive_breakpoints_resize_and_ansi_small_terminals(
    tmp_path: Path, monkeypatch
) -> None:
    """Verify responsive CSS breakpoints, dynamic art scaling, and ANSI themes across terminal sizes."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))

    cfg = AppConfig(poll_interval_seconds=60.0)
    db = HistoryDB(cfg.db_path)
    client = DemoSpotifyClient()

    # 1. Boot at compact 80x24 and verify -narrow + -short + compact art + all 4 tabs + karaoke toggle
    app = SpotDeckApp(
        client=client,
        config=cfg,
        db=db,
        demo_mode=True,
        open_web_speaker_browser=False,
    )
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert app.screen.has_class("-narrow")
        assert app.screen.has_class("-short")
        assert not app.screen.has_class("-ultra-narrow")
        assert app._art_size == (14, 5)

        for key in ("2", "3", "4", "1"):
            await pilot.press(key)
            await pilot.pause()

        # Karaoke toggle must work with VerticalScroll #left-col
        await pilot.press("k")
        await pilot.pause()
        assert app._karaoke_fullscreen is True
        await pilot.press("k")
        await pilot.pause()
        assert app._karaoke_fullscreen is False

        # Dynamic resize to ultra-narrow + ultra-short hides album art cleanly
        await pilot.resize_terminal(60, 20)
        await pilot.pause()
        assert app.screen.has_class("-narrow")
        assert app.screen.has_class("-ultra-narrow")
        assert app.screen.has_class("-short")
        assert app._art_size == (0, 0)
        assert app.query_one("#album-art", Static).display is False

        # Verify ANSI themes render cleanly even at 60x20 and 80x24 without ValueError
        for theme_name in ("ansi-dark", "ansi-light"):
            app._apply_theme(theme_name, persist=False)
            await pilot.pause()
            assert app.theme == theme_name

        # Resize up to medium (100x30) and desktop (124x42) and verify scaling restores
        await pilot.resize_terminal(100, 30)
        await pilot.pause()
        assert app.screen.has_class("-narrow")
        assert not app.screen.has_class("-ultra-narrow")
        assert app.screen.has_class("-short")
        assert app._art_size == (20, 8)
        assert app.query_one("#album-art", Static).display is True

        await pilot.resize_terminal(124, 42)
        await pilot.pause()
        assert not app.screen.has_class("-narrow")
        assert not app.screen.has_class("-ultra-narrow")
        assert not app.screen.has_class("-short")
        assert app._art_size == (26, 10)


@pytest.mark.asyncio
async def test_web_speaker_local_state_preserves_full_queue_and_refreshes_on_track_change(
    tmp_path: Path, monkeypatch
) -> None:
    """Verify Web Speaker 1-track next_tracks does NOT truncate the full Up Next queue."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setattr("spotdeck.webplayer.open_url_in_browser", lambda _u: True)

    cfg = AppConfig(poll_interval_seconds=60.0)
    db = HistoryDB(cfg.db_path)
    client = DemoSpotifyClient()
    queue_calls = {"n": 0}
    orig_get_queue = client.get_queue

    def spy_get_queue():
        queue_calls["n"] += 1
        return orig_get_queue()

    monkeypatch.setattr(client, "get_queue", spy_get_queue)

    app = SpotDeckApp(
        client=client,
        config=cfg,
        db=db,
        demo_mode=True,
        start_web_speaker=True,
        open_web_speaker_browser=False,
    )
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.2)
        headers = {"X-SpotDeck-Nonce": app.web_player.session_nonce}

        # Web Playback SDK pushes full playback state with ONLY 1 track in next_tracks
        resp = httpx.post(
            f"{app.web_player.url}api/status",
            headers=headers,
            json={
                "ready": True,
                "device_id": "web_sdk_dev",
                "message": "Playing",
                "current_track_id": "demo_1",
                "current_track": {
                    "id": "demo_1",
                    "uri": "spotify:track:demo_1",
                    "name": "Midnight Compile",
                    "artists": ["Neon Synthwave"],
                    "album": "WSL Nights",
                    "duration_ms": 214_000,
                },
                "is_playing": True,
                "position_ms": 25_000,
                "next_tracks": [
                    {
                        "id": "demo_2",
                        "uri": "spotify:track:demo_2",
                        "name": "Lo-Fi Kernel Panic",
                        "artists": ["Chill Daemon", "Bitcrusher"],
                        "album": "Deep Work Vol. 2",
                        "duration_ms": 192_000,
                    }
                ],
            },
            timeout=5.0,
        )
        assert resp.status_code == 200
        app._tick_ui_clock()
        await pilot.pause(0.1)

        # Must preserve ALL upcoming tracks from /me/player/queue, not just the 1 SDK track!
        queue_text = str(app.query_one("#queue-content", Static).render())
        assert "Lo-Fi Kernel Panic" in queue_text
        assert "Green Build Anthem" in queue_text
        assert "Coffee Break Bossa" in queue_text

        # When Web Speaker advances to demo_2, a debounced /me/player/queue refresh runs
        before_q_calls = queue_calls["n"]
        client._queue = [client._catalog[2], client._catalog[3], client._catalog[4]]
        resp2 = httpx.post(
            f"{app.web_player.url}api/status",
            headers=headers,
            json={
                "ready": True,
                "device_id": "web_sdk_dev",
                "message": "Playing",
                "current_track_id": "demo_2",
                "current_track": {
                    "id": "demo_2",
                    "uri": "spotify:track:demo_2",
                    "name": "Lo-Fi Kernel Panic",
                    "artists": ["Chill Daemon", "Bitcrusher"],
                    "album": "Deep Work Vol. 2",
                    "duration_ms": 192_000,
                },
                "is_playing": True,
                "position_ms": 1_000,
                "next_tracks": [
                    {
                        "id": "demo_3",
                        "uri": "spotify:track:demo_3",
                        "name": "Green Build Anthem",
                        "artists": ["CI/CD Collective"],
                        "album": "Ship It",
                        "duration_ms": 185_000,
                    }
                ],
            },
            timeout=5.0,
        )
        assert resp2.status_code == 200
        app._tick_ui_clock()
        await pilot.pause(1.0)

        assert queue_calls["n"] > before_q_calls
        queue_text_after = str(app.query_one("#queue-content", Static).render())
        assert "Green Build Anthem" in queue_text_after
        assert "Coffee Break Bossa" in queue_text_after
        assert "Async Await Dreams" in queue_text_after
