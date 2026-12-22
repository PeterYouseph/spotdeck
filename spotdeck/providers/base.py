"""Provider capabilities registry and shared DirectAudioClientBase for multi-service playback."""

from __future__ import annotations

import json
import random
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from spotdeck.mpv_player import MpvPlayer
from spotdeck.spotify import Device, PlaybackState, Playlist, SpotifyAPIError, Track
from spotdeck.webplayer import WebPlayerServer


@dataclass(frozen=True)
class ProviderCapabilities:
    """Declares UX/UI and playback capabilities so the TUI adapts cleanly per service."""

    id: str
    label: str
    accent_color: str
    is_live_stream: bool = False
    supports_seek: bool = True
    supports_shuffle: bool = True
    supports_repeat: bool = True
    supports_queue: bool = True
    supports_lyrics: bool = True
    supports_radio_action: bool = True
    supports_album_action: bool = True
    supports_playlist_write: bool = True
    uses_spotify_sdk: bool = False
    uses_web_speaker_direct_audio: bool = False
    uses_youtube_iframe: bool = False
    search_placeholder: str = "Search song, artist, or album..."
    playlists_title: str = "YOUR PLAYLISTS"
    album_button_label: str = "Album"
    like_noun: str = "Liked Songs"
    empty_playback_hint: str = "Search or pick a playlist in Tab 2 to start playing"
    setup_hint: str = ""


PROVIDER_CAPABILITIES: dict[str, ProviderCapabilities] = {
    "spotify": ProviderCapabilities(
        id="spotify",
        label="Spotify",
        accent_color="#1DB954",
        uses_spotify_sdk=True,
        search_placeholder="Search Spotify song, artist, or album...",
        playlists_title="YOUR SPOTIFY PLAYLISTS",
        album_button_label="Album",
        like_noun="Liked Songs",
        empty_playback_hint="Start Spotify on Windows/phone or pick a track in Tab 2",
        setup_hint="Run `spotdeck auth` to connect your Spotify Premium account",
    ),
    "audius": ProviderCapabilities(
        id="audius",
        label="Audius",
        accent_color="#CC0FE0",
        uses_web_speaker_direct_audio=True,
        search_placeholder="Search Audius indie, electronic, remixes...",
        playlists_title="AUDIUS TRENDING & PLAYLISTS",
        album_button_label="Artist",
        like_noun="Liked Tracks",
        empty_playback_hint="Search Audius or pick 'Audius Trending Now' in Tab 2 to stream free",
        setup_hint="Free open API (ready immediately; optional `spotdeck auth audius --handle @you`)",
    ),
    "radio": ProviderCapabilities(
        id="radio",
        label="Radio Browser",
        accent_color="#38BDF8",
        is_live_stream=True,
        supports_seek=False,
        supports_shuffle=False,
        supports_repeat=False,
        supports_lyrics=False,
        supports_radio_action=False,
        uses_web_speaker_direct_audio=True,
        search_placeholder="Search 40k+ live stations by genre, country, or name (e.g. lofi, brazil, techno)...",
        playlists_title="LIVE RADIO GENRES & STATIONS",
        album_button_label="Tag",
        like_noun="Favorite Stations",
        empty_playback_hint="Pick a live radio genre in Tab 2 or search stations (e.g. 'lofi', 'techno')",
        setup_hint="Free open community API — zero login or API key needed",
    ),
    "local": ProviderCapabilities(
        id="local",
        label="Local Music",
        accent_color="#F59E0B",
        uses_web_speaker_direct_audio=True,
        search_placeholder="Filter local MP3/FLAC/OGG/WAV tracks by title, artist, or album...",
        playlists_title="LOCAL FOLDERS & PLAYLISTS",
        album_button_label="Album",
        like_noun="Favorites",
        empty_playback_hint="Play local tracks from ~/Music (configure path via `spotdeck auth local`)",
        setup_hint="Drop MP3/FLAC/OGG/M4A/WAV files into ~/Music or run `spotdeck auth local`",
    ),
    "youtube": ProviderCapabilities(
        id="youtube",
        label="YouTube",
        accent_color="#FF4444",
        uses_youtube_iframe=True,
        search_placeholder="Search YouTube songs, live sets, remixes...",
        playlists_title="YOUTUBE PLAYLISTS & MIXES",
        album_button_label="Channel",
        like_noun="Saved Videos",
        empty_playback_hint="Search YouTube in Tab 2 (audio streams via Official IFrame inside Web Speaker)",
        setup_hint="Run `spotdeck auth youtube` with a free YouTube Data API v3 key",
    ),
    "archive": ProviderCapabilities(
        id="archive",
        label="Internet Archive",
        accent_color="#10B981",
        uses_web_speaker_direct_audio=True,
        search_placeholder="Search live concerts, DJ sets, netlabels on archive.org...",
        playlists_title="ARCHIVE.ORG AUDIO COLLECTIONS",
        album_button_label="Tracks",
        like_noun="Saved Recordings",
        empty_playback_hint="Browse archive.org collections or search concerts & netlabels in Tab 2",
        setup_hint="Free open API — zero login or API key needed",
    ),
    "subsonic": ProviderCapabilities(
        id="subsonic",
        label="Subsonic / Navidrome",
        accent_color="#6366F1",
        uses_web_speaker_direct_audio=True,
        search_placeholder="Search your Subsonic / Navidrome server library...",
        playlists_title="SERVER PLAYLISTS",
        album_button_label="Album",
        like_noun="Starred Tracks",
        empty_playback_hint="Search your Navidrome/Subsonic library or pick a server playlist in Tab 2",
        setup_hint="Run `spotdeck auth subsonic` with your server URL, username & password",
    ),
    "jellyfin": ProviderCapabilities(
        id="jellyfin",
        label="Jellyfin",
        accent_color="#A855F7",
        uses_web_speaker_direct_audio=True,
        search_placeholder="Search your Jellyfin music library...",
        playlists_title="JELLYFIN PLAYLISTS",
        album_button_label="Album",
        like_noun="Favorites",
        empty_playback_hint="Search your Jellyfin server or pick a playlist in Tab 2",
        setup_hint="Run `spotdeck auth jellyfin` with your Jellyfin server URL & API key/login",
    ),
}


