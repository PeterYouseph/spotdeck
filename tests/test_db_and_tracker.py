"""Tests for SQLite listening history DB and playback tracker / skip detection."""

import time
from pathlib import Path

from spotdeck.db import HistoryDB
from spotdeck.spotify import Device, PlaybackState, Track
from spotdeck.tracker import ListeningTracker


def _mk_track(tid: str, name: str, artist: str, dur_ms: int = 200_000) -> Track:
    return Track(
        id=tid,
        uri=f"spotify:track:{tid}",
        name=name,
        artists=[artist],
        album="Album",
        duration_ms=dur_ms,
    )


def _mk_state(track: Track, progress_ms: int, playing: bool = True) -> PlaybackState:
    return PlaybackState(
        is_playing=playing,
        progress_ms=progress_ms,
        track=track,
        device=Device(id="d1", name="Windows Spotify", type="Computer", is_active=True, volume_percent=70),
        context_uri="spotify:playlist:p1",
    )


def test_tracker_logs_full_play_and_detects_skip(tmp_path: Path) -> None:
    db = HistoryDB(tmp_path / "history.db")
    tracker = ListeningTracker(
        db, skip_threshold_seconds=30.0, skip_threshold_ratio=0.4, min_log_seconds=5.0
    )

    t1 = _mk_track("t1", "Song One", "Artist A", dur_ms=200_000)
    t2 = _mk_track("t2", "Song Two", "Artist B", dur_ms=200_000)
    t3 = _mk_track("t3", "Song Three", "Artist A", dur_ms=200_000)

    now = time.time() - 300
    # Track 1 plays for 10 seconds -> then switches to Track 2 -> marked SKIPPED
    assert tracker.process_state(_mk_state(t1, 0), now=now) is None
    assert tracker.process_state(_mk_state(t1, 10_000), now=now + 10) is None

    rec1 = tracker.process_state(_mk_state(t2, 0), now=now + 12)
    assert rec1 is not None
    assert rec1.track_id == "t1"
    assert rec1.skipped is True

    # Track 2 plays for 95 seconds -> then switches to Track 3 -> NOT skipped
    assert tracker.process_state(_mk_state(t2, 45_000), now=now + 57) is None
    assert tracker.process_state(_mk_state(t2, 95_000), now=now + 107) is None
    rec2 = tracker.process_state(_mk_state(t3, 0), now=now + 109)
    assert rec2 is not None
    assert rec2.track_id == "t2"
    assert rec2.skipped is False

    # Track 3 plays for 40 seconds -> flushed on shutdown
    assert tracker.process_state(_mk_state(t3, 40_000), now=now + 149) is None
    rec3 = tracker.flush(now=now + 150)
    assert rec3 is not None
    assert rec3.track_id == "t3"
    assert rec3.skipped is False

    stats = db.get_stats(days=30)
    assert stats.total_plays == 3
    assert stats.skipped_plays == 1
    assert stats.completed_plays == 2
    assert stats.unique_tracks == 3
    assert stats.unique_artists == 2
    assert stats.top_artists[0][0] == "Artist A"
    assert stats.top_artists[0][1] == 2
    assert stats.current_streak_days >= 1
    assert sum(stats.hourly_counts) == 3


def test_tracker_detects_single_track_replay(tmp_path: Path) -> None:
    db = HistoryDB(tmp_path / "history.db")
    tracker = ListeningTracker(db, min_log_seconds=5.0)
    t1 = _mk_track("t1", "Looping Track", "Artist Loop", dur_ms=120_000)

    now = time.time() - 200
    tracker.process_state(_mk_state(t1, 0), now=now)
    tracker.process_state(_mk_state(t1, 60_000), now=now + 60)
    tracker.process_state(_mk_state(t1, 110_000), now=now + 110)

    # Progress jumps back to start -> commits first play!
    committed = tracker.process_state(_mk_state(t1, 1_000), now=now + 112)
    assert committed is not None
    assert committed.track_id == "t1"
    assert committed.skipped is False
