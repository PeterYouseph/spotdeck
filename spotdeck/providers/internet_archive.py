"""Free open Internet Archive Audio client (archive.org live concerts, DJ sets & netlabels)."""

from __future__ import annotations

import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

from spotdeck.providers.base import DirectAudioClientBase
from spotdeck.spotify import Device, PlaybackState, Playlist, SpotifyAPIError, Track
from spotdeck.webplayer import WebPlayerServer

ARCHIVE_BASE = "https://archive.org"

ARCHIVE_COLLECTIONS: tuple[tuple[str, str, str], ...] = (
    ("archive:col:netlabels", "Archive.org Netlabels (Indie/Electronic)", "collection:netlabels"),
    ("archive:col:etree", "Live Music Archive (Concerts)", "collection:etree"),
    ("archive:col:audio_music", "Open Audio Music & DJ Sets", "collection:audio_music"),
    ("archive:col:78rpm", "Vintage Jazz & 78rpm Recordings", "collection:georgeblood"),
)


def _doc_to_track(doc: dict[str, Any]) -> Track:
    ident = str(doc.get("identifier") or "")
    title = str(doc.get("title") or ident or "Archive Recording")
    creator_raw = doc.get("creator")
    if isinstance(creator_raw, list):
        artists = [str(c) for c in creator_raw if c]
    elif creator_raw:
        artists = [str(creator_raw)]
    else:
        artists = ["Internet Archive"]
    date_str = str(doc.get("date") or doc.get("year") or "")[:10]
    col_raw = doc.get("collection")
    col = str(col_raw[0] if isinstance(col_raw, list) and col_raw else (col_raw or "archive.org"))
    return Track(
        id=ident,
        uri=f"archive:item:{ident}" if ident else "",
        name=title,
        artists=artists,
        album=col,
        duration_ms=0,
        image_url=f"{ARCHIVE_BASE}/services/img/{ident}" if ident else "",
        release_date=date_str,
        album_id=ident,
        permalink_url=f"{ARCHIVE_BASE}/details/{ident}" if ident else "",
    )


def _parse_archive_length_ms(raw_len: Any) -> int:
    if not raw_len:
        return 0
    s = str(raw_len).strip()
    if ":" in s:
        parts = s.split(":")
        try:
            secs = 0.0
            for p in parts:
                secs = secs * 60.0 + float(p)
            return max(0, int(secs * 1000))
        except ValueError:
            return 0
    try:
        return max(0, int(float(s) * 1000))
    except ValueError:
        return 0


class InternetArchiveClient(DirectAudioClientBase):
    """Free open archive.org Audio client (zero API key, direct MP3/OGG/FLAC streaming)."""

    provider_name = "archive"
    device_prefix = "archive"
    display_label = "Internet Archive"

    def __init__(
        self,
        *,
        library_path: Path | None = None,
        web_player: WebPlayerServer | None = None,
        audio_backend: str = "web_speaker",
        mpv_binary: str = "mpv",
        timeout: float = 12.0,
    ) -> None:
        super().__init__(
            library_path=library_path,
            web_player=web_player,
            audio_backend=audio_backend,
            mpv_binary=mpv_binary,
        )
        self._file_urls: dict[str, str] = {}
        self._http = httpx.Client(
            base_url=ARCHIVE_BASE,
            timeout=timeout,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        )

    def close(self) -> None:
        super().close()
        self._http.close()

    def _search_docs(self, lucene_q: str, rows: int = 15) -> list[Track]:
        resp = self._http.get(
            "/advancedsearch.php",
            params={
                "q": f"({lucene_q}) AND mediatype:audio",
                "fl[]": ["identifier", "title", "creator", "date", "year", "collection"],
                "sort[]": "downloads desc",
                "rows": rows,
                "page": 1,
                "output": "json",
            },
        )
        if resp.status_code >= 400:
            raise SpotifyAPIError(resp.status_code, f"Internet Archive error ({resp.status_code})")
        docs = ((resp.json() or {}).get("response") or {}).get("docs") or []
        tracks = [_doc_to_track(d) for d in docs if isinstance(d, dict) and d.get("identifier")]
        self._remember_tracks(tracks)
        return tracks

    def _fetch_item_audio_tracks(self, identifier: str) -> list[Track]:
        resp = self._http.get(f"/metadata/{identifier}")
        if resp.status_code >= 400:
            raise SpotifyAPIError(resp.status_code, f"Archive metadata unavailable for '{identifier}'")
        data = resp.json() or {}
        meta = data.get("metadata") or {}
        album = str(meta.get("title") or identifier)
        creator_raw = meta.get("creator")
        artist = (
            str(creator_raw[0])
            if isinstance(creator_raw, list) and creator_raw
            else str(creator_raw or "Internet Archive")
        )
        files = data.get("files") or []
        audio_files: list[dict[str, Any]] = []
        for f in files:
            if not isinstance(f, dict):
                continue
            fname = str(f.get("name") or "")
            low = fname.lower()
            if low.endswith((".mp3", ".ogg", ".flac", ".m4a")):
                audio_files.append(f)

        # Prefer MP3 derivatives first for universal Web Speaker + mpv compatibility
        mp3s = [f for f in audio_files if str(f.get("name") or "").lower().endswith(".mp3")]
        chosen = mp3s or audio_files
        tracks: list[Track] = []
        for f in chosen[:30]:
            fname = str(f.get("name") or "")
            tid = f"{identifier}/{fname}"
            encoded_name = urllib.parse.quote(fname, safe="/")
            url = f"{ARCHIVE_BASE}/download/{identifier}/{encoded_name}"
            self._file_urls[tid] = url
            track = Track(
                id=tid,
                uri=f"archive:file:{tid}",
                name=str(f.get("title") or Path(fname).stem),
                artists=[str(f.get("creator") or artist)],
                album=album,
                duration_ms=_parse_archive_length_ms(f.get("length")),
                image_url=f"{ARCHIVE_BASE}/services/img/{identifier}",
                album_id=identifier,
                permalink_url=f"{ARCHIVE_BASE}/details/{identifier}",
            )
            tracks.append(track)
        self._remember_tracks(tracks)
        return tracks

    def _resolve_stream_url(self, track: Track) -> str:
        if track.id in self._file_urls:
            return self._file_urls[track.id]
        # Track is a top-level archive identifier -> resolve its audio tracks and queue the rest!
        ident = track.album_id or track.id.split("/", 1)[0]
        item_tracks = self._fetch_item_audio_tracks(ident)
        if not item_tracks:
            raise SpotifyAPIError(404, f"No streamable MP3/OGG/FLAC files found in '{ident}'")
        if track.id in self._file_urls:
            return self._file_urls[track.id]
        # Queue subsequent tracks from the same recording
        if len(item_tracks) > 1:
            self._queue = list(item_tracks[1:]) + self._queue
        return self._file_urls[item_tracks[0].id]

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        q = query.strip() or "collection:netlabels"
        return self._search_docs(q, rows=max(1, min(30, int(limit))))

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        playlists: list[Playlist] = [
            Playlist(
                id=cid,
                uri=cid,
                name=label,
                owner="archive.org",
                total_tracks=20,
                public=True,
                description=f"Internet Archive collection ({q}).",
            )
            for cid, label, q in ARCHIVE_COLLECTIONS
        ]
        for pl, _ in self._local_playlists.values():
            playlists.append(pl)
        return playlists[:limit]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        for cid, _label, q in ARCHIVE_COLLECTIONS:
            if playlist_id == cid:
                return self._search_docs(q, rows=20)
        return super().get_playlist_tracks(playlist_id)

    def get_album_tracks(self, album_id: str) -> list[Track]:
        if not album_id:
            return []
        return self._fetch_item_audio_tracks(album_id)


