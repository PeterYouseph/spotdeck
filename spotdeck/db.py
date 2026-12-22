"""SQLite storage and analytics for SpotDeck ('Own Your Wrapped' local tracker)."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS plays (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL DEFAULT 'spotify',
    track_id TEXT NOT NULL,
    track_uri TEXT NOT NULL,
    track_name TEXT NOT NULL,
    artist_name TEXT NOT NULL,
    album_name TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    played_ms INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    device_name TEXT NOT NULL DEFAULT '',
    context_uri TEXT NOT NULL DEFAULT '',
    started_at REAL NOT NULL,
    ended_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_plays_started_at ON plays(started_at);
CREATE INDEX IF NOT EXISTS idx_plays_track_id ON plays(track_id);
CREATE INDEX IF NOT EXISTS idx_plays_artist ON plays(artist_name);

CREATE TABLE IF NOT EXISTS archive_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_playlist TEXT NOT NULL,
    archive_playlist TEXT NOT NULL,
    added_count INTEGER NOT NULL,
    total_source_tracks INTEGER NOT NULL,
    ran_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS flow_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phase TEXT NOT NULL,
    planned_minutes INTEGER NOT NULL,
    completed INTEGER NOT NULL DEFAULT 1,
    started_at REAL NOT NULL,
    ended_at REAL NOT NULL
);
"""


def infer_provider_from_uri(track_uri: str, device_name: str = "") -> str:
    """Infer canonical provider ID from a track URI or device name."""
    uri = (track_uri or "").strip().lower()
    if uri.startswith("spotify:"):
        return "spotify"
    if uri.startswith("audius:"):
        return "audius"
    if uri.startswith("radio:"):
        return "radio"
    if uri.startswith("local:"):
        return "local"
    if uri.startswith("youtube:"):
        return "youtube"
    if uri.startswith("archive:"):
        return "archive"
    if uri.startswith("subsonic:"):
        return "subsonic"
    if uri.startswith("jellyfin:"):
        return "jellyfin"
    dev = (device_name or "").strip().lower()
    for candidate in ("audius", "radio", "local", "youtube", "archive", "subsonic", "jellyfin"):
        if candidate in dev:
            return candidate
    return "spotify"


@dataclass
class PlayRecord:
    track_id: str
    track_uri: str
    track_name: str
    artist_name: str
    album_name: str
    duration_ms: int
    played_ms: int
    skipped: bool
    device_name: str
    context_uri: str
    started_at: float
    ended_at: float
    provider: str = ""


@dataclass
class StatsSummary:
    days: int | None
    total_plays: int
    completed_plays: int
    skipped_plays: int
    skip_rate_pct: float
    total_minutes: float
    unique_tracks: int
    unique_artists: int
    current_streak_days: int
    longest_streak_days: int
    top_tracks: list[tuple[str, str, int, float]]  # (track_name, artist, plays, minutes)
    top_artists: list[tuple[str, int, float]]  # (artist, plays, minutes)
    hourly_counts: list[int]  # length 24 (local hour 0..23)
    recent_plays: list[dict[str, Any]]
    flow_focus_sessions: int
    flow_focus_minutes: int
    provider_filter: str | None = None
    provider_breakdown: list[tuple[str, int, float]] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.provider_breakdown is None:
            self.provider_breakdown = []


