"""Official Jellyfin Media Server REST API client."""

from __future__ import annotations

import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

from spotdeck import __version__
from spotdeck.providers.base import DirectAudioClientBase
from spotdeck.spotify import Device, PlaybackState, Playlist, SpotifyAPIError, Track
from spotdeck.webplayer import WebPlayerServer


def _strip_jf_id(raw: str) -> str:
    clean = raw.strip()
    for prefix in ("jellyfin:track:", "jellyfin:playlist:"):
        if clean.startswith(prefix):
            return clean.removeprefix(prefix)
    return clean


def authenticate_jellyfin(
    server_url: str, username: str, password: str, *, timeout: float = 10.0
) -> tuple[str, str]:
    """Authenticate against a Jellyfin server and return (access_token, user_id)."""
    base = server_url.strip().rstrip("/")
    auth_header = (
        f'MediaBrowser Client="SpotDeck", Device="Terminal", '
        f'DeviceId="spotdeck-cli", Version="{__version__}"'
    )
    resp = httpx.post(
        f"{base}/Users/AuthenticateByName",
        headers={"Authorization": auth_header, "Content-Type": "application/json"},
        json={"Username": username, "Pw": password},
        timeout=timeout,
    )
    if resp.status_code >= 400:
        raise SpotifyAPIError(resp.status_code, f"Jellyfin login failed ({resp.status_code}): {resp.text}")
    payload = resp.json() or {}
    token = str(payload.get("AccessToken") or "")
    uid = str((payload.get("User") or {}).get("Id") or "")
    if not token or not uid:
        raise SpotifyAPIError(401, "Jellyfin login did not return AccessToken and User.Id")
    return token, uid


