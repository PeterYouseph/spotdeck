"""Tests for LRCLIB LRC parsing and synced lyric line indexing."""

from pathlib import Path

from spotdeck.lyrics import LyricsProvider, LyricsResult, parse_lrc
from spotdeck.spotify import Track


def test_parse_lrc_handles_timestamps_and_multi_tags() -> None:
    sample = """
    [00:15.50] Second line
    [00:05.00] First line
    [00:25.10][01:05.25] Chorus line
    """
    lines = parse_lrc(sample)
    assert [line.time_ms for line in lines] == [5000, 15500, 25100, 65250]
    assert lines[0].text == "First line"
    assert lines[2].text == "Chorus line"
    assert lines[3].text == "Chorus line"


def test_active_index_tracks_playback_progress() -> None:
    lines = parse_lrc("[00:10.00] A\n[00:20.00] B\n[00:35.00] C")
    res = LyricsResult(track_id="t1", synced=lines)
    assert res.active_index(0) == -1
    assert res.active_index(10_000) == 0
    assert res.active_index(19_999) == 0
    assert res.active_index(20_000) == 1
    assert res.active_index(99_000) == 2


def test_demo_lyrics_provider(tmp_path: Path) -> None:
    provider = LyricsProvider(tmp_path, demo_mode=True)
    track = Track(
        id="demo_1",
        uri="spotify:track:demo_1",
        name="Midnight Compile",
        artists=["Neon Synthwave"],
        album="WSL Nights",
        duration_ms=214_000,
    )
    res = provider.get_lyrics(track)
    assert res.has_synced
    assert res.source == "demo"
