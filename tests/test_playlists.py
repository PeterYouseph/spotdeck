"""Tests for Playlist Power-Tools (dedupe, sort, merge) and lyric quote bookmarks."""

from pathlib import Path

from spotdeck.playlists import (
    bookmark_lyric_quote,
    deduplicate_playlist,
    merge_playlists,
    sort_playlist,
)
from spotdeck.spotify import DemoSpotifyClient


def test_deduplicate_and_sort_playlist() -> None:
    client = DemoSpotifyClient()
    # Add a duplicate track to Deep Focus Coding
    client.add_items_to_playlist("pl_focus", ["spotify:track:demo_1"])
    assert len(client.get_playlist_tracks("pl_focus")) == 4

    dedup = deduplicate_playlist(client, "Deep Focus Coding")
    assert dedup.original_count == 4
    assert dedup.unique_count == 3
    assert dedup.removed_count == 1

    sres = sort_playlist(client, "Deep Focus Coding", by="artist")
    assert sres.track_count == 3
    artists = [t.artist_display for t in client.get_playlist_tracks("pl_focus")]
    assert artists == sorted(artists, key=str.lower)

    sres_date = sort_playlist(client, "Deep Focus Coding", by="release_date", reverse=True)
    assert sres_date.sort_by == "release_date"
    dates = [t.release_date for t in client.get_playlist_tracks("pl_focus")]
    assert dates == sorted(dates, reverse=True)


def test_merge_playlists_deduplicates_tracks() -> None:
    client = DemoSpotifyClient()
    res = merge_playlists(client, "Deep Focus Coding", "Discover Weekly", "All Coding Mix")
    assert res.target_name == "All Coding Mix"
    # pl_focus has demo_1, demo_2, demo_5; pl_discover has demo_1, demo_3, demo_5 -> 4 unique
    assert res.total_unique_tracks == 4


def test_bookmark_lyric_quote_writes_markdown(tmp_path: Path) -> None:
    client = DemoSpotifyClient()
    playback = client.get_playback()
    assert playback is not None and playback.track is not None

    qpath = tmp_path / "quotes.md"
    bookmark_lyric_quote(qpath, playback.track, 65_000, "Zero warnings, tests are green")
    content = qpath.read_text(encoding="utf-8")
    assert "# SpotDeck Saved Lyric Quotes" in content
    assert "**[01:05]**" in content
    assert "Zero warnings, tests are green" in content
    assert playback.track.name in content