class JellyfinClient(DirectAudioClientBase):
    """Official Jellyfin REST API music client with Web Speaker & mpv streaming."""

    provider_name = "jellyfin"
    device_prefix = "jellyfin"
    display_label = "Jellyfin"

    def __init__(
        self,
        server_url: str,
        api_key: str,
        user_id: str = "",
        *,
        library_path: Path | None = None,
        web_player: WebPlayerServer | None = None,
        audio_backend: str = "web_speaker",
        mpv_binary: str = "mpv",
        timeout: float = 10.0,
    ) -> None:
        self.server_url = server_url.strip().rstrip("/")
        self.api_key = api_key.strip()
        self.user_id = user_id.strip()
        super().__init__(
            library_path=library_path,
            web_player=web_player,
            audio_backend=audio_backend,
            mpv_binary=mpv_binary,
        )
        self._http = httpx.Client(
            base_url=self.server_url or "http://127.0.0.1:8096",
            timeout=timeout,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        )
        self._favorite_ids: set[str] = set()
        self._fav_loaded_at: float = 0.0

    def close(self) -> None:
        super().close()
        self._http.close()

    def _headers(self) -> dict[str, str]:
        return {
            "X-Emby-Token": self.api_key,
            "Authorization": (
                f'MediaBrowser Client="SpotDeck", Device="Terminal", '
                f'DeviceId="spotdeck-cli", Version="{__version__}", Token="{self.api_key}"'
            ),
            "Accept": "application/json",
        }

    def _ensure_user_id(self) -> str:
        if self.user_id:
            return self.user_id
        data = self._request("GET", "/Users/Me")
        if isinstance(data, dict) and data.get("Id"):
            self.user_id = str(data["Id"])
            return self.user_id
        users = self._request("GET", "/Users")
        if isinstance(users, list) and users and isinstance(users[0], dict) and users[0].get("Id"):
            self.user_id = str(users[0]["Id"])
            return self.user_id
        raise SpotifyAPIError(401, "Jellyfin user_id missing — run `spotdeck auth jellyfin`.")

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        if not self.server_url or not self.api_key:
            raise SpotifyAPIError(
                401, "Jellyfin not configured. Run `spotdeck auth jellyfin`."
            )
        resp = self._http.request(
            method, path, params=params, json=json_body, headers=self._headers()
        )
        if resp.status_code == 204 or not resp.content:
            return None
        if resp.status_code >= 400:
            raise SpotifyAPIError(resp.status_code, f"Jellyfin HTTP {resp.status_code}: {resp.text}")
        try:
            return resp.json()
        except ValueError:
            return None

    def _item_to_track(self, raw: dict[str, Any]) -> Track:
        iid = str(raw.get("Id") or "")
        artists = [str(a) for a in (raw.get("Artists") or []) if a]
        if not artists and raw.get("AlbumArtist"):
            artists = [str(raw["AlbumArtist"])]
        ticks = int(raw.get("RunTimeTicks") or 0)
        dur_ms = ticks // 10_000 if ticks > 0 else 0
        album_id = str(raw.get("AlbumId") or "")
        img = (
            f"{self.server_url}/Items/{iid}/Images/Primary?api_key={urllib.parse.quote(self.api_key)}"
            if iid and self.server_url
            else ""
        )
        year = str(raw.get("ProductionYear") or "")
        user_data = raw.get("UserData") or {}
        if isinstance(user_data, dict) and user_data.get("IsFavorite"):
            self._favorite_ids.add(iid)
        return Track(
            id=iid,
            uri=f"jellyfin:track:{iid}" if iid else "",
            name=str(raw.get("Name") or "Unknown Track"),
            artists=artists or ["Jellyfin Artist"],
            album=str(raw.get("Album") or "Jellyfin"),
            duration_ms=dur_ms,
            image_url=img,
            release_date=f"{year}-01-01" if len(year) == 4 else year,
            album_id=album_id,
            permalink_url=f"{self.server_url}/web/index.html#!/details?id={iid}" if iid else self.server_url,
        )

    def _resolve_stream_url(self, track: Track) -> str:
        iid = _strip_jf_id(track.id or track.uri)
        qs = urllib.parse.urlencode(
            {
                "static": "true",
                "api_key": self.api_key,
            }
        )
        return f"{self.server_url}/Audio/{iid}/stream?{qs}"

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        uid = self._ensure_user_id()
        data = (
            self._request(
                "GET",
                f"/Users/{uid}/Items",
                params={
                    "IncludeItemTypes": "Audio",
                    "Recursive": "true",
                    "SearchTerm": query,
                    "Limit": max(1, min(50, int(limit))),
                },
            )
            or {}
        )
        items = data.get("Items") or []
        tracks = [self._item_to_track(i) for i in items if isinstance(i, dict) and i.get("Id")]
        self._remember_tracks(tracks)
        return tracks

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        uid = self._ensure_user_id()
        data = (
            self._request(
                "GET",
                f"/Users/{uid}/Items",
                params={
                    "IncludeItemTypes": "Playlist",
                    "Recursive": "true",
                    "Limit": max(1, min(100, int(limit))),
                },
            )
            or {}
        )
        out: list[Playlist] = []
        for raw in data.get("Items") or []:
            if not isinstance(raw, dict) or not raw.get("Id"):
                continue
            pid = str(raw["Id"])
            out.append(
                Playlist(
                    id=pid,
                    uri=f"jellyfin:playlist:{pid}",
                    name=str(raw.get("Name") or "Untitled Playlist"),
                    owner="Jellyfin",
                    total_tracks=int(raw.get("ChildCount") or 0),
                    public=False,
                )
            )
        return out

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        uid = self._ensure_user_id()
        pid = _strip_jf_id(playlist_id)
        data = self._request("GET", f"/Playlists/{pid}/Items", params={"UserId": uid}) or {}
        items = data.get("Items") or []
        tracks = [self._item_to_track(i) for i in items if isinstance(i, dict) and i.get("Id")]
        self._remember_tracks(tracks)
        return tracks

    def create_playlist(
        self, name: str, description: str = "", public: bool = False
    ) -> Playlist:
        uid = self._ensure_user_id()
        data = (
            self._request(
                "POST",
                "/Playlists",
                json_body={"Name": name, "UserId": uid, "MediaType": "Audio"},
            )
            or {}
        )
        pid = str(data.get("Id") or "")
        return Playlist(pid, f"jellyfin:playlist:{pid}", name, "Jellyfin", 0, public, description)

    def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        uid = self._ensure_user_id()
        pid = _strip_jf_id(playlist_id)
        ids = [_strip_jf_id(u) for u in uris if u]
        if ids:
            self._request(
                "POST",
                f"/Playlists/{pid}/Items",
                params={"ids": ",".join(ids), "userId": uid},
            )

    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None:
        self.add_items_to_playlist(playlist_id, uris)

    def _refresh_favorites(self) -> None:
        if (time.time() - self._fav_loaded_at) < 120.0 and self._favorite_ids:
            return
        tracks = self.get_saved_tracks(limit=200)
        self._favorite_ids = {t.id for t in tracks}
        self._fav_loaded_at = time.time()

    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]:
        self._refresh_favorites()
        return [_strip_jf_id(tid) in self._favorite_ids for tid in track_ids]

    def save_tracks(self, track_ids: list[str]) -> None:
        uid = self._ensure_user_id()
        for tid in track_ids:
            clean = _strip_jf_id(tid)
            if clean:
                self._request("POST", f"/Users/{uid}/FavoriteItems/{clean}")
                self._favorite_ids.add(clean)

    def remove_saved_tracks(self, track_ids: list[str]) -> None:
        uid = self._ensure_user_id()
        for tid in track_ids:
            clean = _strip_jf_id(tid)
            if clean:
                self._request("DELETE", f"/Users/{uid}/FavoriteItems/{clean}")
                self._favorite_ids.discard(clean)

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        uid = self._ensure_user_id()
        data = (
            self._request(
                "GET",
                f"/Users/{uid}/Items",
                params={
                    "IncludeItemTypes": "Audio",
                    "Recursive": "true",
                    "IsFavorite": "true",
                    "Limit": max(1, min(200, int(limit))),
                },
            )
            or {}
        )
        items = data.get("Items") or []
        tracks = [self._item_to_track(i) for i in items if isinstance(i, dict) and i.get("Id")]
        self._remember_tracks(tracks)
        return tracks

    def get_album_tracks(self, album_id: str) -> list[Track]:
        if not album_id:
            return []
        uid = self._ensure_user_id()
        data = (
            self._request(
                "GET",
                f"/Users/{uid}/Items",
                params={
                    "ParentId": album_id,
                    "IncludeItemTypes": "Audio",
                    "SortBy": "IndexNumber",
                },
            )
            or {}
        )
        items = data.get("Items") or []
        tracks = [self._item_to_track(i) for i in items if isinstance(i, dict) and i.get("Id")]
        self._remember_tracks(tracks)
        return tracks


