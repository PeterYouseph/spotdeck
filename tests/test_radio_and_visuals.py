"""Tests for Go to Radio engine and animated terminal visual modes (vinyl, visualizer, GIF canvas)."""

from pathlib import Path

from PIL import Image

from spotdeck.art import VISUAL_MODES, AlbumArtRenderer
from spotdeck.radio import start_radio
from spotdeck.spotify import DemoSpotifyClient


def test_radio_uses_station_uri_when_supported(monkeypatch) -> None:
    client = DemoSpotifyClient()
    played_contexts: list[str] = []

    def accept_station(
        context_uri: str | None = None,
        uris: list[str] | None = None,
        device_id: str | None = None,
    ) -> None:
        if context_uri:
            played_contexts.append(context_uri)

    monkeypatch.setattr(client, "play", accept_station)
    pb = client.get_playback()
    assert pb is not None and pb.track is not None

    res = start_radio(client, track=pb.track, use_external=False)
    assert res.mode == "spotify-station"
    assert res.station_uri == f"spotify:station:track:{pb.track.id}"
    assert played_contexts == [res.station_uri]


def test_radio_falls_back_to_diy_seed_radio_when_station_rejected() -> None:
    client = DemoSpotifyClient()
    pb = client.get_playback()
    assert pb is not None and pb.track is not None
    q_before = len(client.get_queue())

    # DemoSpotifyClient raises SpotifyAPIError(404) for spotify:station:* URIs -> triggers fallback
    res = start_radio(client, track=pb.track, count=3, use_external=False)
    assert res.mode.startswith("diy-radio")
    assert res.queued_count >= 1
    assert len(client.get_queue()) == q_before + res.queued_count

    # Playlist radio fallback also works
    playlists = client.get_user_playlists()
    pl_res = start_radio(client, playlist=playlists[0], count=3, use_external=False)
    assert pl_res.mode.startswith("diy-radio")
    assert pl_res.queued_count >= 1


def test_animated_visual_modes_and_custom_gif_canvas(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    canvases_dir = tmp_path / "canvases"
    canvases_dir.mkdir(parents=True)

    # Create a real 2-frame animated GIF canvas for track 'demo_1'
    f1 = Image.new("RGB", (16, 16), (255, 40, 40))
    f2 = Image.new("RGB", (16, 16), (40, 80, 255))
    gif_path = canvases_dir / "demo_1.gif"
    f1.save(gif_path, save_all=True, append_images=[f2], duration=100, loop=0)

    renderer = AlbumArtRenderer(cache_dir, canvases_dir=canvases_dir)
    for mode in VISUAL_MODES:
        t0 = renderer.render_mode_frame(
            mode=mode,
            track_id="demo_1",
            image_url="",
            fallback_seed="demo_1:album",
            frame_idx=0,
            is_playing=True,
            width=16,
            height_rows=8,
        )
        t1 = renderer.render_mode_frame(
            mode=mode,
            track_id="demo_1",
            image_url="",
            fallback_seed="demo_1:album",
            frame_idx=1,
            is_playing=True,
            width=16,
            height_rows=8,
        )
        assert len(t0.plain) > 0
        assert len(t1.plain) > 0
        if mode == "canvas":
            # Frame 0 (red) and Frame 1 (blue) must have distinct color spans!
            assert t0.spans != t1.spans

    # Fallback procedural plasma canvas works when no GIF exists for track
    plasma = renderer.render_mode_frame(
        mode="canvas",
        track_id="no_gif_track",
        image_url="",
        fallback_seed="no_gif_track:album",
        frame_idx=2,
        is_playing=True,
        width=16,
        height_rows=8,
    )
    assert len(plasma.plain) > 0
