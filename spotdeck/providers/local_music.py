"""Local Music Folder provider (MP3/FLAC/OGG/OPUS/M4A/WAV) with zero external dependencies."""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

from spotdeck.providers.base import DirectAudioClientBase
from spotdeck.spotify import Device, PlaybackState, Playlist, SpotifyAPIError, Track
from spotdeck.webplayer import WebPlayerServer

SUPPORTED_AUDIO_EXTS = {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".wav", ".aac", ".webm"}
ALL_LOCAL_PLAYLIST_ID = "local:playlist:all"


def _parse_filename_metadata(path: Path) -> tuple[str, str, str]:
    """Infer (title, artist, album) from filename & parent folder with optional mutagen enrichment."""
    stem = re.sub(r"^\s*\d{1,3}\s*[-._)]\s*", "", path.stem).strip() or path.stem
    album = path.parent.name or "Local Music"
    artist = "Local Artist"
    title = stem
    if " - " in stem:
        left, right = stem.split(" - ", 1)
        if left.strip() and right.strip():
            artist = left.strip()
            title = right.strip()

    # Optional enrichment if mutagen happens to be installed
    try:
        import mutagen

        audio = mutagen.File(str(path), easy=True)
        if audio is not None:
            t_tag = (audio.get("title") or [""])[0]
            a_tag = (audio.get("artist") or [""])[0]
            al_tag = (audio.get("album") or [""])[0]
            if t_tag:
                title = str(t_tag)
            if a_tag:
                artist = str(a_tag)
            if al_tag:
                album = str(al_tag)
    except Exception:
        pass

    return title, artist, album


def _probe_duration_ms(path: Path) -> int:
    try:
        import mutagen

        audio = mutagen.File(str(path))
        if audio is not None and getattr(audio, "info", None) and getattr(audio.info, "length", None):
            return max(0, int(float(audio.info.length) * 1000))
    except Exception:
        pass
    if path.suffix.lower() == ".wav":
        try:
            import wave

            with wave.open(str(path), "rb") as wf:
                frames = wf.getnframes()
                rate = wf.getframerate()
                if rate > 0:
                    return int((frames / rate) * 1000)
        except Exception:
            pass
    return 0


class LocalMusicClient(DirectAudioClientBase):
    """Plays local audio files from ~/Music (or configured directories) via Web Speaker or mpv."""

    provider_name = "local"
    device_prefix = "local"
    display_label = "Local Music"

    def __init__(
        self,
        music_dirs: list[str] | None = None,
        *,
        library_path: Path | None = None,
        web_player: WebPlayerServer | None = None,
        audio_backend: str = "web_speaker",
        mpv_binary: str = "mpv",
    ) -> None:
        self._music_dirs = [Path(d).expanduser() for d in (music_dirs or ["~/Music"])]
        self._file_paths: dict[str, Path] = {}
        self._all_tracks: list[Track] = []
        self._folder_tracks: dict[str, tuple[Playlist, list[Track]]] = {}
        self._scanned_at: float = 0.0
        super().__init__(
            library_path=library_path,
            web_player=web_player,
            audio_backend=audio_backend,
            mpv_binary=mpv_binary,
        )

    def scan(self, force: bool = False) -> list[Track]:
        if not force and self._all_tracks and (time.time() - self._scanned_at) < 30.0:
            return list(self._all_tracks)

        tracks: list[Track] = []
        folders: dict[str, list[Track]] = {}
        file_map: dict[str, Path] = {}

        for root in self._music_dirs:
            if not root.exists() or not root.is_dir():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or path.suffix.lower() not in SUPPORTED_AUDIO_EXTS:
                    continue
                resolved = path.resolve()
                tid = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:16]
                title, artist, album = _parse_filename_metadata(resolved)
                dur_ms = _probe_duration_ms(resolved)
                track = Track(
                    id=tid,
                    uri=f"local:track:{tid}",
                    name=title,
                    artists=[artist],
                    album=album,
                    duration_ms=dur_ms,
                    album_id=album,
                    permalink_url=resolved.as_uri(),
                )
                file_map[tid] = resolved
                tracks.append(track)
                folder_label = resolved.parent.name or root.name
                folders.setdefault(folder_label, []).append(track)

        self._file_paths = file_map
        self._all_tracks = tracks
        self._folder_tracks = {
            f"local:folder:{name}": (
                Playlist(
                    id=f"local:folder:{name}",
                    uri=f"local:folder:{name}",
                    name=f"Folder: {name}",
                    owner="Local Disk",
                    total_tracks=len(ftracks),
                    public=False,
                ),
                ftracks,
            )
            for name, ftracks in sorted(folders.items())
        }
        self._scanned_at = time.time()
        self._remember_tracks(tracks)
        return list(tracks)

    def _resolve_stream_url(self, track: Track) -> str:
        self.scan()
        fpath = self._file_paths.get(track.id)
        if not fpath or not fpath.is_file():
            raise SpotifyAPIError(404, f"Local file not found for '{track.name}'")
        if self._audio_backend == "mpv":
            return str(fpath)
        if not self._web_player or not self._web_player.is_running:
            raise SpotifyAPIError(
                503, "Web Speaker is not running. Press 'w' to start Web Speaker (or switch device to mpv)."
            )
        return self._web_player.register_local_file(fpath)

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        all_tracks = self.scan()
        q = query.strip().lower()
        if not q:
            return all_tracks[:limit]
        matches = [
            t
            for t in all_tracks
            if q in t.name.lower() or q in t.artist_display.lower() or q in t.album.lower()
        ]
        return matches[:limit]

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        all_tracks = self.scan()
        playlists: list[Playlist] = [
            Playlist(
                id=ALL_LOCAL_PLAYLIST_ID,
                uri=ALL_LOCAL_PLAYLIST_ID,
                name="All Local Tracks",
                owner="Local Disk",
                total_tracks=len(all_tracks),
                public=False,
                description=f"Scanned from {', '.join(str(d) for d in self._music_dirs)}",
            )
        ]
        for pl, _ in self._local_playlists.values():
            playlists.append(pl)
        for pl, _ in self._folder_tracks.values():
            playlists.append(pl)
        return playlists[:limit]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        all_tracks = self.scan()
        if playlist_id == ALL_LOCAL_PLAYLIST_ID:
            return all_tracks
        if playlist_id in self._folder_tracks:
            return list(self._folder_tracks[playlist_id][1])
        return super().get_playlist_tracks(playlist_id)

    def get_album_tracks(self, album_id: str) -> list[Track]:
        all_tracks = self.scan()
        return [t for t in all_tracks if t.album == album_id or t.album_id == album_id]