def get_provider_capabilities(provider_id: str) -> ProviderCapabilities:
    key = (provider_id or "spotify").strip().lower()
    return PROVIDER_CAPABILITIES.get(key, PROVIDER_CAPABILITIES["spotify"])


def track_to_dict(track: Track) -> dict[str, Any]:
    return {
        "id": track.id,
        "uri": track.uri,
        "name": track.name,
        "artists": list(track.artists),
        "album": track.album,
        "duration_ms": track.duration_ms,
        "image_url": track.image_url,
        "release_date": track.release_date,
        "album_id": track.album_id,
        "album_uri": track.album_uri,
        "artist_ids": list(track.artist_ids),
        "permalink_url": track.permalink_url,
    }


def track_from_dict(data: dict[str, Any], default_album: str = "") -> Track:
    return Track(
        id=str(data.get("id") or ""),
        uri=str(data.get("uri") or ""),
        name=str(data.get("name") or "Unknown Track"),
        artists=[str(a) for a in (data.get("artists") or []) if a],
        album=str(data.get("album") or default_album),
        duration_ms=int(data.get("duration_ms") or 0),
        image_url=str(data.get("image_url") or ""),
        release_date=str(data.get("release_date") or ""),
        album_id=str(data.get("album_id") or ""),
        album_uri=str(data.get("album_uri") or ""),
        artist_ids=[str(a) for a in (data.get("artist_ids") or []) if a],
        permalink_url=str(data.get("permalink_url") or ""),
    )


