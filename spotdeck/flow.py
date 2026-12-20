"""Toggleable Flow State Auto-DJ: Pomodoro timer + CLI/Git event hooks."""

from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from spotdeck.config import AppConfig, FlowConfig
from spotdeck.db import HistoryDB
from spotdeck.spotify import SpotifyClientProtocol


class FlowPhase(str, Enum):
    IDLE = "idle"
    FOCUS = "focus"
    SHORT_BREAK = "short_break"
    LONG_BREAK = "long_break"


@dataclass
class FlowStatus:
    enabled: bool
    phase: FlowPhase
    remaining_seconds: int
    total_seconds: int
    completed_focus_cycles: int
    last_action: str = ""

    @property
    def formatted_remaining(self) -> str:
        mins, secs = divmod(max(0, self.remaining_seconds), 60)
        return f"{mins:02d}:{secs:02d}"


def resolve_spotify_target(
    client: SpotifyClientProtocol, target: str
) -> tuple[str | None, list[str] | None]:
    """Resolve a playlist URI, track URI, playlist name, or search query."""
    clean = target.strip()
    if not clean:
        return None, None
    if clean.startswith("spotify:playlist:") or clean.startswith("spotify:album:"):
        return clean, None
    if clean.startswith("spotify:track:"):
        return None, [clean]

    # Try matching one of the user's playlists by name (case-insensitive)
    lower = clean.lower()
    for pl in client.get_user_playlists(limit=50):
        if pl.name.lower() == lower or lower in pl.name.lower():
            return pl.uri, None

    # Fallback: search for a matching track
    tracks = client.search_tracks(clean, limit=3)
    if tracks:
        return None, [tracks[0].uri]
    return None, None


class FlowStateEngine:
    """Optional Pomodoro Auto-DJ state machine that switches Spotify vibes on phase shifts."""

    def __init__(
        self,
        config: FlowConfig,
        client: SpotifyClientProtocol,
        db: HistoryDB | None = None,
    ) -> None:
        self.config = config
        self.client = client
        self.db = db
        self.enabled: bool = config.enabled_by_default
        self.phase: FlowPhase = FlowPhase.IDLE
        self.phase_started_at: float = 0.0
        self.phase_duration_seconds: int = 0
        self.completed_focus_cycles: int = 0
        self.last_action: str = "Idle (Flow State off)"

    def toggle(self, now: float | None = None) -> FlowStatus:
        if self.enabled:
            return self.stop()
        return self.start_focus(now=now)

    def start_focus(self, now: float | None = None) -> FlowStatus:
        ts = now if now is not None else time.time()
        self.enabled = True
        self.phase = FlowPhase.FOCUS
        self.phase_started_at = ts
        self.phase_duration_seconds = max(1, self.config.focus_minutes) * 60
        action = self._apply_phase_music(
            self.config.focus_playlist,
            self.config.focus_volume,
            fallback_label="Focus mode active",
        )
        self.last_action = action
        return self.status(now=ts)

    def start_break(self, long_break: bool = False, now: float | None = None) -> FlowStatus:
        ts = now if now is not None else time.time()
        self.enabled = True
        self.phase = FlowPhase.LONG_BREAK if long_break else FlowPhase.SHORT_BREAK
        mins = (
            self.config.long_break_minutes
            if long_break
            else self.config.short_break_minutes
        )
        self.phase_started_at = ts
        self.phase_duration_seconds = max(1, mins) * 60
        action = self._apply_phase_music(
            self.config.break_playlist,
            self.config.break_volume,
            fallback_label="Break mode active",
        )
        self.last_action = action
        return self.status(now=ts)

    def stop(self) -> FlowStatus:
        self.enabled = False
        self.phase = FlowPhase.IDLE
        self.phase_started_at = 0.0
        self.phase_duration_seconds = 0
        self.last_action = "Flow State paused/off"
        return self.status()

    def tick(self, now: float | None = None) -> tuple[FlowStatus, bool]:
        """Advance timer; returns (status, transitioned)."""
        ts = now if now is not None else time.time()
        if not self.enabled or self.phase == FlowPhase.IDLE:
            return self.status(now=ts), False

        elapsed = ts - self.phase_started_at
        if elapsed < self.phase_duration_seconds:
            return self.status(now=ts), False

        # Phase finished -> log and transition!
        if self.phase == FlowPhase.FOCUS:
            self.completed_focus_cycles += 1
            if self.db is not None:
                self.db.record_flow_session(
                    phase="focus",
                    planned_minutes=self.config.focus_minutes,
                    completed=True,
                    started_at=self.phase_started_at,
                    ended_at=ts,
                )
            is_long = (
                self.completed_focus_cycles % max(1, self.config.cycles_before_long_break)
                == 0
            )
            return self.start_break(long_break=is_long, now=ts), True

        # Break finished -> back to focus
        if self.db is not None:
            self.db.record_flow_session(
                phase=self.phase.value,
                planned_minutes=self.phase_duration_seconds // 60,
                completed=True,
                started_at=self.phase_started_at,
                ended_at=ts,
            )
        return self.start_focus(now=ts), True

    def status(self, now: float | None = None) -> FlowStatus:
        ts = now if now is not None else time.time()
        if not self.enabled or self.phase == FlowPhase.IDLE:
            remaining = 0
        else:
            remaining = max(0, int(self.phase_duration_seconds - (ts - self.phase_started_at)))
        return FlowStatus(
            enabled=self.enabled,
            phase=self.phase,
            remaining_seconds=remaining,
            total_seconds=self.phase_duration_seconds,
            completed_focus_cycles=self.completed_focus_cycles,
            last_action=self.last_action,
        )

    def _apply_phase_music(
        self, playlist_target: str, volume: int | None, fallback_label: str
    ) -> str:
        notes: list[str] = []
        if playlist_target.strip():
            try:
                ctx_uri, track_uris = resolve_spotify_target(self.client, playlist_target)
                if ctx_uri:
                    self.client.play(context_uri=ctx_uri)
                    notes.append(f"Switched to '{playlist_target}'")
                elif track_uris:
                    self.client.play(uris=track_uris)
                    notes.append(f"Playing '{playlist_target}'")
            except Exception as exc:
                notes.append(f"Could not switch playlist ({exc})")
        if volume is not None:
            try:
                self.client.set_volume(volume)
                notes.append(f"vol {volume}%")
            except Exception:
                pass
        return " | ".join(notes) if notes else fallback_label


