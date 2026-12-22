"""Free, open Audius REST API v1 client + local library/queue engine + offline DemoAudiusClient."""

from __future__ import annotations

import json
import random
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

from spotdeck.mpv_player import MpvPlayer
from spotdeck.spotify import (
    Device,
    PlaybackState,
    Playlist,
    SpotifyAPIError,
    Track,
    _fmt_cooldown,
)
from spotdeck.webplayer import WebPlayerServer

AUDIUS_API_BASE = "https://api.audius.co/v1"
TRENDING_PLAYLIST_ID = "audius:playlist:trending"


def _strip_uri(raw: str) -> str:
    clean = raw.strip()
    if clean.startswith("audius:track:"):
        return clean.removeprefix("audius:track:")
    if clean.startswith("audius:playlist:"):
        return clean.removeprefix("audius:playlist:")
    return clean


def _track_from_audius(data: dict[str, Any]) -> Track:
    tid = str(data.get("id") or "")
    user = data.get("user") or {}
    artist_name = str(user.get("name") or user.get("handle") or "Unknown Artist")
    user_id = str(user.get("id") or "")
    artwork = data.get("artwork") or {}
    image_url = ""
    if isinstance(artwork, dict):
        image_url = str(
            artwork.get("480x480")
            or artwork.get("1000x1000")
            or artwork.get("150x150")
            or ""
        )
    if not image_url and isinstance(user, dict):
        pic = user.get("profile_picture") or user.get("profilePicture") or {}
        if isinstance(pic, dict):
            image_url = str(pic.get("480x480") or pic.get("150x150") or "")

    duration_sec = int(data.get("duration") or 0)
    permalink = str(data.get("permalink") or "")
    if permalink and permalink.startswith("/"):
        permalink = f"https://audius.co{permalink}"
    raw_date = str(data.get("release_date") or data.get("created_at") or "")
    release_date = raw_date[:10] if raw_date else ""
    genre = str(data.get("genre") or data.get("mood") or "Audius")

    return Track(
        id=tid,
        uri=f"audius:track:{tid}" if tid else "",
        name=str(data.get("title") or "Unknown Track"),
        artists=[artist_name],
        album=genre,
        duration_ms=max(0, duration_sec * 1000),
        image_url=image_url,
        release_date=release_date,
        explicit=False,
        album_id=user_id,
        album_uri=f"audius:user:{user_id}" if user_id else "",
        artist_ids=[user_id] if user_id else [],
        permalink_url=permalink,
    )


def _playlist_from_audius(data: dict[str, Any]) -> Playlist:
    pid = str(data.get("id") or "")
    user = data.get("user") or {}
    owner = str(user.get("name") or user.get("handle") or "Audius")
    total = int(data.get("track_count") or len(data.get("tracks") or []))
    return Playlist(
        id=pid,
        uri=f"audius:playlist:{pid}" if pid else "",
        name=str(data.get("playlist_name") or data.get("name") or "Untitled Playlist"),
        owner=owner,
        total_tracks=total,
        public=not bool(data.get("is_private", False)),
        description=str(data.get("description") or ""),
    )


def _track_to_dict(track: Track) -> dict[str, Any]:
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


def _track_from_dict(data: dict[str, Any]) -> Track:
    return Track(
        id=str(data.get("id") or ""),
        uri=str(data.get("uri") or ""),
        name=str(data.get("name") or "Unknown Track"),
        artists=[str(a) for a in (data.get("artists") or []) if a],
        album=str(data.get("album") or "Audius"),
        duration_ms=int(data.get("duration_ms") or 0),
        image_url=str(data.get("image_url") or ""),
        release_date=str(data.get("release_date") or ""),
        album_id=str(data.get("album_id") or ""),
        album_uri=str(data.get("album_uri") or ""),
        artist_ids=[str(a) for a in (data.get("artist_ids") or []) if a],
        permalink_url=str(data.get("permalink_url") or ""),
    )


