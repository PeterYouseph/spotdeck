"""Spotify Web API client (2026-compliant endpoints) + offline DemoSpotifyClient."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from spotdeck.auth import SpotifyAuthManager

API_BASE = "https://api.spotify.com/v1"


class SpotifyAPIError(RuntimeError):
    """Raised on Spotify Web API HTTP errors."""

    def __init__(
        self, status_code: int, message: str, *, retry_after: float | None = None
    ) -> None:
        super().__init__(f"Spotify API {status_code}: {message}")
        self.status_code = status_code
        self.message = message
        self.retry_after = retry_after


@dataclass
class Track:
    id: str
    uri: str
    name: str
    artists: list[str]
    album: str
    duration_ms: int
    image_url: str = ""
    release_date: str = ""
    explicit: bool = False
    album_id: str = ""
    album_uri: str = ""
    artist_ids: list[str] = field(default_factory=list)
    permalink_url: str = ""

    @property
    def artist_display(self) -> str:
        return ", ".join(self.artists) if self.artists else "Unknown Artist"

    @property
    def share_url(self) -> str:
        if self.permalink_url:
            return self.permalink_url
        return f"https://open.spotify.com/track/{self.id}" if self.id else ""

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "Track":
        album_obj = data.get("album") or {}
        images = album_obj.get("images") or []
        image_url = images[0].get("url", "") if images else ""
        artist_objs = [a for a in (data.get("artists") or []) if isinstance(a, dict)]
        artists = [str(a.get("name", "")) for a in artist_objs if a.get("name")]
        artist_ids = [str(a.get("id", "")) for a in artist_objs if a.get("id")]
        return cls(
            id=str(data.get("id") or ""),
            uri=str(data.get("uri") or ""),
            name=str(data.get("name") or "Unknown Track"),
            artists=artists,
            album=str(album_obj.get("name") or ""),
            duration_ms=int(data.get("duration_ms") or 0),
            image_url=str(image_url),
            release_date=str(album_obj.get("release_date") or ""),
            explicit=bool(data.get("explicit", False)),
            album_id=str(album_obj.get("id") or ""),
            album_uri=str(album_obj.get("uri") or ""),
            artist_ids=artist_ids,
        )


@dataclass
class Device:
    id: str
    name: str
    type: str
    is_active: bool
    volume_percent: int | None = None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "Device":
        vol = data.get("volume_percent")
        return cls(
            id=str(data.get("id") or ""),
            name=str(data.get("name") or "Unknown Device"),
            type=str(data.get("type") or "Computer"),
            is_active=bool(data.get("is_active", False)),
            volume_percent=int(vol) if vol is not None else None,
        )


@dataclass
class Playlist:
    id: str
    uri: str
    name: str
    owner: str
    total_tracks: int
    public: bool = False
    description: str = ""

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "Playlist":
        owner_obj = data.get("owner") or {}
        items_meta = data.get("items") or data.get("tracks") or {}
        total = items_meta.get("total", 0) if isinstance(items_meta, dict) else 0
        return cls(
            id=str(data.get("id") or ""),
            uri=str(data.get("uri") or ""),
            name=str(data.get("name") or "Untitled"),
            owner=str(owner_obj.get("display_name") or owner_obj.get("id") or ""),
            total_tracks=int(total),
            public=bool(data.get("public", False)),
            description=str(data.get("description") or ""),
        )


@dataclass
class PlaybackState:
    is_playing: bool = False
    progress_ms: int = 0
    track: Track | None = None
    device: Device | None = None
    shuffle_state: bool = False
    repeat_state: str = "off"
    context_uri: str = ""
    fetched_at: float = field(default_factory=time.time)

    @property
    def estimated_progress_ms(self) -> int:
        if not self.track:
            return 0
        if not self.is_playing:
            return min(self.progress_ms, self.track.duration_ms)
        elapsed_ms = int((time.time() - self.fetched_at) * 1000)
        return min(self.progress_ms + max(0, elapsed_ms), self.track.duration_ms)


class SpotifyClientProtocol(Protocol):
    def get_playback(self) -> PlaybackState | None: ...
    def get_devices(self) -> list[Device]: ...
    def transfer_playback(self, device_id: str, play: bool = True) -> None: ...
    def play(
        self,
        context_uri: str | None = None,
        uris: list[str] | None = None,
        device_id: str | None = None,
    ) -> None: ...
    def pause(self, device_id: str | None = None) -> None: ...
    def next_track(self) -> None: ...
    def previous_track(self) -> None: ...
    def seek(self, position_ms: int) -> None: ...
    def set_volume(self, volume_percent: int) -> None: ...
    def set_shuffle(self, state: bool) -> None: ...
    def set_repeat(self, state: str) -> None: ...
    def get_queue(self) -> list[Track]: ...
    def add_to_queue(self, uri: str) -> None: ...
    def search_tracks(self, query: str, limit: int = 10) -> list[Track]: ...
    def get_user_playlists(self, limit: int = 50) -> list[Playlist]: ...
    def get_playlist_tracks(self, playlist_id: str) -> list[Track]: ...
    def create_playlist(
        self, name: str, description: str = "", public: bool = False
    ) -> Playlist: ...
    def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None: ...
    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None: ...
    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]: ...
    def save_tracks(self, track_ids: list[str]) -> None: ...
    def remove_saved_tracks(self, track_ids: list[str]) -> None: ...
    def get_saved_tracks(self, limit: int = 30) -> list[Track]: ...
    def get_album_tracks(self, album_id: str) -> list[Track]: ...


def _rate_limit_bucket(path: str) -> str:
    """Group Spotify endpoints into independent quota buckets."""
    if path.startswith("/me/player"):
        return "player"
    if path.startswith("/me/playlists") or path.startswith("/playlists/"):
        return "playlists"
    if path.startswith("/me/tracks") or path.startswith("/me/library"):
        return "library"
    if path.startswith("/search"):
        return "search"
    return "general"


def _fmt_cooldown(seconds: float) -> str:
    total = max(1, int(round(seconds)))
    if total >= 3600:
        h, rem = divmod(total, 3600)
        m = rem // 60
        return f"{h}h {m:02d}m"
    if total >= 60:
        m, s = divmod(total, 60)
        return f"{m}m {s:02d}s"
    return f"{total}s"


class SpotifyClient:
    """Synchronous HTTP client for the 2026 Spotify Web API with per-bucket 429 cooldown."""

    def __init__(
        self,
        auth: SpotifyAuthManager,
        timeout: float = 8.0,
        max_retries: int = 1,
        max_retry_wait: float = 3.0,
    ) -> None:
        self.auth = auth
        self.max_retries = max_retries
        self.max_retry_wait = max_retry_wait
        self._rate_limited_until: dict[str, float] = {}
        self._http = httpx.Client(
            base_url=API_BASE,
            timeout=timeout,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=6),
        )

    def bucket_cooldown_remaining(self, bucket: str = "player") -> float:
        return max(0.0, self._rate_limited_until.get(bucket, 0.0) - time.time())

    @property
    def rate_limit_remaining(self) -> float:
        return self.bucket_cooldown_remaining("player")

    def __enter__(self) -> "SpotifyClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        bucket = _rate_limit_bucket(path)
        # Never hammer a bucket while inside its Retry-After cooldown
        remaining = self.bucket_cooldown_remaining(bucket)
        if remaining > 0:
            raise SpotifyAPIError(
                429,
                f"Spotify '{bucket}' cooldown ({_fmt_cooldown(remaining)} left)",
                retry_after=remaining,
            )

        attempt = 0
        while True:
            token = self.auth.get_access_token()
            headers = {"Authorization": f"Bearer {token}"}
            resp = self._http.request(
                method, path, params=params, json=json_body, headers=headers
            )
            if resp.status_code == 429:
                raw_wait = resp.headers.get("Retry-After", "10")
                try:
                    retry_after = max(1.0, float(raw_wait))
                except ValueError:
                    retry_after = 10.0

                # Only retry inline if Spotify asks for a short pause; otherwise honor full cooldown
                if retry_after <= self.max_retry_wait and attempt < self.max_retries:
                    time.sleep(retry_after)
                    attempt += 1
                    continue

                self._rate_limited_until[bucket] = time.time() + retry_after
                wait_label = _fmt_cooldown(retry_after)
                msg = f"Spotify '{bucket}' rate-limited ({wait_label})"
                try:
                    err = resp.json().get("error", {})
                    if isinstance(err, dict) and err.get("reason") == "QUOTA_EXCEEDED":
                        msg = f"Spotify '{bucket}' quota reached ({wait_label} cooldown)"
                except ValueError:
                    pass
                raise SpotifyAPIError(429, msg, retry_after=retry_after)
            break

        if resp.status_code == 204 or not resp.content:
            return None
        if resp.status_code >= 400:
            msg = resp.text
            try:
                err = resp.json().get("error", {})
                if isinstance(err, dict) and err.get("message"):
                    msg = str(err["message"])
            except ValueError:
                pass
            raise SpotifyAPIError(resp.status_code, msg)
        try:
            return resp.json()
        except ValueError:
            return None

    def get_playback(self) -> PlaybackState | None:
        data = self._request("GET", "/me/player")
        if not data:
            return None
        item = data.get("item")
        track = Track.from_api(item) if isinstance(item, dict) and item.get("id") else None
        device_raw = data.get("device")
        device = Device.from_api(device_raw) if isinstance(device_raw, dict) else None
        context = data.get("context") or {}
        return PlaybackState(
            is_playing=bool(data.get("is_playing", False)),
            progress_ms=int(data.get("progress_ms") or 0),
            track=track,
            device=device,
            shuffle_state=bool(data.get("shuffle_state", False)),
            repeat_state=str(data.get("repeat_state") or "off"),
            context_uri=str(context.get("uri") or "") if isinstance(context, dict) else "",
            fetched_at=time.time(),
        )

    def get_devices(self) -> list[Device]:
        data = self._request("GET", "/me/player/devices") or {}
        return [Device.from_api(d) for d in data.get("devices", []) if isinstance(d, dict)]

    def transfer_playback(self, device_id: str, play: bool = True) -> None:
        self._request(
            "PUT",
            "/me/player",
            json_body={"device_ids": [device_id], "play": play},
        )

    def play(
        self,
        context_uri: str | None = None,
        uris: list[str] | None = None,
        device_id: str | None = None,
    ) -> None:
        params = {"device_id": device_id} if device_id else None
        body: dict[str, Any] | None = None
        if context_uri:
            body = {"context_uri": context_uri}
        elif uris:
            body = {"uris": uris}
        self._request("PUT", "/me/player/play", params=params, json_body=body)

    def pause(self, device_id: str | None = None) -> None:
        params = {"device_id": device_id} if device_id else None
        self._request("PUT", "/me/player/pause", params=params)

    def next_track(self) -> None:
        self._request("POST", "/me/player/next")

    def previous_track(self) -> None:
        self._request("POST", "/me/player/previous")

    def seek(self, position_ms: int) -> None:
        self._request("PUT", "/me/player/seek", params={"position_ms": max(0, position_ms)})

    def set_volume(self, volume_percent: int) -> None:
        clamped = max(0, min(100, int(volume_percent)))
        self._request("PUT", "/me/player/volume", params={"volume_percent": clamped})

    def set_shuffle(self, state: bool) -> None:
        self._request(
            "PUT", "/me/player/shuffle", params={"state": "true" if state else "false"}
        )

    def set_repeat(self, state: str) -> None:
        if state not in ("off", "context", "track"):
            state = "off"
        self._request("PUT", "/me/player/repeat", params={"state": state})

    def get_queue(self) -> list[Track]:
        data = self._request("GET", "/me/player/queue") or {}
        tracks: list[Track] = []
        for item in data.get("queue", []) or []:
            if isinstance(item, dict) and item.get("id"):
                tracks.append(Track.from_api(item))
        return tracks

    def add_to_queue(self, uri: str) -> None:
        self._request("POST", "/me/player/queue", params={"uri": uri})

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        # 2026 Dev Mode strictly caps search limit at 10
        safe_limit = max(1, min(10, int(limit)))
        data = (
            self._request(
                "GET",
                "/search",
                params={"q": query, "type": "track", "limit": safe_limit},
            )
            or {}
        )
        items = (data.get("tracks") or {}).get("items") or []
        return [Track.from_api(t) for t in items if isinstance(t, dict) and t.get("id")]

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        playlists: list[Playlist] = []
        offset = 0
        page_size = min(50, max(1, limit))
        while len(playlists) < limit:
            data = (
                self._request(
                    "GET",
                    "/me/playlists",
                    params={"limit": page_size, "offset": offset},
                )
                or {}
            )
            items = data.get("items") or []
            for p in items:
                if isinstance(p, dict) and p.get("id"):
                    playlists.append(Playlist.from_api(p))
            if not data.get("next") or not items:
                break
            offset += len(items)
        return playlists[:limit]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        """Fetch playlist tracks using 2026 `/playlists/{id}/items` endpoint."""
        tracks: list[Track] = []
        offset = 0
        while True:
            try:
                data = (
                    self._request(
                        "GET",
                        f"/playlists/{playlist_id}/items",
                        params={"limit": 100, "offset": offset},
                    )
                    or {}
                )
            except SpotifyAPIError as exc:
                # Defensive fallback if an environment still serves legacy `/tracks`
                if exc.status_code == 404:
                    data = (
                        self._request(
                            "GET",
                            f"/playlists/{playlist_id}/tracks",
                            params={"limit": 100, "offset": offset},
                        )
                        or {}
                    )
                else:
                    raise

            items = data.get("items") or []
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                inner = entry.get("item") or entry.get("track")
                if isinstance(inner, dict) and inner.get("id") and inner.get("uri", "").startswith("spotify:track:"):
                    tracks.append(Track.from_api(inner))
            if not data.get("next") or not items:
                break
            offset += len(items)
        return tracks

    def create_playlist(
        self, name: str, description: str = "", public: bool = False
    ) -> Playlist:
        """Create playlist via 2026 `POST /me/playlists` endpoint."""
        data = self._request(
            "POST",
            "/me/playlists",
            json_body={
                "name": name,
                "description": description,
                "public": public,
            },
        )
        return Playlist.from_api(data or {})

    def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        """Add URIs in batches of 100 using 2026 `POST /playlists/{id}/items`."""
        for idx in range(0, len(uris), 100):
            batch = uris[idx : idx + 100]
            try:
                self._request(
                    "POST",
                    f"/playlists/{playlist_id}/items",
                    json_body={"uris": batch},
                )
            except SpotifyAPIError as exc:
                if exc.status_code == 404:
                    self._request(
                        "POST",
                        f"/playlists/{playlist_id}/tracks",
                        json_body={"uris": batch},
                    )
                else:
                    raise

    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None:
        """Replace all items in a playlist using 2026 `PUT /playlists/{id}/items`."""
        first_batch = uris[:100]
        try:
            self._request(
                "PUT",
                f"/playlists/{playlist_id}/items",
                json_body={"uris": first_batch},
            )
        except SpotifyAPIError as exc:
            if exc.status_code == 404:
                self._request(
                    "PUT",
                    f"/playlists/{playlist_id}/tracks",
                    json_body={"uris": first_batch},
                )
            else:
                raise
        if len(uris) > 100:
            self.add_items_to_playlist(playlist_id, uris[100:])

    @staticmethod
    def _normalize_track_uris(track_ids: list[str]) -> list[str]:
        uris: list[str] = []
        for raw in track_ids:
            clean = raw.strip()
            if not clean:
                continue
            uris.append(clean if clean.startswith("spotify:") else f"spotify:track:{clean}")
        return uris

    @staticmethod
    def _extract_track_ids(track_ids: list[str]) -> list[str]:
        ids: list[str] = []
        for raw in track_ids:
            clean = raw.strip()
            if not clean:
                continue
            ids.append(clean.rsplit(":", 1)[-1] if clean.startswith("spotify:") else clean)
        return ids

    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]:
        """Check saved status via 2026 `GET /me/library/contains` (max 40 URIs/call)."""
        uris = self._normalize_track_uris(track_ids)
        if not uris:
            return []
        raw_ids = self._extract_track_ids(track_ids)
        results: list[bool] = []
        for idx in range(0, len(uris), 40):
            uri_batch = uris[idx : idx + 40]
            id_batch = raw_ids[idx : idx + 40]
            try:
                data = self._request(
                    "GET",
                    "/me/library/contains",
                    params={"uris": ",".join(uri_batch)},
                )
            except SpotifyAPIError as exc:
                if exc.status_code == 404:
                    data = self._request(
                        "GET",
                        "/me/tracks/contains",
                        params={"ids": ",".join(id_batch)},
                    )
                else:
                    raise
            if isinstance(data, list):
                results.extend(bool(v) for v in data)
            else:
                results.extend([False] * len(uri_batch))
        return results

    def save_tracks(self, track_ids: list[str]) -> None:
        """Save tracks via 2026 `PUT /me/library` (max 40 URIs/call)."""
        uris = self._normalize_track_uris(track_ids)
        if not uris:
            return
        raw_ids = self._extract_track_ids(track_ids)
        for idx in range(0, len(uris), 40):
            uri_batch = uris[idx : idx + 40]
            id_batch = raw_ids[idx : idx + 40]
            try:
                self._request(
                    "PUT",
                    "/me/library",
                    params={"uris": ",".join(uri_batch)},
                )
            except SpotifyAPIError as exc:
                if exc.status_code == 404:
                    self._request("PUT", "/me/tracks", json_body={"ids": id_batch})
                else:
                    raise

    def remove_saved_tracks(self, track_ids: list[str]) -> None:
        """Remove tracks via 2026 `DELETE /me/library` (max 40 URIs/call)."""
        uris = self._normalize_track_uris(track_ids)
        if not uris:
            return
        raw_ids = self._extract_track_ids(track_ids)
        for idx in range(0, len(uris), 40):
            uri_batch = uris[idx : idx + 40]
            id_batch = raw_ids[idx : idx + 40]
            try:
                self._request(
                    "DELETE",
                    "/me/library",
                    params={"uris": ",".join(uri_batch)},
                )
            except SpotifyAPIError as exc:
                if exc.status_code == 404:
                    self._request("DELETE", "/me/tracks", json_body={"ids": id_batch})
                else:
                    raise

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        safe_limit = max(1, min(50, int(limit)))
        data = self._request("GET", "/me/tracks", params={"limit": safe_limit}) or {}
        tracks: list[Track] = []
        for entry in data.get("items") or []:
            if isinstance(entry, dict):
                t = entry.get("track")
                if isinstance(t, dict) and t.get("id"):
                    tracks.append(Track.from_api(t))
        return tracks

    def get_album_tracks(self, album_id: str) -> list[Track]:
        album_meta = self._request("GET", f"/albums/{album_id}") or {}
        album_name = str(album_meta.get("name") or "")
        album_uri = str(album_meta.get("uri") or f"spotify:album:{album_id}")
        images = album_meta.get("images") or []
        image_url = str(images[0].get("url", "")) if images else ""
        release_date = str(album_meta.get("release_date") or "")

        tracks_obj = album_meta.get("tracks")
        items = (tracks_obj or {}).get("items") if isinstance(tracks_obj, dict) else None
        if not items:
            paged = self._request("GET", f"/albums/{album_id}/tracks", params={"limit": 50}) or {}
            items = paged.get("items") or []

        tracks: list[Track] = []
        for raw in items or []:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            enriched = dict(raw)
            enriched.setdefault(
                "album",
                {
                    "id": album_id,
                    "uri": album_uri,
                    "name": album_name,
                    "release_date": release_date,
                    "images": [{"url": image_url}] if image_url else [],
                },
            )
            tracks.append(Track.from_api(enriched))
        return tracks


class DemoSpotifyClient:
    """Offline interactive simulator so SpotDeck can be explored without API credentials."""

    def __init__(self) -> None:
        self._catalog: list[Track] = [
            Track(
                id="demo_1",
                uri="spotify:track:demo_1",
                name="Midnight Compile",
                artists=["Neon Synthwave"],
                album="WSL Nights",
                duration_ms=214_000,
                release_date="2025-11-04",
                album_id="alb_1",
                album_uri="spotify:album:alb_1",
                artist_ids=["art_1"],
            ),
            Track(
                id="demo_2",
                uri="spotify:track:demo_2",
                name="Lo-Fi Kernel Panic",
                artists=["Chill Daemon", "Bitcrusher"],
                album="Deep Work Vol. 2",
                duration_ms=192_000,
                release_date="2026-01-19",
                album_id="alb_2",
                album_uri="spotify:album:alb_2",
                artist_ids=["art_2", "art_3"],
            ),
            Track(
                id="demo_3",
                uri="spotify:track:demo_3",
                name="Green Build Anthem",
                artists=["CI/CD Collective"],
                album="Ship It",
                duration_ms=185_000,
                release_date="2025-07-12",
                album_id="alb_3",
                album_uri="spotify:album:alb_3",
                artist_ids=["art_4"],
            ),
            Track(
                id="demo_4",
                uri="spotify:track:demo_4",
                name="Coffee Break Bossa",
                artists=["Espresso Trio"],
                album="Pomodoro Sessions",
                duration_ms=168_000,
                release_date="2024-09-02",
                album_id="alb_4",
                album_uri="spotify:album:alb_4",
                artist_ids=["art_5"],
            ),
            Track(
                id="demo_5",
                uri="spotify:track:demo_5",
                name="Async Await Dreams",
                artists=["Event Loop"],
                album="Concurrency",
                duration_ms=230_000,
                release_date="2026-03-08",
                album_id="alb_1",
                album_uri="spotify:album:alb_1",
                artist_ids=["art_1"],
            ),
        ]
        self._saved_ids: set[str] = {"demo_1", "demo_5"}
        self._devices: list[Device] = [
            Device(
                id="win_desktop",
                name="Windows Desktop Spotify",
                type="Computer",
                is_active=True,
                volume_percent=68,
            ),
            Device(
                id="wsl_librespot",
                name="WSL-SpotDeck (librespot)",
                type="Speaker",
                is_active=False,
                volume_percent=80,
            ),
            Device(
                id="phone_device",
                name="Pixel Phone",
                type="Smartphone",
                is_active=False,
                volume_percent=55,
            ),
        ]
        self._playlists: dict[str, tuple[Playlist, list[Track]]] = {
            "pl_focus": (
                Playlist(
                    id="pl_focus",
                    uri="spotify:playlist:pl_focus",
                    name="Deep Focus Coding",
                    owner="you",
                    total_tracks=3,
                    description="Zero-distraction beats for flow state.",
                ),
                [self._catalog[0], self._catalog[1], self._catalog[4]],
            ),
            "pl_break": (
                Playlist(
                    id="pl_break",
                    uri="spotify:playlist:pl_break",
                    name="Pomodoro Break Vibes",
                    owner="you",
                    total_tracks=2,
                    description="Step away from the keyboard.",
                ),
                [self._catalog[3], self._catalog[2]],
            ),
            "pl_discover": (
                Playlist(
                    id="pl_discover",
                    uri="spotify:playlist:pl_discover",
                    name="Discover Weekly",
                    owner="Spotify",
                    total_tracks=3,
                    description="Your weekly mixtape of fresh music.",
                ),
                [self._catalog[0], self._catalog[2], self._catalog[4]],
            ),
        }
        self._idx = 0
        self._is_playing = True
        self._progress_ms = 24_000
        self._last_tick = time.time()
        self._shuffle = False
        self._repeat = "off"
        self._context_uri = "spotify:playlist:pl_focus"
        self._queue: list[Track] = [self._catalog[1], self._catalog[2], self._catalog[3]]

    def _advance_clock(self) -> None:
        now = time.time()
        if self._is_playing:
            delta_ms = int((now - self._last_tick) * 1000)
            self._progress_ms += max(0, delta_ms)
            current = self._catalog[self._idx]
            if self._progress_ms >= current.duration_ms:
                self._progress_ms = 0
                if self._repeat != "track":
                    self.next_track()
        self._last_tick = now

    def _active_device(self) -> Device:
        for d in self._devices:
            if d.is_active:
                return d
        return self._devices[0]

    def get_playback(self) -> PlaybackState | None:
        self._advance_clock()
        return PlaybackState(
            is_playing=self._is_playing,
            progress_ms=self._progress_ms,
            track=self._catalog[self._idx],
            device=self._active_device(),
            shuffle_state=self._shuffle,
            repeat_state=self._repeat,
            context_uri=self._context_uri,
            fetched_at=time.time(),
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
                raise SpotifyAPIError(404, "Station URI unsupported in demo simulator")
            self._context_uri = context_uri
            for pl, tracks in self._playlists.values():
                if pl.uri == context_uri and tracks:
                    for i, c in enumerate(self._catalog):
                        if c.uri == tracks[0].uri:
                            self._idx = i
                            self._progress_ms = 0
                            break
            if context_uri.startswith("spotify:album:"):
                for i, c in enumerate(self._catalog):
                    if c.album_uri == context_uri:
                        self._idx = i
                        self._progress_ms = 0
                        break
        elif uris:
            target_uri = uris[0]
            for i, c in enumerate(self._catalog):
                if c.uri == target_uri:
                    self._idx = i
                    self._progress_ms = 0
                    break
        self._is_playing = True
        self._last_tick = time.time()

    def pause(self, device_id: str | None = None) -> None:
        self._advance_clock()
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
        self._progress_ms = max(0, min(dur, position_ms))
        self._last_tick = time.time()

    def set_volume(self, volume_percent: int) -> None:
        self._active_device().volume_percent = max(0, min(100, int(volume_percent)))

    def set_shuffle(self, state: bool) -> None:
        self._shuffle = bool(state)

    def set_repeat(self, state: str) -> None:
        self._repeat = state if state in ("off", "context", "track") else "off"

    def get_queue(self) -> list[Track]:
        return list(self._queue)

    def add_to_queue(self, uri: str) -> None:
        for c in self._catalog:
            if c.uri == uri:
                self._queue.append(c)
                return

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        q = query.lower().strip()
        if not q:
            return list(self._catalog[:limit])
        matches = [
            t
            for t in self._catalog
            if q in t.name.lower() or q in t.artist_display.lower() or q in t.album.lower()
        ]
        return matches[:limit] if matches else list(self._catalog[: min(3, limit)])

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        return [pl for pl, _ in self._playlists.values()][:limit]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id in self._playlists:
            return list(self._playlists[playlist_id][1])
        return []

    def create_playlist(
        self, name: str, description: str = "", public: bool = False
    ) -> Playlist:
        pid = f"pl_custom_{len(self._playlists) + 1}"
        pl = Playlist(
            id=pid,
            uri=f"spotify:playlist:{pid}",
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
        by_uri = {t.uri: t for t in self._catalog}
        for uri in uris:
            if uri in by_uri:
                tracks.append(by_uri[uri])
        pl.total_tracks = len(tracks)

    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None:
        if playlist_id not in self._playlists:
            return
        pl, _ = self._playlists[playlist_id]
        by_uri = {t.uri: t for t in self._catalog}
        new_tracks = [by_uri[u] for u in uris if u in by_uri]
        self._playlists[playlist_id] = (pl, new_tracks)
        pl.total_tracks = len(new_tracks)

    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]:
        return [tid in self._saved_ids for tid in track_ids]

    def save_tracks(self, track_ids: list[str]) -> None:
        self._saved_ids.update(tid for tid in track_ids if tid)

    def remove_saved_tracks(self, track_ids: list[str]) -> None:
        for tid in track_ids:
            self._saved_ids.discard(tid)

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        return [t for t in self._catalog if t.id in self._saved_ids][:limit]

    def get_album_tracks(self, album_id: str) -> list[Track]:
        return [t for t in self._catalog if t.album_id == album_id]