class DemoLocalMusicClient:
    """Offline Local Music simulator for `--demo` mode."""

    provider_name = "local"

    def __init__(self) -> None:
        self._tracks = [
            Track("loc_1", "local:track:loc_1", "Vinyl Rip 01 (FLAC)", ["Home Studio"], "Analog Demos", 224_000, album_id="Analog Demos"),
            Track("loc_2", "local:track:loc_2", "Late Night Guitar Sketch", ["You"], "Analog Demos", 165_000, album_id="Analog Demos"),
            Track("loc_3", "local:track:loc_3", "DJ Practice Mix 2026", ["Bedroom Decks"], "Mixes", 312_000, album_id="Mixes"),
        ]
        self._saved: set[str] = {"loc_1"}
        self._devices = [
            Device("local_web_speaker", "Local Music Web Speaker", "Computer", True, 80),
            Device("local_mpv", "Local Music Local (mpv)", "Speaker", False, 80),
        ]
        self._idx = 0
        self._is_playing = True
        self._progress_ms = 5_000
        self._queue: list[Track] = [self._tracks[1], self._tracks[2]]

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
        if play:
            self._is_playing = True

    def play(self, context_uri: str | None = None, uris: list[str] | None = None, device_id: str | None = None) -> None:
        if uris:
            for i, t in enumerate(self._tracks):
                if t.uri == uris[0] or t.id == uris[0]:
                    self._idx = i
                    self._progress_ms = 0
                    break
        self._is_playing = True

    def pause(self, device_id: str | None = None) -> None:
        self._is_playing = False

    def next_track(self) -> None:
        self._idx = (self._idx + 1) % len(self._tracks)
        self._progress_ms = 0

    def previous_track(self) -> None:
        self._idx = (self._idx - 1) % len(self._tracks)
        self._progress_ms = 0

    def seek(self, position_ms: int) -> None:
        self._progress_ms = max(0, min(self._tracks[self._idx].duration_ms, position_ms))

    def set_volume(self, volume_percent: int) -> None:
        v = max(0, min(100, int(volume_percent)))
        for d in self._devices:
            d.volume_percent = v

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
        q = query.strip().lower()
        matches = [t for t in self._tracks if q in t.name.lower() or q in t.artist_display.lower()]
        return (matches or self._tracks)[:limit]

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        return [
            Playlist(ALL_LOCAL_PLAYLIST_ID, ALL_LOCAL_PLAYLIST_ID, "All Local Tracks", "Local Disk", len(self._tracks)),
        ][:limit]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        return list(self._tracks)

    def create_playlist(self, name: str, description: str = "", public: bool = False) -> Playlist:
        return Playlist("loc_pl_1", "local:local:1", name, "you", 0, public, description)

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
        return [t for t in self._tracks if t.album == album_id] or list(self._tracks)