class AudiusClient:
    """Open Audius REST API v1 client (no API key or subscription required) with Web Speaker / mpv audio."""

    provider_name = "audius"

    def __init__(
        self,
        *,
        app_name: str = "SpotDeck",
        api_key: str = "",
        handle: str = "",
        library_path: Path | None = None,
        web_player: WebPlayerServer | None = None,
        audio_backend: str = "web_speaker",
        mpv_binary: str = "mpv",
        timeout: float = 10.0,
    ) -> None:
        self.app_name = app_name.strip() or "SpotDeck"
        self.api_key = api_key.strip()
        self.handle = handle.strip().lstrip("@")
        self._library_path = library_path
        self._web_player = web_player
        self._audio_backend = (
            audio_backend if audio_backend in ("web_speaker", "mpv") else "web_speaker"
        )
        self._mpv = MpvPlayer(binary=mpv_binary)
        self._rate_limited_until: dict[str, float] = {}
        self._http = httpx.Client(
            base_url=AUDIUS_API_BASE,
            timeout=timeout,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=6),
        )
        self._lock = threading.Lock()
        self._track_cache: dict[str, Track] = {}
        self._resolved_user_id: str | None = None

        # Local persisted liked tracks & custom playlists (works with zero OAuth!)
        self._liked_tracks: dict[str, Track] = {}
        self._local_playlists: dict[str, tuple[Playlist, list[Track]]] = {}
        self._load_local_library()

        # Local playback & queue state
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

    def attach_web_player(self, web_player: WebPlayerServer | None) -> None:
        self._web_player = web_player

    @property
    def audio_backend(self) -> str:
        return self._audio_backend

    @property
    def mpv_available(self) -> bool:
        return self._mpv.is_available

    def bucket_cooldown_remaining(self, bucket: str = "player") -> float:
        return max(0.0, self._rate_limited_until.get(bucket, 0.0) - time.time())

    @property
    def rate_limit_remaining(self) -> float:
        return self.bucket_cooldown_remaining("general")

    def close(self) -> None:
        self._mpv.stop()
        self._http.close()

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
                t = _track_from_dict(item)
                self._liked_tracks[t.id] = t
                self._track_cache[t.id] = t
                if t.uri:
                    self._track_cache[t.uri] = t
        for pl_raw in raw.get("playlists") or []:
            if not isinstance(pl_raw, dict) or not pl_raw.get("id"):
                continue
            tracks = [
                _track_from_dict(t)
                for t in (pl_raw.get("tracks") or [])
                if isinstance(t, dict) and t.get("id")
            ]
            pid = str(pl_raw["id"])
            pl = Playlist(
                id=pid,
                uri=str(pl_raw.get("uri") or f"audius:local:{pid}"),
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
            "liked_tracks": [_track_to_dict(t) for t in self._liked_tracks.values()],
            "playlists": [
                {
                    "id": pl.id,
                    "uri": pl.uri,
                    "name": pl.name,
                    "owner": pl.owner,
                    "public": pl.public,
                    "description": pl.description,
                    "tracks": [_track_to_dict(t) for t in tracks],
                }
                for pl, tracks in self._local_playlists.values()
            ],
        }
        try:
            self._library_path.parent.mkdir(parents=True, exist_ok=True)
            self._library_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _remember_tracks(self, tracks: list[Track]) -> None:
        with self._lock:
            for t in tracks:
                if t.id:
                    self._track_cache[t.id] = t
                if t.uri:
                    self._track_cache[t.uri] = t

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        remaining = self.bucket_cooldown_remaining("general")
        if remaining > 0:
            raise SpotifyAPIError(
                429,
                f"Audius API cooldown ({_fmt_cooldown(remaining)} left)",
                retry_after=remaining,
            )

        query = dict(params or {})
        query.setdefault("app_name", self.app_name)
        headers: dict[str, str] = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        resp = self._http.request(method, path, params=query, headers=headers)
        if resp.status_code == 429:
            raw_wait = resp.headers.get("Retry-After", "10")
            try:
                retry_after = max(1.0, float(raw_wait))
            except ValueError:
                retry_after = 10.0
            self._rate_limited_until["general"] = time.time() + retry_after
            raise SpotifyAPIError(
                429,
                f"Audius rate-limited ({_fmt_cooldown(retry_after)})",
                retry_after=retry_after,
            )
        if resp.status_code == 204 or not resp.content:
            return None
        if resp.status_code >= 400:
            msg = resp.text
            try:
                err = resp.json()
                if isinstance(err, dict):
                    msg = str(err.get("message") or err.get("error") or msg)
            except ValueError:
                pass
            raise SpotifyAPIError(resp.status_code, f"Audius: {msg}")
        try:
            return resp.json()
        except ValueError:
            return None

    def resolve_stream_url(self, track_id_or_uri: str) -> str:
        """Build/resolve the direct playable MP3 stream URL via `GET /v1/tracks/{id}/stream`."""
        tid = _strip_uri(track_id_or_uri)
        if not tid:
            raise SpotifyAPIError(404, "Missing Audius track ID")
        params: dict[str, str] = {"app_name": self.app_name}
        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        try:
            resp = self._http.get(
                f"/tracks/{tid}/stream",
                params=params,
                headers=headers,
                follow_redirects=False,
            )
            location = resp.headers.get("location")
            if location and location.startswith("http"):
                return location
            if resp.status_code >= 400:
                raise SpotifyAPIError(
                    resp.status_code, f"Audius stream unavailable for track {tid}"
                )
        except SpotifyAPIError:
            raise
        except Exception:
            pass
        qs = urllib.parse.urlencode(params)
        return f"{AUDIUS_API_BASE}/tracks/{tid}/stream?{qs}"

    def _active_device(self) -> Device:
        if self._audio_backend == "mpv":
            return Device(
                id="audius_mpv",
                name="Audius Local (mpv)",
                type="Speaker",
                is_active=True,
                volume_percent=self._volume_percent,
            )
        return Device(
            id="audius_web_speaker",
            name="Audius Web Speaker",
            type="Computer",
            is_active=True,
            volume_percent=self._volume_percent,
        )

    def _start_track_audio(self, track: Track) -> None:
        stream_url = self.resolve_stream_url(track.id or track.uri)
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
                    "label": f"{track.name} — {track.artist_display}",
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
                if st.duration_ms > 0 and self._current_track.duration_ms <= 0:
                    self._current_track.duration_ms = st.duration_ms
                self._last_tick = time.time()
                ended = st.ended
        elif self._web_player and self._web_player.is_running:
            aud_st = self._web_player.audio_status()
            if aud_st.last_heartbeat > 0 and aud_st.track_id == self._current_track.id:
                self._is_playing = aud_st.playing
                self._progress_ms = aud_st.position_ms
                self._volume_percent = aud_st.volume_percent
                if aud_st.duration_ms > 0 and self._current_track.duration_ms <= 0:
                    self._current_track.duration_ms = aud_st.duration_ms
                self._last_tick = time.time()
            ended = self._web_player.consume_audio_ended()

        if ended:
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

    def get_devices(self) -> list[Device]:
        mpv_label = "Audius Local (mpv)" if self.mpv_available else "Audius Local (mpv - not installed)"
        return [
            Device(
                id="audius_web_speaker",
                name="Audius Web Speaker",
                type="Computer",
                is_active=self._audio_backend == "web_speaker",
                volume_percent=self._volume_percent,
            ),
            Device(
                id="audius_mpv",
                name=mpv_label,
                type="Speaker",
                is_active=self._audio_backend == "mpv",
                volume_percent=self._volume_percent,
            ),
        ]

    def transfer_playback(self, device_id: str, play: bool = True) -> None:
        if device_id == "audius_mpv":
            if not self.mpv_available:
                raise SpotifyAPIError(
                    503,
                    "mpv is not installed. Install it (`sudo apt install mpv`) or keep Audius Web Speaker.",
                )
            self._audio_backend = "mpv"
        elif device_id == "audius_web_speaker":
            self._audio_backend = "web_speaker"
        else:
            return
        if play and self._current_track:
            pos = self._progress_ms
            self._start_track_audio(self._current_track)
            if pos > 1000:
                self.seek(pos)

    def _lookup_track(self, uri_or_id: str) -> Track | None:
        tid = _strip_uri(uri_or_id)
        with self._lock:
            if uri_or_id in self._track_cache:
                return self._track_cache[uri_or_id]
            if tid in self._track_cache:
                return self._track_cache[tid]
        if not tid:
            return None
        try:
            payload = self._request("GET", f"/tracks/{tid}") or {}
            raw = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(raw, dict) and raw.get("id"):
                track = _track_from_audius(raw)
                self._remember_tracks([track])
                return track
        except Exception:
            return None
        return None

    def play(
        self,
        context_uri: str | None = None,
        uris: list[str] | None = None,
        device_id: str | None = None,
    ) -> None:
        if device_id in ("audius_web_speaker", "audius_mpv"):
            self._audio_backend = "mpv" if device_id == "audius_mpv" else "web_speaker"

        if context_uri:
            if context_uri.startswith("spotify:station:"):
                raise SpotifyAPIError(404, "Spotify station URI not applicable on Audius")
            self._context_uri = context_uri
            tracks = self.get_playlist_tracks(context_uri)
            if not tracks:
                raise SpotifyAPIError(404, "Playlist has no playable tracks")
            if self._shuffle and len(tracks) > 1:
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
                raise SpotifyAPIError(404, "Could not resolve Audius track")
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
        if self._progress_ms > 4_000 and self._current_track:
            self.seek(0)
            return
        if self._history:
            prev = self._history.pop()
            if self._current_track:
                self._queue.insert(0, self._current_track)
            self._start_track_audio(prev)
        elif self._current_track:
            self.seek(0)

    def seek(self, position_ms: int) -> None:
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
        self._shuffle = bool(state)
        if self._shuffle and len(self._queue) > 1:
            random.shuffle(self._queue)

    def set_repeat(self, state: str) -> None:
        self._repeat = state if state in ("off", "context", "track") else "off"

    def get_queue(self) -> list[Track]:
        return list(self._queue)

    def add_to_queue(self, uri: str) -> None:
        track = self._lookup_track(uri)
        if track:
            self._queue.append(track)

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        safe_limit = max(1, min(50, int(limit)))
        payload = (
            self._request("GET", "/tracks/search", params={"query": query}) or {}
        )
        items = payload.get("data") if isinstance(payload, dict) else []
        tracks: list[Track] = []
        if isinstance(items, list):
            for raw in items[:safe_limit]:
                if isinstance(raw, dict) and raw.get("id"):
                    tracks.append(_track_from_audius(raw))
        self._remember_tracks(tracks)
        return tracks

    def _resolve_handle_user_id(self) -> str:
        if not self.handle:
            return ""
        if self._resolved_user_id is not None:
            return self._resolved_user_id
        try:
            payload = self._request("GET", f"/users/handle/{self.handle}") or {}
            raw = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(raw, dict) and raw.get("id"):
                self._resolved_user_id = str(raw["id"])
                return self._resolved_user_id
        except Exception:
            pass
        self._resolved_user_id = ""
        return ""

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        playlists: list[Playlist] = [
            Playlist(
                id=TRENDING_PLAYLIST_ID,
                uri=TRENDING_PLAYLIST_ID,
                name="Audius Trending Now",
                owner="Audius",
                total_tracks=25,
                public=True,
                description="Top trending tracks on Audius right now.",
            )
        ]

        # Include local saved/archived playlists
        for pl, _ in self._local_playlists.values():
            playlists.append(pl)

        # Include public playlists for configured Audius @handle if present
        uid = self._resolve_handle_user_id()
        if uid:
            try:
                payload = self._request("GET", f"/users/{uid}/playlists") or {}
                for raw in (payload.get("data") or []) if isinstance(payload, dict) else []:
                    if isinstance(raw, dict) and raw.get("id"):
                        playlists.append(_playlist_from_audius(raw))
            except Exception:
                pass

        # Include trending playlists for effortless discovery
        try:
            payload = self._request("GET", "/playlists/trending") or {}
            seen_ids = {p.id for p in playlists}
            for raw in (payload.get("data") or []) if isinstance(payload, dict) else []:
                if isinstance(raw, dict) and raw.get("id"):
                    pl = _playlist_from_audius(raw)
                    if pl.id not in seen_ids:
                        seen_ids.add(pl.id)
                        playlists.append(pl)
        except Exception:
            pass

        return playlists[:limit]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id == TRENDING_PLAYLIST_ID:
            payload = self._request("GET", "/tracks/trending") or {}
            items = payload.get("data") if isinstance(payload, dict) else []
            tracks = [
                _track_from_audius(r)
                for r in (items or [])[:25]
                if isinstance(r, dict) and r.get("id")
            ]
            self._remember_tracks(tracks)
            return tracks

        # Check local playlists
        for pid, (pl, ltracks) in self._local_playlists.items():
            if playlist_id in (pid, pl.uri):
                return list(ltracks)

        clean_id = _strip_uri(playlist_id)
        payload = self._request("GET", f"/playlists/{clean_id}/tracks") or {}
        items = payload.get("data") if isinstance(payload, dict) else []
        tracks = [
            _track_from_audius(r)
            for r in (items or [])
            if isinstance(r, dict) and r.get("id")
        ]
        self._remember_tracks(tracks)
        return tracks

    def create_playlist(
        self, name: str, description: str = "", public: bool = False
    ) -> Playlist:
        pid = f"local_{int(time.time())}_{len(self._local_playlists) + 1}"
        pl = Playlist(
            id=pid,
            uri=f"audius:local:{pid}",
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
                403,
                "Public Audius playlists are read-only — create a local Audius playlist to add tracks.",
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
            raise SpotifyAPIError(
                403, "Public Audius playlists are read-only."
            )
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
        return [_strip_uri(tid) in self._liked_tracks for tid in track_ids]

    def save_tracks(self, track_ids: list[str]) -> None:
        changed = False
        for tid in track_ids:
            clean = _strip_uri(tid)
            if not clean:
                continue
            track = self._lookup_track(clean)
            if track:
                self._liked_tracks[clean] = track
                changed = True
        if changed:
            self._save_local_library()

    def remove_saved_tracks(self, track_ids: list[str]) -> None:
        changed = False
        for tid in track_ids:
            clean = _strip_uri(tid)
            if clean in self._liked_tracks:
                del self._liked_tracks[clean]
                changed = True
        if changed:
            self._save_local_library()

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        tracks = list(self._liked_tracks.values())
        seen = {t.id for t in tracks}
        uid = self._resolve_handle_user_id()
        if uid and len(tracks) < limit:
            try:
                payload = self._request("GET", f"/users/{uid}/favorites") or {}
                for fav in (payload.get("data") or []) if isinstance(payload, dict) else []:
                    if not isinstance(fav, dict):
                        continue
                    item_id = str(fav.get("favorite_item_id") or "")
                    if item_id and item_id not in seen:
                        t = self._lookup_track(item_id)
                        if t:
                            seen.add(t.id)
                            tracks.append(t)
                            if len(tracks) >= limit:
                                break
            except Exception:
                pass
        return tracks[:limit]

    def get_album_tracks(self, album_id: str) -> list[Track]:
        """Return tracks uploaded by the same Audius artist."""
        if not album_id:
            return []
        payload = self._request("GET", f"/users/{album_id}/tracks") or {}
        items = payload.get("data") if isinstance(payload, dict) else []
        tracks = [
            _track_from_audius(r)
            for r in (items or [])[:30]
            if isinstance(r, dict) and r.get("id")
        ]
        self._remember_tracks(tracks)
        return tracks


class DemoAudiusClient:
    """Offline Audius simulator for `--demo` mode and provider-switcher testing."""

    provider_name = "audius"

    def __init__(self) -> None:
        self._catalog: list[Track] = [
            Track(
                id="au_1",
                uri="audius:track:au_1",
                name="Warehouse Dubplate (Audius Exclusive)",
                artists=["Underground Signals"],
                album="Electronic",
                duration_ms=245_000,
                release_date="2026-02-14",
                album_id="au_user_1",
                permalink_url="https://audius.co/undergroundsignals/warehouse-dubplate",
            ),
            Track(
                id="au_2",
                uri="audius:track:au_2",
                name="Late Night Baile Flip",
                artists=["DJ Peres"],
                album="Baile Funk",
                duration_ms=178_000,
                release_date="2026-03-01",
                album_id="au_user_2",
                permalink_url="https://audius.co/djperes/late-night-baile-flip",
            ),
            Track(
                id="au_3",
                uri="audius:track:au_3",
                name="Cassette Rain Loops",
                artists=["Tape Hiss Collective"],
                album="Lo-Fi",
                duration_ms=202_000,
                release_date="2025-12-20",
                album_id="au_user_3",
                permalink_url="https://audius.co/tapehiss/cassette-rain-loops",
            ),
            Track(
                id="au_4",
                uri="audius:track:au_4",
                name="Modular Dawn Jam #14",
                artists=["Patchbay"],
                album="Ambient",
                duration_ms=264_000,
                release_date="2026-01-08",
                album_id="au_user_1",
                permalink_url="https://audius.co/patchbay/modular-dawn-jam-14",
            ),
        ]
        self._saved_ids: set[str] = {"au_1", "au_2"}
        self._devices: list[Device] = [
            Device(
                id="audius_web_speaker",
                name="Audius Web Speaker",
                type="Computer",
                is_active=True,
                volume_percent=75,
            ),
            Device(
                id="audius_mpv",
                name="Audius Local (mpv)",
                type="Speaker",
                is_active=False,
                volume_percent=75,
            ),
        ]
        self._playlists: dict[str, tuple[Playlist, list[Track]]] = {
            TRENDING_PLAYLIST_ID: (
                Playlist(
                    id=TRENDING_PLAYLIST_ID,
                    uri=TRENDING_PLAYLIST_ID,
                    name="Audius Trending Now",
                    owner="Audius",
                    total_tracks=3,
                    description="Trending indie & electronic tracks.",
                ),
                [self._catalog[0], self._catalog[1], self._catalog[3]],
            ),
            "au_pl_2": (
                Playlist(
                    id="au_pl_2",
                    uri="audius:playlist:au_pl_2",
                    name="Chill Audius Sets",
                    owner="Audius",
                    total_tracks=2,
                    description="Warm tape loops for coding.",
                ),
                [self._catalog[2], self._catalog[3]],
            ),
        }
        self._idx = 0
        self._is_playing = True
        self._progress_ms = 12_000
        self._last_tick = time.time()
        self._shuffle = False
        self._repeat = "off"
        self._context_uri = TRENDING_PLAYLIST_ID
        self._queue: list[Track] = [self._catalog[1], self._catalog[2], self._catalog[3]]

    def _active_device(self) -> Device:
        for d in self._devices:
            if d.is_active:
                return d
        return self._devices[0]

    def get_playback(self) -> PlaybackState | None:
        now = time.time()
        if self._is_playing:
            self._progress_ms += max(0, int((now - self._last_tick) * 1000))
            if self._progress_ms >= self._catalog[self._idx].duration_ms:
                self._progress_ms = 0
                if self._repeat != "track":
                    self.next_track()
        self._last_tick = now
        return PlaybackState(
            is_playing=self._is_playing,
            progress_ms=self._progress_ms,
            track=self._catalog[self._idx],
            device=self._active_device(),
            shuffle_state=self._shuffle,
            repeat_state=self._repeat,
            context_uri=self._context_uri,
            fetched_at=now,
        )

    def get_devices(self) -> list[Device]:
        return list(self._devices)

    def transfer_playback(self, device_id: str, play: bool = True) -> None:
        for d in self._devices:
            d.is_active = d.id == device_id
        if play:
            self._is_playing = True
            self._last_tick = time.time()

    def play(
        self,
        context_uri: str | None = None,
        uris: list[str] | None = None,
        device_id: str | None = None,
    ) -> None:
        if device_id:
            self.transfer_playback(device_id, play=True)
        if context_uri:
            if context_uri.startswith("spotify:station:"):
                raise SpotifyAPIError(404, "Station URI unsupported on Audius")
            self._context_uri = context_uri
            for pl, tracks in self._playlists.values():
                if pl.uri == context_uri and tracks:
                    for i, c in enumerate(self._catalog):
                        if c.uri == tracks[0].uri:
                            self._idx = i
                            self._progress_ms = 0
                            break
                    self._queue = list(tracks[1:])
        elif uris:
            for i, c in enumerate(self._catalog):
                if c.uri == uris[0] or c.id == uris[0]:
                    self._idx = i
                    self._progress_ms = 0
                    break
        self._is_playing = True
        self._last_tick = time.time()

    def pause(self, device_id: str | None = None) -> None:
        self._is_playing = False

    def next_track(self) -> None:
        if self._queue:
            nxt = self._queue.pop(0)
            for i, c in enumerate(self._catalog):
                if c.id == nxt.id:
                    self._idx = i
                    break
        else:
            self._idx = (self._idx + 1) % len(self._catalog)
        self._progress_ms = 0
        self._last_tick = time.time()

    def previous_track(self) -> None:
        self._idx = (self._idx - 1) % len(self._catalog)
        self._progress_ms = 0
        self._last_tick = time.time()

    def seek(self, position_ms: int) -> None:
        dur = self._catalog[self._idx].duration_ms
        self._progress_ms = max(0, min(dur, int(position_ms)))
        self._last_tick = time.time()

    def set_volume(self, volume_percent: int) -> None:
        clamped = max(0, min(100, int(volume_percent)))
        for d in self._devices:
            d.volume_percent = clamped

    def set_shuffle(self, state: bool) -> None:
        self._shuffle = bool(state)

    def set_repeat(self, state: str) -> None:
        self._repeat = state if state in ("off", "context", "track") else "off"

    def get_queue(self) -> list[Track]:
        return list(self._queue)

    def add_to_queue(self, uri: str) -> None:
        for c in self._catalog:
            if c.uri == uri or c.id == uri:
                self._queue.append(c)
                return

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        q = query.strip().lower()
        if not q:
            return self._catalog[:limit]
        matches = [
            t
            for t in self._catalog
            if q in t.name.lower() or q in t.artist_display.lower() or q in t.album.lower()
        ]
        return (matches or self._catalog)[:limit]

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        return [pl for pl, _ in self._playlists.values()][:limit]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id in self._playlists:
            return list(self._playlists[playlist_id][1])
        for pl, tracks in self._playlists.values():
            if pl.uri == playlist_id:
                return list(tracks)
        return []

    def create_playlist(
        self, name: str, description: str = "", public: bool = False
    ) -> Playlist:
        pid = f"au_local_{len(self._playlists) + 1}"
        pl = Playlist(
            id=pid,
            uri=f"audius:local:{pid}",
            name=name,
            owner="you",
            total_tracks=0,
            public=public,
            description=description,
        )
        self._playlists[pid] = (pl, [])
        return pl

    def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        if playlist_id not in self._playlists:
            return
        pl, tracks = self._playlists[playlist_id]
        by_uri = {c.uri: c for c in self._catalog}
        for u in uris:
            if u in by_uri:
                tracks.append(by_uri[u])
        pl.total_tracks = len(tracks)

    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None:
        if playlist_id not in self._playlists:
            return
        pl, _ = self._playlists[playlist_id]
        by_uri = {c.uri: c for c in self._catalog}
        new_tracks = [by_uri[u] for u in uris if u in by_uri]
        self._playlists[playlist_id] = (pl, new_tracks)
        pl.total_tracks = len(new_tracks)

    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]:
        return [_strip_uri(tid) in self._saved_ids for tid in track_ids]

    def save_tracks(self, track_ids: list[str]) -> None:
        for tid in track_ids:
            self._saved_ids.add(_strip_uri(tid))

    def remove_saved_tracks(self, track_ids: list[str]) -> None:
        for tid in track_ids:
            self._saved_ids.discard(_strip_uri(tid))

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        return [t for t in self._catalog if t.id in self._saved_ids][:limit]

    def get_album_tracks(self, album_id: str) -> list[Track]:
        matches = [t for t in self._catalog if t.album_id == album_id]
        return matches or list(self._catalog)
