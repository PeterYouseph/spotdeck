"""Playlist Power-Tools: deduplicate, sort, merge, and lyric quote bookmarking."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from spotdeck.archiver import _find_playlist
from spotdeck.spotify import SpotifyClientProtocol, Track


@dataclass
class DedupeResult:
    playlist_name: str
    original_count: int
    unique_count: int
    removed_count: int


@dataclass
class SortResult:
    playlist_name: str
    sort_by: str
    track_count: int


@dataclass
class MergeResult:
    source_a: str
    source_b: str
    target_name: str
    total_unique_tracks: int


def deduplicate_playlist(
    client: SpotifyClientProtocol, playlist_name: str
) -> DedupeResult:
    """Remove duplicate track URIs from a playlist while preserving original order."""
    playlists = client.get_user_playlists(limit=100)
    pl = _find_playlist(playlists, playlist_name)
    if pl is None:
        raise ValueError(f"Playlist '{playlist_name}' not found.")

    tracks = client.get_playlist_tracks(pl.id)
    seen: set[str] = set()
    unique_uris: list[str] = []
    for track in tracks:
        if track.uri and track.uri not in seen:
            seen.add(track.uri)
            unique_uris.append(track.uri)

    removed = len(tracks) - len(unique_uris)
    if removed > 0:
        client.replace_playlist_items(pl.id, unique_uris)

    return DedupeResult(
        playlist_name=pl.name,
        original_count=len(tracks),
        unique_count=len(unique_uris),
        removed_count=removed,
    )


def sort_playlist(
    client: SpotifyClientProtocol,
    playlist_name: str,
    *,
    by: str = "release_date",
    reverse: bool = False,
) -> SortResult:
    """Sort a playlist in-place by 'release_date', 'artist', 'name', or 'duration'."""
    if by not in ("release_date", "artist", "name", "duration"):
        raise ValueError(f"Unsupported sort key '{by}'.")

    playlists = client.get_user_playlists(limit=100)
    pl = _find_playlist(playlists, playlist_name)
    if pl is None:
        raise ValueError(f"Playlist '{playlist_name}' not found.")

    tracks = client.get_playlist_tracks(pl.id)

    def _sort_key(t: Track) -> tuple[str | int, str]:
        if by == "release_date":
            return (t.release_date or "0000-00-00", t.name.lower())
        if by == "artist":
            return (t.artist_display.lower(), t.name.lower())
        if by == "duration":
            return (t.duration_ms, t.name.lower())
        return (t.name.lower(), t.artist_display.lower())

    ordered = sorted(tracks, key=_sort_key, reverse=reverse)
    client.replace_playlist_items(pl.id, [t.uri for t in ordered if t.uri])

    return SortResult(
        playlist_name=pl.name,
        sort_by=by,
        track_count=len(ordered),
    )


def merge_playlists(
    client: SpotifyClientProtocol,
    source_a: str,
    source_b: str,
    target_name: str,
) -> MergeResult:
    """Merge two playlists into a deduplicated target playlist (creating it if needed)."""
    playlists = client.get_user_playlists(limit=100)
    pl_a = _find_playlist(playlists, source_a)
    pl_b = _find_playlist(playlists, source_b)
    if pl_a is None:
        raise ValueError(f"Source playlist '{source_a}' not found.")
    if pl_b is None:
        raise ValueError(f"Source playlist '{source_b}' not found.")

    tracks_a = client.get_playlist_tracks(pl_a.id)
    tracks_b = client.get_playlist_tracks(pl_b.id)

    seen: set[str] = set()
    merged_uris: list[str] = []
    for t in [*tracks_a, *tracks_b]:
        if t.uri and t.uri not in seen:
            seen.add(t.uri)
            merged_uris.append(t.uri)

    target = _find_playlist(playlists, target_name)
    if target is None:
        target = client.create_playlist(
            name=target_name,
            description=f"Merged from '{pl_a.name}' + '{pl_b.name}' by SpotDeck.",
            public=False,
        )
        if merged_uris:
            client.add_items_to_playlist(target.id, merged_uris)
    else:
        client.replace_playlist_items(target.id, merged_uris)

    return MergeResult(
        source_a=pl_a.name,
        source_b=pl_b.name,
        target_name=target.name,
        total_unique_tracks=len(merged_uris),
    )


def bookmark_lyric_quote(
    quotes_path: Path,
    track: Track,
    position_ms: int,
    lyric_line: str = "",
) -> Path:
    """Append a Markdown timestamped lyric quote bookmark to disk."""
    quotes_path.parent.mkdir(parents=True, exist_ok=True)
    if not quotes_path.exists():
        quotes_path.write_text("# SpotDeck Saved Lyric Quotes\n\n", encoding="utf-8")

    total_sec = max(0, position_ms // 1000)
    mm, ss = divmod(total_sec, 60)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    quote_body = lyric_line.strip() or "(Timestamp bookmark)"
    entry = (
        f"- **[{mm:02d}:{ss:02d}]** \"{quote_body}\" — "
        f"*{track.name}* by {track.artist_display} (`{now_str}`)\n"
    )
    with open(quotes_path, "a", encoding="utf-8") as fh:
        fh.write(entry)
    return quotes_path


def copy_to_clipboard(text: str) -> bool:
    """Copy text to the system clipboard across WSL, Linux (Wayland/X11), macOS, and Windows."""
    candidates: list[list[str]] = []
    if os.environ.get("WSL_DISTRO_NAME"):
        candidates.append(["clip.exe"])
    candidates.extend(
        [
            ["wl-copy"],
            ["xclip", "-selection", "clipboard"],
            ["xsel", "--clipboard", "--input"],
            ["pbcopy"],
            ["clip"],
        ]
    )
    for cmd in candidates:
        if shutil.which(cmd[0]):
            try:
                proc = subprocess.run(
                    cmd,
                    input=text.encode("utf-8"),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    check=False,
                )
                if proc.returncode == 0:
                    return True
            except OSError:
                continue
    return False