def trigger_cli_hook(
    event: str,
    client: SpotifyClientProtocol,
    cfg: AppConfig,
    *,
    override_target: str = "",
    queue_only: bool = False,
) -> str:
    """Trigger a dev-workflow Spotify action (e.g., build-pass, build-fail, commit)."""
    event_key = event.strip().lower()
    target = override_target.strip() or cfg.flow.hook_tracks.get(event_key, "").strip()

    if event_key == "pause":
        client.pause()
        return "Paused Spotify playback."
    if event_key == "resume":
        client.play()
        return "Resumed Spotify playback."
    if event_key == "next":
        client.next_track()
        return "Skipped to next track."

    if not target:
        return (
            f"No target configured for hook '{event_key}'. "
            f"Set [flow.hook_tracks] \"{event_key}\" in {cfg.config_path} "
            "or pass --target <playlist-or-track>."
        )

    ctx_uri, track_uris = resolve_spotify_target(client, target)
    if queue_only and track_uris:
        client.add_to_queue(track_uris[0])
        return f"Queued '{target}' for hook '{event_key}'."
    if ctx_uri:
        client.play(context_uri=ctx_uri)
        return f"Switched playback to '{target}' for hook '{event_key}'."
    if track_uris:
        client.play(uris=track_uris)
        return f"Playing '{target}' for hook '{event_key}'."
    return f"Could not resolve Spotify target '{target}'."


def install_git_post_commit_hook(repo_path: Path, spotdeck_cmd: str = "spotdeck") -> Path:
    """Install a non-blocking git post-commit hook that notifies SpotDeck."""
    git_dir = repo_path / ".git"
    if not git_dir.is_dir():
        raise FileNotFoundError(f"Not a git repository: {repo_path}")
    hooks_dir = git_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_file = hooks_dir / "post-commit"
    marker = "# spotdeck-post-commit-hook"

    snippet = (
        f"\n{marker}\n"
        f"({spotdeck_cmd} hook commit >/dev/null 2>&1 &)\n"
    )

    if hook_file.exists():
        existing = hook_file.read_text(encoding="utf-8")
        if marker not in existing:
            hook_file.write_text(existing.rstrip() + "\n" + snippet, encoding="utf-8")
    else:
        hook_file.write_text("#!/usr/bin/env bash\n" + snippet, encoding="utf-8")

    current_mode = os.stat(hook_file).st_mode
    os.chmod(hook_file, current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return hook_file