class DemoInternetArchiveClient:
    """Offline Internet Archive simulator for `--demo` mode."""

    provider_name = "archive"

    def __init__(self) -> None:
        self._tracks = [
            Track("arc_1", "archive:item:arc_1", "Grateful Dead Live 1977 (SBD)", ["Grateful Dead"], "etree", 342_000, album_id="arc_1", permalink_url="https://archive.org/details/arc_1"),
            Track("arc_2", "archive:item:arc_2", "Netlabel Ambient Compilation Vol. 4", ["Open Sound Netlabel"], "netlabels", 268_000, album_id="arc_2", permalink_url="https://archive.org/details/arc_2"),
        ]
        self._saved: set[str] = {"arc_1"}
        self._devices = [
            Device("archive_web_speaker", "Internet Archive Web Speaker", "Computer", True, 80),
            Device("archive_mpv", "Internet Archive Local (mpv)", "Speaker", False, 80),
        ]
        self._idx = 0
        self._is_playing = True
        self._progress_ms = 10_000
        self._queue: list[Track] = [self._tracks[1]]

    def get_playback(self) -> PlaybackState | None:
        return PlaybackState(
            is_playing=self._is_playing,
            progress_ms=self._progress_ms,
            track=self._tracks[self._idx],
            device=next((d for d in self._devices if d.is_active), self._devices[0]),
            fetched_at=time.time(),
        )

    def get_devices(self) -> list[Device]:
        return list(self._devices)

    def transfer_playback(self, device_id: str, play: bool = True) -> None:
        for d in self._devices:
            d.is_active = d.id == device_id

    def play(self, context_uri: str | None = None, uris: list[str] | None = None, device_id: str | None = None) -> None:
        self._is_playing = True

    def pause(self, device_id: str | None = None) -> None:
        self._is_playing = False

    def next_track(self) -> None:
        self._idx = (self._idx + 1) % len(self._tracks)

    def previous_track(self) -> None:
        self._idx = (self._idx - 1) % len(self._tracks)

    def seek(self, position_ms: int) -> None:
        self._progress_ms = max(0, position_ms)

    def set_volume(self, volume_percent: int) -> None:
        for d in self._devices:
            d.volume_percent = max(0, min(100, int(volume_percent)))

    def set_shuffle(self, state: bool) -> None:
        return

    def set_repeat(self, state: str) -> None:
        return

    def get_queue(self) -> list[Track]:
        return list(self._queue)

    def add_to_queue(self, uri: str) -> None:
        for t in self._tracks:
            if t.uri == uri or t.id == uri:
                self._queue.append(t)

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        return self._tracks[:limit]

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        return [
            Playlist(cid, cid, label, "archive.org", 10, True)
            for cid, label, _ in ARCHIVE_COLLECTIONS[:2]
        ][:limit]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        return list(self._tracks)

    def create_playlist(self, name: str, description: str = "", public: bool = False) -> Playlist:
        return Playlist("arc_local_1", "archive:local:1", name, "you", 0, public, description)

    def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        return

    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None:
        return

    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]:
        return [tid in self._saved for tid in track_ids]

    def save_tracks(self, track_ids: list[str]) -> None:
        self._saved.update(track_ids)

    def remove_saved_tracks(self, track_ids: list[str]) -> None:
        for tid in track_ids:
            self._saved.discard(tid)

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        return [t for t in self._tracks if t.id in self._saved][:limit]

    def get_album_tracks(self, album_id: str) -> list[Track]:
        return list(self._tracks)
