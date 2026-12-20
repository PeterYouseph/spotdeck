"""Tests for the embedded Official-DRM Spotify Web Playback SDK server."""

import httpx

from spotdeck.webplayer import WebPlayerServer


def test_webplayer_serves_sdk_enforces_nonce_and_accepts_heartbeat() -> None:
    srv = WebPlayerServer(
        token_getter=lambda: "fake-access-token-123",
        device_name="SpotDeck Web Speaker",
        port=0,
        demo_mode=False,
    )
    ok, _ = srv.start(open_browser=False)
    assert ok is True
    assert srv.is_running is True

    try:
        # Serves Web Playback SDK HTML page with embedded session nonce
        page = httpx.get(srv.url, timeout=5.0)
        assert page.status_code == 200
        assert "https://sdk.scdn.co/spotify-player.js" in page.text
        assert "SpotDeck Web Speaker" in page.text
        assert srv.session_nonce in page.text

        # Rejects unauthenticated /api/token and /api/status requests (CSRF/LAN protection)
        assert httpx.get(f"{srv.url}api/token", timeout=5.0).status_code == 403
        assert (
            httpx.post(
                f"{srv.url}api/status",
                json={"ready": True, "device_id": "bad"},
                timeout=5.0,
            ).status_code
            == 403
        )

        # Accepts valid session nonce for /api/token
        headers = {"X-SpotDeck-Nonce": srv.session_nonce}
        tok = httpx.get(f"{srv.url}api/token", headers=headers, timeout=5.0)
        assert tok.status_code == 200
        data = tok.json()
        assert data["demo"] is False
        assert data["access_token"] == "fake-access-token-123"

        # Accepts browser ready heartbeat with live next_tracks
        hb = httpx.post(
            f"{srv.url}api/status",
            headers=headers,
            json={
                "ready": True,
                "device_id": "web_dev_999",
                "message": "Playing",
                "current_track_id": "cur_1",
                "current_track": {
                    "id": "cur_1",
                    "uri": "spotify:track:cur_1",
                    "name": "Local SDK Track",
                    "artists": ["SDK Artist"],
                    "album": "SDK Album",
                    "album_uri": "spotify:album:alb_99",
                    "image_url": "https://img.example/cover.jpg",
                    "duration_ms": 210_000,
                },
                "is_playing": True,
                "position_ms": 15_000,
                "shuffle_state": True,
                "repeat_state": "context",
                "next_tracks": [
                    {
                        "id": "nxt_1",
                        "uri": "spotify:track:nxt_1",
                        "name": "Up Next Track",
                        "artists": ["Synth Artist"],
                        "album": "Night Drive",
                        "duration_ms": 200_000,
                    }
                ],
            },
            timeout=5.0,
        )
        assert hb.status_code == 200
        st = srv.status()
        assert st.ready is True
        assert st.device_id == "web_dev_999"
        assert st.current_track_id == "cur_1"
        assert st.playback is not None
        assert st.playback.track is not None
        assert st.playback.track.name == "Local SDK Track"
        assert st.playback.is_playing is True
        assert st.playback.shuffle_state is True
        assert len(st.next_tracks) == 1
        assert st.next_tracks[0].name == "Up Next Track"

        # Local zero-quota command bridge enforces nonce and drains queued commands
        assert httpx.get(f"{srv.url}api/commands", timeout=5.0).status_code == 403
        assert srv.enqueue_command("next") is True
        assert srv.enqueue_command("volume", 75) is True
        cmd_resp = httpx.get(f"{srv.url}api/commands", headers=headers, timeout=5.0)
        assert cmd_resp.status_code == 200
        assert cmd_resp.json()["commands"] == [
            {"action": "next", "value": None},
            {"action": "volume", "value": 75},
        ]
        # Second poll is empty (drained)
        assert httpx.get(f"{srv.url}api/commands", headers=headers, timeout=5.0).json()["commands"] == []
    finally:
        srv.stop()

    assert srv.is_running is False
    assert srv.status().ready is False
    assert srv.status().next_tracks == []


def test_webplayer_start_is_idempotent_and_opens_browser_only_once(monkeypatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr("spotdeck.webplayer.open_url_in_browser", lambda u: opened.append(u) or True)

    srv = WebPlayerServer(port=0, demo_mode=True)
    try:
        srv.start(open_browser=True)
        srv.start(open_browser=True)
        srv.start(open_browser=True)
        assert len(opened) == 1
    finally:
        srv.stop()
