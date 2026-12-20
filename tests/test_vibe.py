"""Tests for DIY Mood/Vibe Queue DJ."""

from spotdeck.spotify import DemoSpotifyClient
from spotdeck.vibe import _parse_artist_track_lines, expand_vibe_queries, generate_vibe_tracks


def test_expand_vibe_queries_expands_known_moods() -> None:
    qs = expand_vibe_queries("lofi coding")
    assert qs[0] == "lofi coding"
    assert any("chillhop" in q for q in qs)
    assert any("synthwave" in q for q in qs)


def test_parse_artist_track_lines_cleans_bullets_and_numbers() -> None:
    raw = """
    1. Daft Punk - Veridis Quo
    - Tycho - Awake
    * Boards of Canada - Roygbiv
    """
    parsed = _parse_artist_track_lines(raw)
    assert parsed == [
        "Daft Punk - Veridis Quo",
        "Tycho - Awake",
        "Boards of Canada - Roygbiv",
    ]


def test_generate_vibe_tracks_queues_and_creates_playlist() -> None:
    client = DemoSpotifyClient()
    q_before = len(client.get_queue())

    res = generate_vibe_tracks(
        client,
        "lofi synth",
        count=3,
        queue_tracks=True,
        playlist_name="Late Night Vibe",
        use_external=False,
    )
    assert len(res.tracks) == 3
    assert res.queued_count == 3
    assert len(client.get_queue()) == q_before + 3
    assert res.playlist_name == "Late Night Vibe"
    names = [p.name for p in client.get_user_playlists()]
    assert "Late Night Vibe" in names