class DirectAudioClientBase:
    """Shared local playback/queue/Web Speaker/mpv engine for direct-audio providers."""

    provider_name: str = "direct"
    device_prefix: str = "direct"
    display_label: str = "Direct Audio"
    is_live_stream: bool = False

    def __init__(
        self,
        *,
        library_path: Path | None = None,
        web_player: WebPlayerServer | None = None,
        audio_backend: str = "web_speaker",
        mpv_binary: str = "mpv",
    ) -> None:
        self._library_path = library_path
        self._web_player = web_player
        self._audio_backend = (
            audio_backend if audio_backend in ("web_speaker", "mpv") else "web_speaker"
        )
        self._mpv = MpvPlayer(binary=mpv_binary)
        self._lock = threading.Lock()
        self._track_cache: dict[str, Track] = {}
        self._liked_tracks: dict[str, Track] = {}
        self._local_playlists: dict[str, tuple[Playlist, list[Track]]] = {}

        # Playback state
        self._current_track: Track | None = None
        self._queue: list[Track] = []
        self._history: list[Track] = []
        self._is_playing: bool = False
        self._progress_ms: int = 0
        self._last_tick: float = time.time()
        self._volume_percent: int = 80
        self._shuffle: bool = False
        self._repeat: str = "off"
        self._context_uri: str = ""

        self._load_local_library()

    def attach_web_player(self, web_player: WebPlayerServer | None) -> None:
        self._web_player = web_player

    @property
    def audio_backend(self) -> str:
        return self._audio_backend

    @property
    def mpv_available(self) -> bool:
        return self._mpv.is_available

    def bucket_cooldown_remaining(self, bucket: str = "player") -> float:
        return 0.0

    @property
    def rate_limit_remaining(self) -> float:
        return 0.0

    def close(self) -> None:
        self._mpv.stop()

    def _remember_tracks(self, tracks: list[Track]) -> None:
        with self._lock:
            for t in tracks:
                if t.id:
                    self._track_cache[t.id] = t
                if t.uri:
                    self._track_cache[t.uri] = t

    def _load_local_library(self) -> None:
        if not self._library_path or not self._library_path.exists():
            return
        try:
            raw = json.loads(self._library_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        for item in raw.get("liked_tracks") or []:
            if isinstance(item, dict) and item.get("id"):
                t = track_from_dict(item, default_album=self.display_label)
                self._liked_tracks[t.id] = t
                self._remember_tracks([t])
        for pl_raw in raw.get("playlists") or []:
            if not isinstance(pl_raw, dict) or not pl_raw.get("id"):
                continue
            tracks = [
                track_from_dict(t, default_album=self.display_label)
                for t in (pl_raw.get("tracks") or [])
                if isinstance(t, dict) and t.get("id")
            ]
            pid = str(pl_raw["id"])
            pl = Playlist(
                id=pid,
                uri=str(pl_raw.get("uri") or f"{self.provider_name}:local:{pid}"),
                name=str(pl_raw.get("name") or "Untitled"),
                owner=str(pl_raw.get("owner") or "you (local)"),
                total_tracks=len(tracks),
                public=bool(pl_raw.get("public", False)),
                description=str(pl_raw.get("description") or ""),
            )
            self._local_playlists[pid] = (pl, tracks)
            self._remember_tracks(tracks)

    def _save_local_library(self) -> None:
        if not self._library_path:
            return
        payload = {
            "liked_tracks": [track_to_dict(t) for t in self._liked_tracks.values()],
            "playlists": [
                {
                    "id": pl.id,
                    "uri": pl.uri,
                    "name": pl.name,
                    "owner": pl.owner,
                    "public": pl.public,
                    "description": pl.description,
                    "tracks": [track_to_dict(t) for t in tracks],
                }
                for pl, tracks in self._local_playlists.values()
            ],
        }
        try:
            self._library_path.parent.mkdir(parents=True, exist_ok=True)
            self._library_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _resolve_stream_url(self, track: Track) -> str:
        raise NotImplementedError

    def _lookup_track(self, uri_or_id: str) -> Track | None:
        with self._lock:
            if uri_or_id in self._track_cache:
                return self._track_cache[uri_or_id]
        stripped = uri_or_id.rsplit(":", 1)[-1] if ":" in uri_or_id else uri_or_id
        with self._lock:
            return self._track_cache.get(stripped)

    def _active_device(self) -> Device:
        if self._audio_backend == "mpv":
            return Device(
                id=f"{self.device_prefix}_mpv",
                name=f"{self.display_label} Local (mpv)",
                type="Speaker",
                is_active=True,
                volume_percent=self._volume_percent,
            )
        return Device(
            id=f"{self.device_prefix}_web_speaker",
            name=f"{self.display_label} Web Speaker",
            type="Computer",
            is_active=True,
            volume_percent=self._volume_percent,
        )

    def get_devices(self) -> list[Device]:
        mpv_label = (
            f"{self.display_label} Local (mpv)"
            if self.mpv_available
            else f"{self.display_label} Local (mpv - not installed)"
        )
        return [
            Device(
                id=f"{self.device_prefix}_web_speaker",
                name=f"{self.display_label} Web Speaker",
                type="Computer",
                is_active=self._audio_backend == "web_speaker",
                volume_percent=self._volume_percent,
            ),
            Device(
                id=f"{self.device_prefix}_mpv",
                name=mpv_label,
                type="Speaker",
                is_active=self._audio_backend == "mpv",
                volume_percent=self._volume_percent,
            ),
        ]

    def _start_track_audio(self, track: Track) -> None:
        stream_url = self._resolve_stream_url(track)
        if self._audio_backend == "mpv":
            if self._web_player and self._web_player.is_running:
                self._web_player.enqueue_audio_command("audio_stop")
            ok, msg = self._mpv.play_url(stream_url, volume_percent=self._volume_percent)
            if not ok:
                raise SpotifyAPIError(503, msg)
        else:
            self._mpv.stop()
            if not self._web_player or not self._web_player.is_running:
                raise SpotifyAPIError(
                    503,
                    "Web Speaker is not running. Press 'w' to start Web Speaker (or switch device to mpv).",
                )
            self._web_player.enqueue_audio_command(
                "audio_play",
                {
                    "url": stream_url,
                    "track_id": track.id,
                    "label": f"[{self.display_label}] {track.name} — {track.artist_display}",
                    "volume_percent": self._volume_percent,
                },
            )
        self._current_track = track
        self._is_playing = True
        self._progress_ms = 0
        self._last_tick = time.time()

    def _sync_backend_state(self) -> None:
        if not self._current_track:
            return
        ended = False
        if self._audio_backend == "mpv":
            st = self._mpv.get_status()
            if st.running:
                self._is_playing = st.playing
                self._progress_ms = st.position_ms
                self._volume_percent = st.volume_percent
                if st.duration_ms > 0 and self._current_track.duration_ms <= 0 and not self.is_live_stream:
                    self._current_track.duration_ms = st.duration_ms
                self._last_tick = time.time()
                ended = st.ended
        elif self._web_player and self._web_player.is_running:
            aud_st = self._web_player.audio_status()
            if aud_st.last_heartbeat > 0 and aud_st.track_id == self._current_track.id:
                self._is_playing = aud_st.playing
                self._progress_ms = aud_st.position_ms
                self._volume_percent = aud_st.volume_percent
                if aud_st.duration_ms > 0 and self._current_track.duration_ms <= 0 and not self.is_live_stream:
                    self._current_track.duration_ms = aud_st.duration_ms
                self._last_tick = time.time()
            ended = self._web_player.consume_audio_ended()

        if ended and not self.is_live_stream:
            if self._repeat == "track" and self._current_track:
                try:
                    self._start_track_audio(self._current_track)
                except Exception:
                    self._is_playing = False
            elif self._queue:
                try:
                    self.next_track()
                except Exception:
                    self._is_playing = False
            else:
                self._is_playing = False

    def get_playback(self) -> PlaybackState | None:
        self._sync_backend_state()
        if not self._current_track:
            return None
        return PlaybackState(
            is_playing=self._is_playing,
            progress_ms=self._progress_ms,
            track=self._current_track,
            device=self._active_device(),
            shuffle_state=self._shuffle,
            repeat_state=self._repeat,
            context_uri=self._context_uri,
            fetched_at=self._last_tick,
        )

    def transfer_playback(self, device_id: str, play: bool = True) -> None:
        if device_id.endswith("_mpv"):
            if not self.mpv_available:
                raise SpotifyAPIError(
                    503,
                    f"mpv is not installed. Install it (`sudo apt install mpv`) or keep {self.display_label} Web Speaker.",
                )
            self._audio_backend = "mpv"
        elif device_id.endswith("_web_speaker"):
            self._audio_backend = "web_speaker"
        else:
            return
        if play and self._current_track:
            pos = self._progress_ms
            self._start_track_audio(self._current_track)
            if pos > 1000 and not self.is_live_stream:
                self.seek(pos)

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        for pid, (pl, ltracks) in self._local_playlists.items():
            if playlist_id in (pid, pl.uri):
                return list(ltracks)
        return []

    def play(
        self,
        context_uri: str | None = None,
        uris: list[str] | None = None,
        device_id: str | None = None,
    ) -> None:
        if device_id and device_id.endswith("_mpv"):
            self._audio_backend = "mpv"
        elif device_id and device_id.endswith("_web_speaker"):
            self._audio_backend = "web_speaker"

        if context_uri:
            if context_uri.startswith("spotify:station:"):
                raise SpotifyAPIError(404, f"Spotify station URI not applicable on {self.display_label}")
            self._context_uri = context_uri
            tracks = self.get_playlist_tracks(context_uri)
            if not tracks:
                raise SpotifyAPIError(404, "No playable tracks found in this collection/playlist")
            if self._shuffle and len(tracks) > 1 and not self.is_live_stream:
                tracks = list(tracks)
                random.shuffle(tracks)
            first = tracks[0]
            self._queue = list(tracks[1:])
            self._start_track_audio(first)
            return

        if uris:
            resolved: list[Track] = []
            for u in uris:
                t = self._lookup_track(u)
                if t:
                    resolved.append(t)
            if not resolved:
                raise SpotifyAPIError(404, f"Could not resolve {self.display_label} track")
            if len(resolved) > 1:
                self._queue = list(resolved[1:]) + self._queue
            self._start_track_audio(resolved[0])
            return

        if self._current_track:
            if self._audio_backend == "mpv":
                self._mpv.resume()
            elif self._web_player and self._web_player.is_running:
                self._web_player.enqueue_audio_command("audio_resume")
            self._is_playing = True
            self._last_tick = time.time()
        elif self._queue:
            self.next_track()

    def pause(self, device_id: str | None = None) -> None:
        if self._audio_backend == "mpv":
            self._mpv.pause()
        elif self._web_player and self._web_player.is_running:
            self._web_player.enqueue_audio_command("audio_pause")
        self._is_playing = False

    def next_track(self) -> None:
        if self._current_track:
            self._history.append(self._current_track)
            if len(self._history) > 50:
                self._history = self._history[-50:]
        if not self._queue:
            if self._repeat == "context" and self._history:
                self._queue = list(self._history)
                self._history.clear()
            else:
                self.pause()
                return
        nxt = self._queue.pop(0)
        self._start_track_audio(nxt)

    def previous_track(self) -> None:
        if not self.is_live_stream and self._progress_ms > 4_000 and self._current_track:
            self.seek(0)
            return
        if self._history:
            prev = self._history.pop()
            if self._current_track:
                self._queue.insert(0, self._current_track)
            self._start_track_audio(prev)
        elif self._current_track and not self.is_live_stream:
            self.seek(0)

    def seek(self, position_ms: int) -> None:
        if self.is_live_stream:
            return
        clamped = max(0, int(position_ms))
        if self._current_track and self._current_track.duration_ms > 0:
            clamped = min(clamped, self._current_track.duration_ms)
        if self._audio_backend == "mpv":
            self._mpv.seek(clamped)
        elif self._web_player and self._web_player.is_running:
            self._web_player.enqueue_audio_command("audio_seek", clamped)
        self._progress_ms = clamped
        self._last_tick = time.time()

    def set_volume(self, volume_percent: int) -> None:
        clamped = max(0, min(100, int(volume_percent)))
        self._volume_percent = clamped
        if self._audio_backend == "mpv":
            self._mpv.set_volume(clamped)
        elif self._web_player and self._web_player.is_running:
            self._web_player.enqueue_audio_command("audio_volume", clamped)

    def set_shuffle(self, state: bool) -> None:
        if self.is_live_stream:
            return
        self._shuffle = bool(state)
        if self._shuffle and len(self._queue) > 1:
            random.shuffle(self._queue)

    def set_repeat(self, state: str) -> None:
        if self.is_live_stream:
            return
        self._repeat = state if state in ("off", "context", "track") else "off"

    def get_queue(self) -> list[Track]:
        return list(self._queue)

    def add_to_queue(self, uri: str) -> None:
        t = self._lookup_track(uri)
        if t:
            self._queue.append(t)

    def create_playlist(
        self, name: str, description: str = "", public: bool = False
    ) -> Playlist:
        pid = f"local_{int(time.time())}_{len(self._local_playlists) + 1}"
        pl = Playlist(
            id=pid,
            uri=f"{self.provider_name}:local:{pid}",
            name=name,
            owner="you (local)",
            total_tracks=0,
            public=public,
            description=description,
        )
        self._local_playlists[pid] = (pl, [])
        self._save_local_library()
        return pl

    def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        target_key = next(
            (pid for pid, (pl, _) in self._local_playlists.items() if playlist_id in (pid, pl.uri)),
            None,
        )
        if target_key is None:
            raise SpotifyAPIError(
                403, f"Selected {self.display_label} playlist is read-only — create a local playlist instead."
            )
        pl, tracks = self._local_playlists[target_key]
        for u in uris:
            t = self._lookup_track(u)
            if t:
                tracks.append(t)
        pl.total_tracks = len(tracks)
        self._save_local_library()

    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None:
        target_key = next(
            (pid for pid, (pl, _) in self._local_playlists.items() if playlist_id in (pid, pl.uri)),
            None,
        )
        if target_key is None:
            raise SpotifyAPIError(403, f"Selected {self.display_label} playlist is read-only.")
        pl, _ = self._local_playlists[target_key]
        new_tracks: list[Track] = []
        for u in uris:
            t = self._lookup_track(u)
            if t:
                new_tracks.append(t)
        pl.total_tracks = len(new_tracks)
        self._local_playlists[target_key] = (pl, new_tracks)
        self._save_local_library()

    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]:
        return [
            (tid in self._liked_tracks or tid.rsplit(":", 1)[-1] in self._liked_tracks)
            for tid in track_ids
        ]

    def save_tracks(self, track_ids: list[str]) -> None:
        changed = False
        for tid in track_ids:
            t = self._lookup_track(tid)
            if t:
                self._liked_tracks[t.id] = t
                changed = True
        if changed:
            self._save_local_library()

    def remove_saved_tracks(self, track_ids: list[str]) -> None:
        changed = False
        for tid in track_ids:
            key = tid.rsplit(":", 1)[-1] if ":" in tid else tid
            if tid in self._liked_tracks:
                del self._liked_tracks[tid]
                changed = True
            elif key in self._liked_tracks:
                del self._liked_tracks[key]
                changed = True
        if changed:
            self._save_local_library()

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        return list(self._liked_tracks.values())[:limit]

    def get_album_tracks(self, album_id: str) -> list[Track]:
        return []