class DemoJellyfinClient:
    """Offline Jellyfin simulator for `--demo` mode."""

    provider_name = "jellyfin"

    def __init__(self) -> None:
        self._tracks = [
            Track("jf_1", "jellyfin:track:jf_1", "NAS Midnight Lossless", ["Home Media Trio"], "Jellyfin Hi-Fi", 250_000, album_id="jf_alb_1"),
            Track("jf_2", "jellyfin:track:jf_2", "Living Room Grooves", ["Home Media Trio"], "Jellyfin Hi-Fi", 204_000, album_id="jf_alb_1"),
        ]
        self._saved: set[str] = {"jf_1"}
        self._devices = [
            Device("jellyfin_web_speaker", "Jellyfin Web Speaker", "Computer", True, 80),
            Device("jellyfin_mpv", "Jellyfin Local (mpv)", "Speaker", False, 80),
        ]
        self._idx = 0
        self._is_playing = True
        self._progress_ms = 6_000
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
        return [Playlist("jf_pl_1", "jellyfin:playlist:jf_pl_1", "Jellyfin Hi-Fi Mix", "Jellyfin", len(self._tracks))]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        return list(self._tracks)

    def create_playlist(self, name: str, description: str = "", public: bool = False) -> Playlist:
        return Playlist("jf_pl_2", "jellyfin:playlist:jf_pl_2", name, "Jellyfin", 0, public, description)

    def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        return

    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None:
        return

    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]:
        return [_strip_jf_id(t) in self._saved for t in track_ids]

    def save_tracks(self, track_ids: list[str]) -> None:
        self._saved.update(_strip_jf_id(t) for t in track_ids)

    def remove_saved_tracks(self, track_ids: list[str]) -> None:
        for t in track_ids:
            self._saved.discard(_strip_jf_id(t))

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        return [t for t in self._tracks if t.id in self._saved][:limit]

    def get_album_tracks(self, album_id: str) -> list[Track]:
        return list(self._tracks)
