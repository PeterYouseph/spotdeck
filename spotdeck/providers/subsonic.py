"""Official OpenSubsonic / Subsonic / Navidrome REST API client."""

from __future__ import annotations

import hashlib
import secrets
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

from spotdeck.providers.base import DirectAudioClientBase
from spotdeck.spotify import Device, PlaybackState, Playlist, SpotifyAPIError, Track
from spotdeck.webplayer import WebPlayerServer


def _strip_sub_id(raw: str) -> str:
    clean = raw.strip()
    for prefix in ("subsonic:track:", "subsonic:playlist:"):
        if clean.startswith(prefix):
            return clean.removeprefix(prefix)
    return clean


class SubsonicClient(DirectAudioClientBase):
    """OpenSubsonic / Navidrome / Airsonic / Gonic REST API client with Web Speaker & mpv playback."""

    provider_name = "subsonic"
    device_prefix = "subsonic"
    display_label = "Subsonic"

    def __init__(
        self,
        server_url: str,
        username: str,
        password: str,
        *,
        library_path: Path | None = None,
        web_player: WebPlayerServer | None = None,
        audio_backend: str = "web_speaker",
        mpv_binary: str = "mpv",
        timeout: float = 10.0,
    ) -> None:
        self.server_url = server_url.strip().rstrip("/")
        self.username = username.strip()
        self.password = password
        super().__init__(
            library_path=library_path,
            web_player=web_player,
            audio_backend=audio_backend,
            mpv_binary=mpv_binary,
        )
        self._http = httpx.Client(
            base_url=self.server_url or "http://127.0.0.1:4533",
            timeout=timeout,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        )
        self._starred_ids: set[str] = set()
        self._starred_loaded_at: float = 0.0

    def close(self) -> None:
        super().close()
        self._http.close()

    def _auth_params(self) -> dict[str, str]:
        salt = secrets.token_hex(6)
        token = hashlib.md5(f"{self.password}{salt}".encode("utf-8")).hexdigest()
        return {
            "u": self.username,
            "t": token,
            "s": salt,
            "v": "1.16.1",
            "c": "SpotDeck",
            "f": "json",
        }

    def _call(self, endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.server_url or not self.username:
            raise SpotifyAPIError(
                401, "Subsonic/Navidrome not configured. Run `spotdeck auth subsonic`."
            )
        q: dict[str, Any] = self._auth_params()
        if params:
            q.update(params)
        resp = self._http.get(f"/rest/{endpoint}.view", params=q)
        if resp.status_code >= 400:
            raise SpotifyAPIError(resp.status_code, f"Subsonic HTTP {resp.status_code}")
        payload = (resp.json() or {}).get("subsonic-response") or {}
        if payload.get("status") == "failed":
            err = payload.get("error") or {}
            raise SpotifyAPIError(
                int(err.get("code") or 400),
                f"Subsonic: {err.get('message') or 'Request failed'}",
            )
        return dict(payload)

    def _cover_url(self, cover_id: str) -> str:
        if not cover_id or not self.server_url:
            return ""
        q = self._auth_params()
        q["id"] = cover_id
        return f"{self.server_url}/rest/getCoverArt.view?{urllib.parse.urlencode(q)}"

    def _song_to_track(self, raw: dict[str, Any]) -> Track:
        sid = str(raw.get("id") or "")
        artist = str(raw.get("artist") or "Unknown Artist")
        album = str(raw.get("album") or "Subsonic")
        album_id = str(raw.get("albumId") or "")
        cover_id = str(raw.get("coverArt") or "")
        dur_sec = int(raw.get("duration") or 0)
        year = str(raw.get("year") or "")
        return Track(
            id=sid,
            uri=f"subsonic:track:{sid}" if sid else "",
            name=str(raw.get("title") or "Unknown Track"),
            artists=[artist],
            album=album,
            duration_ms=max(0, dur_sec * 1000),
            image_url=self._cover_url(cover_id),
            release_date=f"{year}-01-01" if len(year) == 4 else year,
            album_id=album_id,
            permalink_url=f"{self.server_url}/app/#/album/{album_id}/show" if album_id else self.server_url,
        )

    def _resolve_stream_url(self, track: Track) -> str:
        q = self._auth_params()
        q["id"] = _strip_sub_id(track.id or track.uri)
        return f"{self.server_url}/rest/stream.view?{urllib.parse.urlencode(q)}"

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        data = self._call(
            "search3",
            {"query": query, "songCount": max(1, min(50, int(limit))), "artistCount": 0, "albumCount": 0},
        )
        songs = ((data.get("searchResult3") or {}).get("song")) or []
        tracks = [self._song_to_track(s) for s in songs if isinstance(s, dict) and s.get("id")]
        self._remember_tracks(tracks)
        return tracks

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        data = self._call("getPlaylists")
        pls = ((data.get("playlists") or {}).get("playlist")) or []
        out: list[Playlist] = []
        for raw in pls[:limit]:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            pid = str(raw["id"])
            out.append(
                Playlist(
                    id=pid,
                    uri=f"subsonic:playlist:{pid}",
                    name=str(raw.get("name") or "Untitled"),
                    owner=str(raw.get("owner") or self.username),
                    total_tracks=int(raw.get("songCount") or 0),
                    public=bool(raw.get("public", False)),
                    description=str(raw.get("comment") or ""),
                )
            )
        return out

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        pid = _strip_sub_id(playlist_id)
        data = self._call("getPlaylist", {"id": pid})
        entries = ((data.get("playlist") or {}).get("entry")) or []
        tracks = [self._song_to_track(s) for s in entries if isinstance(s, dict) and s.get("id")]
        self._remember_tracks(tracks)
        return tracks

    def create_playlist(
        self, name: str, description: str = "", public: bool = False
    ) -> Playlist:
        data = self._call("createPlaylist", {"name": name})
        pl = data.get("playlist") or {}
        pid = str(pl.get("id") or "")
        return Playlist(
            id=pid,
            uri=f"subsonic:playlist:{pid}",
            name=str(pl.get("name") or name),
            owner=self.username,
            total_tracks=int(pl.get("songCount") or 0),
            public=public,
            description=description,
        )

    def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        pid = _strip_sub_id(playlist_id)
        ids = [_strip_sub_id(u) for u in uris if u]
        if ids:
            self._call("updatePlaylist", {"playlistId": pid, "songIdToAdd": ids})

    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None:
        pid = _strip_sub_id(playlist_id)
        ids = [_strip_sub_id(u) for u in uris if u]
        self._call("createPlaylist", {"playlistId": pid, "songId": ids})

    def _refresh_starred(self) -> None:
        if (time.time() - self._starred_loaded_at) < 120.0 and self._starred_ids:
            return
        tracks = self.get_saved_tracks(limit=200)
        self._starred_ids = {t.id for t in tracks}
        self._starred_loaded_at = time.time()

    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]:
        self._refresh_starred()
        return [_strip_sub_id(tid) in self._starred_ids for tid in track_ids]

    def save_tracks(self, track_ids: list[str]) -> None:
        for tid in track_ids:
            clean = _strip_sub_id(tid)
            if clean:
                self._call("star", {"id": clean})
                self._starred_ids.add(clean)

    def remove_saved_tracks(self, track_ids: list[str]) -> None:
        for tid in track_ids:
            clean = _strip_sub_id(tid)
            if clean:
                self._call("unstar", {"id": clean})
                self._starred_ids.discard(clean)

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        data = self._call("getStarred2")
        songs = ((data.get("starred2") or {}).get("song")) or []
        tracks = [self._song_to_track(s) for s in songs[:limit] if isinstance(s, dict) and s.get("id")]
        self._remember_tracks(tracks)
        return tracks

    def get_album_tracks(self, album_id: str) -> list[Track]:
        if not album_id:
            return []
        data = self._call("getAlbum", {"id": album_id})
        songs = ((data.get("album") or {}).get("song")) or []
        tracks = [self._song_to_track(s) for s in songs if isinstance(s, dict) and s.get("id")]
        self._remember_tracks(tracks)
        return tracks


