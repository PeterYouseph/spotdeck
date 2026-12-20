"""Tests for Flow State Auto-DJ, CLI/Git hooks, and Weekly Playlist Archiver."""

import time
from pathlib import Path

from spotdeck.archiver import archive_playlist, format_cron_line
from spotdeck.config import AppConfig, FlowConfig
from spotdeck.db import HistoryDB
from spotdeck.flow import (
    FlowPhase,
    FlowStateEngine,
    install_git_post_commit_hook,
    trigger_cli_hook,
)
from spotdeck.spotify import DemoSpotifyClient


def test_flow_state_pomodoro_cycles_and_playlist_switching(tmp_path: Path) -> None:
    client = DemoSpotifyClient()
    db = HistoryDB(tmp_path / "history.db")
    cfg = FlowConfig(
        focus_minutes=1,
        short_break_minutes=1,
        long_break_minutes=2,
        cycles_before_long_break=2,
        focus_playlist="Deep Focus Coding",
        break_playlist="Pomodoro Break Vibes",
        focus_volume=60,
        break_volume=75,
    )
    engine = FlowStateEngine(cfg, client, db=db)

    t0 = time.time() - 300.0
    st = engine.toggle(now=t0)
    assert st.enabled is True
    assert st.phase == FlowPhase.FOCUS
    assert client.get_playback().device.volume_percent == 60

    # Tick before timer completes -> no transition
    st, changed = engine.tick(now=t0 + 30)
    assert changed is False
    assert st.remaining_seconds == 30

    # Focus finishes -> switches to short break
    st, changed = engine.tick(now=t0 + 61)
    assert changed is True
    assert st.phase == FlowPhase.SHORT_BREAK
    assert st.completed_focus_cycles == 1
    assert client.get_playback().device.volume_percent == 75

    # Short break finishes -> back to focus
    st, changed = engine.tick(now=t0 + 125)
    assert changed is True
    assert st.phase == FlowPhase.FOCUS

    # Second focus finishes -> triggers LONG break
    st, changed = engine.tick(now=t0 + 190)
    assert changed is True
    assert st.phase == FlowPhase.LONG_BREAK
    assert st.completed_focus_cycles == 2

    stats = db.get_stats(days=30)
    assert stats.flow_focus_sessions == 2
    assert stats.flow_focus_minutes == 2


def test_cli_hook_and_git_hook_installation(tmp_path: Path) -> None:
    client = DemoSpotifyClient()
    cfg = AppConfig()
    cfg.flow.hook_tracks["build-pass"] = "Green Build Anthem"

    msg = trigger_cli_hook("build-pass", client, cfg)
    assert "Green Build Anthem" in msg
    assert client.get_playback().track.name == "Green Build Anthem"

    # Queue-only mode
    q_before = len(client.get_queue())
    msg_q = trigger_cli_hook("commit", client, cfg, override_target="Midnight Compile", queue_only=True)
    assert "Queued" in msg_q
    assert len(client.get_queue()) == q_before + 1

    # Git post-commit installer
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    hook_path = install_git_post_commit_hook(repo)
    assert hook_path.exists()
    text = hook_path.read_text(encoding="utf-8")
    assert "spotdeck hook commit" in text


def test_playlist_archiver_deduplicates(tmp_path: Path) -> None:
    client = DemoSpotifyClient()
    db = HistoryDB(tmp_path / "history.db")

    first = archive_playlist(client, "Discover Weekly", "Discover Weekly Archive", db=db)
    assert first.created_new_playlist is True
    assert first.added_count == 3
    assert first.skipped_duplicates == 0

    second = archive_playlist(client, "Discover Weekly", "Discover Weekly Archive", db=db)
    assert second.created_new_playlist is False
    assert second.added_count == 0
    assert second.skipped_duplicates == 3

    runs = db.get_recent_archive_runs()
    assert len(runs) == 2
    assert "0 9 * * 1" in format_cron_line()
