"""Playback tracking & skip-detection engine shared by TUI and background daemon."""

from __future__ import annotations

import time
from dataclasses import dataclass

from spotdeck.db import HistoryDB, PlayRecord, infer_provider_from_uri
from spotdeck.spotify import PlaybackState, Track


@dataclass
class _ActiveSession:
    track: Track
    provider: str
    device_name: str
    context_uri: str
    started_at: float
    last_seen_at: float
    last_progress_ms: int
    accumulated_ms: int
    is_playing: bool


class ListeningTracker:
    """Tracks playback polls, detects track switches/replays & skips, logs to SQLite."""

    def __init__(
        self,
        db: HistoryDB,
        skip_threshold_seconds: float = 30.0,
        skip_threshold_ratio: float = 0.4,
        min_log_seconds: float = 5.0,
    ) -> None:
        self.db = db
        self.skip_threshold_ms = int(skip_threshold_seconds * 1000)
        self.skip_threshold_ratio = float(skip_threshold_ratio)
        self.min_log_ms = int(min_log_seconds * 1000)
        self._active: _ActiveSession | None = None

    def process_state(
        self,
        state: PlaybackState | None,
        now: float | None = None,
        *,
        provider: str = "",
    ) -> PlayRecord | None:
        """Ingest a PlaybackState snapshot; returns a PlayRecord when a play is committed."""
        ts = now if now is not None else time.time()

        if state is None or state.track is None:
            # Playback disappeared completely — commit any active play
            return self.flush(now=ts)

        track = state.track
        device_name = state.device.name if state.device else ""
        resolved_provider = (provider or "").strip().lower() or infer_provider_from_uri(
            track.uri, device_name
        )

        if self._active is None:
            if state.is_playing:
                self._active = _ActiveSession(
                    track=track,
                    provider=resolved_provider,
                    device_name=device_name,
                    context_uri=state.context_uri,
                    started_at=ts,
                    last_seen_at=ts,
                    last_progress_ms=state.progress_ms,
                    accumulated_ms=0,
                    is_playing=True,
                )
            return None

        # Same track?
        if self._active.track.id == track.id and self._active.provider == resolved_provider:
            # Detect track replay (e.g., jumped back from near end to near start)
            replayed = (
                self._active.accumulated_ms >= self.min_log_ms
                and self._active.last_progress_ms > 20_000
                and state.progress_ms < 5_000
                and state.is_playing
            )
            if replayed:
                committed = self._commit_active(ended_at=ts)
                self._active = _ActiveSession(
                    track=track,
                    provider=resolved_provider,
                    device_name=device_name,
                    context_uri=state.context_uri,
                    started_at=ts,
                    last_seen_at=ts,
                    last_progress_ms=state.progress_ms,
                    accumulated_ms=0,
                    is_playing=True,
                )
                return committed

            if self._active.is_playing and state.is_playing:
                delta_wall_ms = int(max(0.0, (ts - self._active.last_seen_at) * 1000))
                delta_prog_ms = state.progress_ms - self._active.last_progress_ms
                # Use progress delta when sensible; guard against seeks/skips
                if 0 <= delta_prog_ms <= max(delta_wall_ms + 3000, 15_000):
                    self._active.accumulated_ms += delta_prog_ms
                else:
                    self._active.accumulated_ms += min(delta_wall_ms, 30_000)
            elif self._active.is_playing and not state.is_playing:
                delta_prog_ms = max(0, state.progress_ms - self._active.last_progress_ms)
                self._active.accumulated_ms += min(delta_prog_ms, 30_000)

            self._active.last_seen_at = ts
            self._active.last_progress_ms = state.progress_ms
            self._active.is_playing = state.is_playing
            if device_name:
                self._active.device_name = device_name
            return None

        # Track changed! Account for final stretch on previous track if it was playing
        if self._active.is_playing:
            remaining_ms = max(
                0, self._active.track.duration_ms - self._active.last_progress_ms
            )
            wall_ms = int(max(0.0, (ts - self._active.last_seen_at) * 1000))
            self._active.accumulated_ms += min(remaining_ms, wall_ms)

        committed = self._commit_active(ended_at=ts)

        if state.is_playing:
            self._active = _ActiveSession(
                track=track,
                provider=resolved_provider,
                device_name=device_name,
                context_uri=state.context_uri,
                started_at=ts,
                last_seen_at=ts,
                last_progress_ms=state.progress_ms,
                accumulated_ms=0,
                is_playing=True,
            )
        else:
            self._active = None

        return committed

    def flush(self, now: float | None = None) -> PlayRecord | None:
        if self._active is None:
            return None
        ts = now if now is not None else time.time()
        committed = self._commit_active(ended_at=ts)
        self._active = None
        return committed

    def _commit_active(self, ended_at: float) -> PlayRecord | None:
        assert self._active is not None
        active = self._active
        played_ms = max(active.accumulated_ms, 0)
        if active.track.duration_ms > 0:
            played_ms = min(played_ms, active.track.duration_ms)

        if played_ms < self.min_log_ms:
            return None

        ratio = (
            played_ms / active.track.duration_ms
            if active.track.duration_ms > 0
            else 1.0
        )
        skipped = (
            played_ms < self.skip_threshold_ms and ratio < self.skip_threshold_ratio
        )

        record = PlayRecord(
            provider=active.provider,
            track_id=active.track.id,
            track_uri=active.track.uri,
            track_name=active.track.name,
            artist_name=active.track.artist_display,
            album_name=active.track.album,
            duration_ms=active.track.duration_ms,
            played_ms=played_ms,
            skipped=skipped,
            device_name=active.device_name,
            context_uri=active.context_uri,
            started_at=active.started_at,
            ended_at=ended_at,
        )
        self.db.record_play(record)
        return record
