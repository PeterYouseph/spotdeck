"""Free synced lyrics fetcher using LRCLIB + LRC parser + local JSON cache."""

from __future__ import annotations

import bisect
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from spotdeck.spotify import Track


LRCLIB_BASE = "https://lrclib.net/api"
USER_AGENT = "SpotDeck/0.1.0 (https://github.com/PeterYouseph/spotdeck)"
LRC_TAG_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?\]")


@dataclass
class LyricLine:
    time_ms: int
    text: str


@dataclass
class LyricsResult:
    track_id: str
    synced: list[LyricLine] = field(default_factory=list)
    plain: str = ""
    instrumental: bool = False
    source: str = "lrclib"

    @property
    def has_synced(self) -> bool:
        return len(self.synced) > 0

    def active_index(self, position_ms: int) -> int:
        if not self.synced:
            return -1
        times = [line.time_ms for line in self.synced]
        idx = bisect.bisect_right(times, position_ms) - 1
        return max(0, idx) if idx >= 0 else -1


def parse_lrc(lrc_text: str) -> list[LyricLine]:
    lines: list[LyricLine] = []
    for raw_line in lrc_text.splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        # Support multi-timestamp lines like [00:12.00][01:02.50]Chorus
        matches = list(LRC_TAG_RE.finditer(raw_line))
        if not matches:
            continue
        text = LRC_TAG_RE.sub("", raw_line).strip()
        for m in matches:
            minutes = int(m.group(1))
            seconds = int(m.group(2))
            frac = m.group(3) or "0"
            if len(frac) == 1:
                ms = int(frac) * 100
            elif len(frac) == 2:
                ms = int(frac) * 10
            else:
                ms = int(frac[:3])
            total_ms = (minutes * 60 + seconds) * 1000 + ms
            lines.append(LyricLine(time_ms=total_ms, text=text))
    lines.sort(key=lambda item: item.time_ms)
    return lines


DEMO_LYRICS: dict[str, str] = {
    "demo_1": """
[00:00.00] ♪ Neon synth intro ♪
[00:08.50] Terminal glowing at two in the night
[00:15.20] Zero warnings, tests are green and bright
[00:22.00] Midnight compile on a WSL screen
[00:29.40] Bassline humming through the dev machine
[00:37.00] Every commit lands clean and fast
[00:44.50] Building cool apps built to last
[00:52.00] ♪ Synth solo ♪
""",
    "demo_2": """
[00:00.00] ♪ Warm Rhodes chords ♪
[00:10.00] Lo-fi beats while the daemon runs
[00:18.00] Logging every track until the morning comes
[00:26.50] No cloud bill, just SQLite on disk
[00:34.00] Smooth flow state, zero risk
""",
    "demo_3": """
[00:00.00] ♪ Upbeat guitar riff ♪
[00:07.00] Pipeline turns from yellow to green!
[00:14.00] Cleanest deploy you have ever seen
[00:21.50] Ship it live, take a five minute break
[00:29.00] Celebrate the wins you make
""",
}


class LyricsProvider:
    """Fetches and caches synced/plain lyrics from LRCLIB (free, no auth)."""

    def __init__(self, cache_dir: Path, demo_mode: bool = False) -> None:
        self.cache_dir = cache_dir / "lyrics"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.demo_mode = demo_mode
        self._mem: dict[str, LyricsResult] = {}

    def _cache_file(self, track: Track) -> Path:
        key = hashlib.sha256(
            f"{track.id}|{track.name}|{track.artist_display}".encode("utf-8")
        ).hexdigest()[:20]
        return self.cache_dir / f"{key}.json"

    def get_lyrics(self, track: Track) -> LyricsResult:
        if track.id in self._mem:
            return self._mem[track.id]

        if self.demo_mode or track.id.startswith("demo_"):
            raw_lrc = DEMO_LYRICS.get(
                track.id,
                "[00:00.00] ♪ Instrumental Focus Groove ♪\n[00:15.00] Enjoy the flow state in SpotDeck!",
            )
            res = LyricsResult(
                track_id=track.id,
                synced=parse_lrc(raw_lrc),
                plain=raw_lrc.strip(),
                source="demo",
            )
            self._mem[track.id] = res
            return res

        cache_path = self._cache_file(track)
        if cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                res = self._from_payload(track.id, cached, source="cache")
                self._mem[track.id] = res
                return res
            except (OSError, ValueError):
                pass

        payload = self._fetch_from_lrclib(track)
        if payload is not None:
            try:
                cache_path.write_text(json.dumps(payload), encoding="utf-8")
            except OSError:
                pass
            res = self._from_payload(track.id, payload, source="lrclib")
        else:
            res = LyricsResult(track_id=track.id, source="none")

        self._mem[track.id] = res
        return res

    def _from_payload(
        self, track_id: str, payload: dict, source: str
    ) -> LyricsResult:
        synced_raw = payload.get("syncedLyrics") or ""
        plain_raw = payload.get("plainLyrics") or ""
        instrumental = bool(payload.get("instrumental", False))
        return LyricsResult(
            track_id=track_id,
            synced=parse_lrc(synced_raw) if synced_raw else [],
            plain=plain_raw,
            instrumental=instrumental,
            source=source,
        )

    def _fetch_from_lrclib(self, track: Track) -> dict | None:
        headers = {"User-Agent": USER_AGENT}
        primary_artist = track.artists[0] if track.artists else ""
        params = {
            "track_name": track.name,
            "artist_name": primary_artist,
        }
        if track.album:
            params["album_name"] = track.album
        if track.duration_ms > 0:
            params["duration"] = str(max(1, round(track.duration_ms / 1000)))

        try:
            with httpx.Client(timeout=6.0, headers=headers) as client:
                resp = client.get(f"{LRCLIB_BASE}/get", params=params)
                if resp.status_code == 200:
                    return resp.json()
                # Fallback to fuzzy search if exact match returns 404
                search_resp = client.get(
                    f"{LRCLIB_BASE}/search",
                    params={"q": f"{track.name} {primary_artist}".strip()},
                )
                if search_resp.status_code == 200:
                    results = search_resp.json()
                    if isinstance(results, list) and results:
                        # Prefer first entry that has syncedLyrics
                        for item in results:
                            if isinstance(item, dict) and item.get("syncedLyrics"):
                                return item
                        if isinstance(results[0], dict):
                            return results[0]
        except httpx.HTTPError:
            return None
        return None
