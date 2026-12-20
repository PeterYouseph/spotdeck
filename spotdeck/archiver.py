"""Weekly Playlist Archiver: deduplicated snapshots (e.g., Discover Weekly -> Archive)."""

from __future__ import annotations

from dataclasses import dataclass

from spotdeck.db import HistoryDB
from spotdeck.spotify import Playlist, SpotifyClientProtocol


@dataclass
class ArchiveResult:
    source_name: str
    archive_name: str
    archive_playlist_id: str
    total_source_tracks: int
    added_count: int
    skipped_duplicates: int
    created_new_playlist: bool


def _find_playlist(playlists: list[Playlist], name_or_id: str) -> Playlist | None:
    needle = name_or_id.strip().lower()
    if not needle:
        return None
    for pl in playlists:
        if pl.id.lower() == needle or pl.uri.lower() == needle or pl.name.lower() == needle:
            return pl
    for pl in playlists:
        if needle in pl.name.lower():
            return pl
    return None


def archive_playlist(
    client: SpotifyClientProtocol,
    source_name: str,
    archive_name: str,
    db: HistoryDB | None = None,
) -> ArchiveResult:
    """Copy all tracks from `source_name` into `archive_name`, skipping duplicates."""
    playlists = client.get_user_playlists(limit=100)
    source = _find_playlist(playlists, source_name)
    if source is None:
        raise ValueError(
            f"Source playlist '{source_name}' not found in your Spotify library. "
            "Make sure you follow/save it so it appears in your playlists."
        )

    source_tracks = client.get_playlist_tracks(source.id)
    archive = _find_playlist(playlists, archive_name)
    created_new = False

    if archive is None:
        archive = client.create_playlist(
            name=archive_name,
            description=f"Auto-archived from {source.name} by SpotDeck.",
            public=False,
        )
        existing_uris: set[str] = set()
        created_new = True
    else:
        existing_tracks = client.get_playlist_tracks(archive.id)
        existing_uris = {t.uri for t in existing_tracks if t.uri}

    new_uris: list[str] = []
    seen_in_source: set[str] = set()
    for track in source_tracks:
        if not track.uri or track.uri in seen_in_source:
            continue
        seen_in_source.add(track.uri)
        if track.uri not in existing_uris:
            new_uris.append(track.uri)

    if new_uris:
        client.add_items_to_playlist(archive.id, new_uris)

    if db is not None:
        db.record_archive_run(
            source_playlist=source.name,
            archive_playlist=archive.name,
            added_count=len(new_uris),
            total_source_tracks=len(source_tracks),
        )

    return ArchiveResult(
        source_name=source.name,
        archive_name=archive.name,
        archive_playlist_id=archive.id,
        total_source_tracks=len(source_tracks),
        added_count=len(new_uris),
        skipped_duplicates=len(seen_in_source) - len(new_uris),
        created_new_playlist=created_new,
    )


def format_cron_line(
    spotdeck_bin: str = "spotdeck",
    source_name: str = "Discover Weekly",
    archive_name: str = "Discover Weekly Archive",
) -> str:
    """Return a Monday 09:00 cron line to archive playlists automatically."""
    return (
        f'0 9 * * 1 {spotdeck_bin} archive --source "{source_name}" '
        f'--target "{archive_name}" >> ~/.local/share/spotdeck/archiver.log 2>&1'
    )