class HistoryDB:
    """Thread-safe lightweight SQLite wrapper for listening history & analytics."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.executescript(SCHEMA_SQL)
            # Idempotent migration for pre-multi-provider history.db files
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(plays)").fetchall()
            }
            if "provider" not in cols:
                conn.execute(
                    "ALTER TABLE plays ADD COLUMN provider TEXT NOT NULL DEFAULT ''"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_plays_provider ON plays(provider)"
            )
            missing = conn.execute(
                "SELECT id, track_uri, device_name FROM plays WHERE provider = ''"
            ).fetchall()
            if missing:
                conn.executemany(
                    "UPDATE plays SET provider = ? WHERE id = ?",
                    [
                        (
                            infer_provider_from_uri(str(r["track_uri"]), str(r["device_name"])),
                            int(r["id"]),
                        )
                        for r in missing
                    ],
                )

    def record_play(self, play: PlayRecord) -> int:
        provider = (play.provider or "").strip().lower() or infer_provider_from_uri(
            play.track_uri, play.device_name
        )
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                """
                INSERT INTO plays (
                    provider, track_id, track_uri, track_name, artist_name, album_name,
                    duration_ms, played_ms, skipped, device_name, context_uri,
                    started_at, ended_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    provider,
                    play.track_id,
                    play.track_uri,
                    play.track_name,
                    play.artist_name,
                    play.album_name,
                    int(play.duration_ms),
                    int(play.played_ms),
                    1 if play.skipped else 0,
                    play.device_name,
                    play.context_uri,
                    float(play.started_at),
                    float(play.ended_at),
                ),
            )
            return int(cur.lastrowid or 0)

    def record_archive_run(
        self,
        source_playlist: str,
        archive_playlist: str,
        added_count: int,
        total_source_tracks: int,
        ran_at: float | None = None,
    ) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO archive_runs (
                    source_playlist, archive_playlist, added_count,
                    total_source_tracks, ran_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    source_playlist,
                    archive_playlist,
                    int(added_count),
                    int(total_source_tracks),
                    float(ran_at or time.time()),
                ),
            )

    def get_recent_archive_runs(self, limit: int = 5) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT source_playlist, archive_playlist, added_count,
                       total_source_tracks, ran_at
                FROM archive_runs
                ORDER BY ran_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def record_flow_session(
        self,
        phase: str,
        planned_minutes: int,
        completed: bool,
        started_at: float,
        ended_at: float,
    ) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO flow_sessions (
                    phase, planned_minutes, completed, started_at, ended_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    phase,
                    int(planned_minutes),
                    1 if completed else 0,
                    float(started_at),
                    float(ended_at),
                ),
            )

    def get_stats(
        self,
        days: int | None = 30,
        top_n: int = 8,
        provider: str | None = None,
    ) -> StatsSummary:
        cutoff = time.time() - (days * 86400) if days is not None else 0.0
        prov_filter = (provider or "").strip().lower()
        if prov_filter in ("", "all"):
            prov_filter = ""

        where_clause = "WHERE started_at >= ?"
        where_params: tuple[Any, ...] = (cutoff,)
        if prov_filter:
            where_clause += " AND provider = ?"
            where_params = (cutoff, prov_filter)

        with closing(self._connect()) as conn:
            totals = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_plays,
                    SUM(CASE WHEN skipped = 0 THEN 1 ELSE 0 END) AS completed_plays,
                    SUM(CASE WHEN skipped = 1 THEN 1 ELSE 0 END) AS skipped_plays,
                    COALESCE(SUM(played_ms), 0) AS total_ms,
                    COUNT(DISTINCT LOWER(TRIM(track_name)) || '||' || LOWER(TRIM(artist_name))) AS unique_tracks,
                    COUNT(DISTINCT LOWER(TRIM(artist_name))) AS unique_artists
                FROM plays
                {where_clause}
                """,
                where_params,
            ).fetchone()

            total_plays = int(totals["total_plays"] or 0)
            completed_plays = int(totals["completed_plays"] or 0)
            skipped_plays = int(totals["skipped_plays"] or 0)
            skip_rate = (skipped_plays / total_plays * 100.0) if total_plays else 0.0
            total_minutes = round(float(totals["total_ms"] or 0) / 60000.0, 1)

            # Canonical track linking across providers by normalized (track_name, artist_name)
            top_track_rows = conn.execute(
                f"""
                SELECT MIN(track_name) AS track_name,
                       MIN(artist_name) AS artist_name,
                       COUNT(*) AS cnt,
                       COALESCE(SUM(played_ms), 0) / 60000.0 AS mins
                FROM plays
                {where_clause}
                GROUP BY LOWER(TRIM(track_name)), LOWER(TRIM(artist_name))
                ORDER BY cnt DESC, mins DESC
                LIMIT ?
                """,
                (*where_params, top_n),
            ).fetchall()
            top_tracks = [
                (r["track_name"], r["artist_name"], int(r["cnt"]), round(float(r["mins"]), 1))
                for r in top_track_rows
            ]

            top_artist_rows = conn.execute(
                f"""
                SELECT MIN(artist_name) AS artist_name,
                       COUNT(*) AS cnt,
                       COALESCE(SUM(played_ms), 0) / 60000.0 AS mins
                FROM plays
                {where_clause}
                GROUP BY LOWER(TRIM(artist_name))
                ORDER BY cnt DESC, mins DESC
                LIMIT ?
                """,
                (*where_params, top_n),
            ).fetchall()
            top_artists = [
                (r["artist_name"], int(r["cnt"]), round(float(r["mins"]), 1))
                for r in top_artist_rows
            ]

            # Service breakdown across all providers within the same time window
            prov_rows = conn.execute(
                """
                SELECT provider, COUNT(*) AS cnt,
                       COALESCE(SUM(played_ms), 0) / 60000.0 AS mins
                FROM plays
                WHERE started_at >= ?
                GROUP BY provider
                ORDER BY cnt DESC, mins DESC
                """,
                (cutoff,),
            ).fetchall()
            provider_breakdown = [
                (str(r["provider"] or "spotify"), int(r["cnt"]), round(float(r["mins"]), 1))
                for r in prov_rows
            ]

            all_timestamps = [
                float(r["started_at"])
                for r in conn.execute(
                    f"SELECT started_at FROM plays {where_clause}", where_params
                ).fetchall()
            ]
            hourly = [0] * 24
            for ts in all_timestamps:
                hour = datetime.fromtimestamp(ts).hour
                hourly[hour] += 1

            # Streaks computed over recorded history (filtered if provider specified)
            if prov_filter:
                all_day_rows = conn.execute(
                    "SELECT started_at FROM plays WHERE provider = ?", (prov_filter,)
                ).fetchall()
            else:
                all_day_rows = conn.execute("SELECT started_at FROM plays").fetchall()
            active_days = sorted(
                {datetime.fromtimestamp(float(r["started_at"])).date() for r in all_day_rows}
            )
            current_streak, longest_streak = _compute_streaks(active_days)

            recent_where = "WHERE provider = ?" if prov_filter else ""
            recent_params: tuple[Any, ...] = (prov_filter,) if prov_filter else ()
            recent_rows = conn.execute(
                f"""
                SELECT provider, track_name, artist_name, played_ms, duration_ms,
                       skipped, device_name, started_at
                FROM plays
                {recent_where}
                ORDER BY started_at DESC
                LIMIT 15
                """,
                recent_params,
            ).fetchall()
            recent_plays = [dict(r) for r in recent_rows]

            flow_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt, COALESCE(SUM(planned_minutes), 0) AS mins
                FROM flow_sessions
                WHERE phase = 'focus' AND completed = 1 AND started_at >= ?
                """,
                (cutoff,),
            ).fetchone()

        return StatsSummary(
            days=days,
            total_plays=total_plays,
            completed_plays=completed_plays,
            skipped_plays=skipped_plays,
            skip_rate_pct=round(skip_rate, 1),
            total_minutes=total_minutes,
            unique_tracks=int(totals["unique_tracks"] or 0),
            unique_artists=int(totals["unique_artists"] or 0),
            current_streak_days=current_streak,
            longest_streak_days=longest_streak,
            top_tracks=top_tracks,
            top_artists=top_artists,
            hourly_counts=hourly,
            recent_plays=recent_plays,
            flow_focus_sessions=int(flow_row["cnt"] or 0),
            flow_focus_minutes=int(flow_row["mins"] or 0),
            provider_filter=prov_filter or None,
            provider_breakdown=provider_breakdown,
        )

    def seed_demo_data_if_empty(self) -> int:
        """Populate realistic sample history when exploring --demo on a fresh DB."""
        with closing(self._connect()) as conn:
            count = conn.execute("SELECT COUNT(*) FROM plays").fetchone()[0]
            if count > 0:
                return 0

        now = time.time()
        samples = [
            ("demo_1", "Midnight Compile", "Neon Synthwave", "WSL Nights", 214_000, 210_000, False, 0.2),
            ("demo_2", "Lo-Fi Kernel Panic", "Chill Daemon, Bitcrusher", "Deep Work Vol. 2", 192_000, 189_000, False, 0.5),
            ("demo_1", "Midnight Compile", "Neon Synthwave", "WSL Nights", 214_000, 214_000, False, 1.1),
            ("demo_3", "Green Build Anthem", "CI/CD Collective", "Ship It", 185_000, 180_000, False, 1.4),
            ("demo_4", "Coffee Break Bossa", "Espresso Trio", "Pomodoro Sessions", 168_000, 18_000, True, 2.0),
            ("demo_5", "Async Await Dreams", "Event Loop", "Concurrency", 230_000, 226_000, False, 2.2),
            ("demo_2", "Lo-Fi Kernel Panic", "Chill Daemon, Bitcrusher", "Deep Work Vol. 2", 192_000, 190_000, False, 3.0),
            ("demo_1", "Midnight Compile", "Neon Synthwave", "WSL Nights", 214_000, 200_000, False, 25.0),
            ("demo_5", "Async Await Dreams", "Event Loop", "Concurrency", 230_000, 220_000, False, 49.0),
        ]
        for tid, name, artist, album, dur, played, skipped, hours_ago in samples:
            started = now - hours_ago * 3600
            self.record_play(
                PlayRecord(
                    track_id=tid,
                    track_uri=f"spotify:track:{tid}",
                    track_name=name,
                    artist_name=artist,
                    album_name=album,
                    duration_ms=dur,
                    played_ms=played,
                    skipped=skipped,
                    device_name="Windows Desktop Spotify",
                    context_uri="spotify:playlist:pl_focus",
                    started_at=started,
                    ended_at=started + played / 1000.0,
                )
            )
        self.record_flow_session("focus", 25, True, now - 3600, now - 2100)
        return len(samples)


def _compute_streaks(active_days: list[Any]) -> tuple[int, int]:
    if not active_days:
        return 0, 0
    longest = 1
    run = 1
    for i in range(1, len(active_days)):
        if (active_days[i] - active_days[i - 1]).days == 1:
            run += 1
            longest = max(longest, run)
        else:
            run = 1

    today = datetime.now(timezone.utc).astimezone().date()
    yesterday = today - timedelta(days=1)
    if active_days[-1] not in (today, yesterday):
        current = 0
    else:
        current = 1
        for i in range(len(active_days) - 1, 0, -1):
            if (active_days[i] - active_days[i - 1]).days == 1:
                current += 1
            else:
                break
    return current, longest