class DemoSubsonicClient:
    """Offline Subsonic/Navidrome simulator for `--demo` mode."""

    provider_name = "subsonic"

    def __init__(self) -> None:
        self._tracks = [
            Track("sub_1", "subsonic:track:sub_1", "Homelab FLAC Anthem", ["Self-Hosted Synth"], "Navidrome Vol. 1", 235_000, album_id="sub_alb_1"),
            Track("sub_2", "subsonic:track:sub_2", "Docker Compose Blues", ["Container Jazz"], "Navidrome Vol. 1", 198_000, album_id="sub_alb_1"),
        ]
        self._saved: set[str] = {"sub_1"}
        self._devices = [
            Device("subsonic_web_speaker", "Subsonic Web Speaker", "Computer", True, 80),
            Device("subsonic_mpv", "Subsonic Local (mpv)", "Speaker", False, 80),
        ]
        self._idx = 0
        self._is_playing = True
        self._progress_ms = 8_000
        self._queue = [self._tracks[1]]

    def get_playback(self) -> PlaybackState | None:
        return PlaybackState(self._is_playing, self._progress_ms, self._tracks[self._idx], self._devices[0], fetched_at=time.time())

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
        return [Playlist("sub_pl_1", "subsonic:playlist:sub_pl_1", "Navidrome Favorites", "you", len(self._tracks))]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        return list(self._tracks)

    def create_playlist(self, name: str, description: str = "", public: bool = False) -> Playlist:
        return Playlist("sub_pl_2", "subsonic:playlist:sub_pl_2", name, "you", 0, public, description)

    def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        return

    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None:
        return

    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]:
        return [_strip_sub_id(t) in self._saved for t in track_ids]

    def save_tracks(self, track_ids: list[str]) -> None:
        self._saved.update(_strip_sub_id(t) for t in track_ids)

    def remove_saved_tracks(self, track_ids: list[str]) -> None:
        for t in track_ids:
            self._saved.discard(_strip_sub_id(t))

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        return [t for t in self._tracks if t.id in self._saved][:limit]

    def get_album_tracks(self, album_id: str) -> list[Track]:
        return list(self._tracks)
