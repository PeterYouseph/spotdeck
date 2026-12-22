"""Official YouTube Data API v3 + Official YouTube IFrame Player (via Web Speaker) provider."""

from __future__ import annotations

import html
import json
import random
import re
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from spotdeck.providers.base import track_from_dict, track_to_dict
from spotdeck.spotify import Device, PlaybackState, Playlist, SpotifyAPIError, Track
from spotdeck.webplayer import WebPlayerServer

YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
YT_TRENDING_MUSIC_ID = "youtube:playlist:trending_music"


def _parse_iso8601_duration_ms(iso_str: str) -> int:
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", iso_str or "")
    if not m:
        return 0
    h = int(m.group(1) or 0)
    mins = int(m.group(2) or 0)
    secs = int(m.group(3) or 0)
    return (h * 3600 + mins * 60 + secs) * 1000


def _strip_yt_id(raw: str) -> str:
    clean = raw.strip()
    if clean.startswith("youtube:video:"):
        return clean.removeprefix("youtube:video:")
    if clean.startswith("youtube:playlist:"):
        return clean.removeprefix("youtube:playlist:")
    return clean


def _track_from_yt_snippet(
    video_id: str, snippet: dict[str, Any], duration_ms: int = 0
) -> Track:
    title = html.unescape(str(snippet.get("title") or "YouTube Video"))
    channel = html.unescape(str(snippet.get("channelTitle") or "YouTube"))
    channel_id = str(snippet.get("channelId") or "")
    thumbs = snippet.get("thumbnails") or {}
    img = ""
    for key in ("high", "medium", "default"):
        t_obj = thumbs.get(key)
        if isinstance(t_obj, dict) and t_obj.get("url"):
            img = str(t_obj["url"])
            break
    published = str(snippet.get("publishedAt") or "")[:10]
    return Track(
        id=video_id,
        uri=f"youtube:video:{video_id}",
        name=title,
        artists=[channel],
        album="YouTube",
        duration_ms=duration_ms,
        image_url=img,
        release_date=published,
        album_id=channel_id,
        artist_ids=[channel_id] if channel_id else [],
        permalink_url=f"https://www.youtube.com/watch?v={video_id}",
    )


class YouTubeClient:
    """Official YouTube Data API v3 client driving playback through Web Speaker's YouTube IFrame Player."""

    provider_name = "youtube"

    def __init__(
        self,
        api_key: str,
        *,
        channel_id: str = "",
        playlist_ids: list[str] | None = None,
        library_path: Path | None = None,
        web_player: WebPlayerServer | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.channel_id = channel_id.strip()
        self.playlist_ids = [p.strip() for p in (playlist_ids or []) if p.strip()]
        self._library_path = library_path
        self._web_player = web_player
        self._http = httpx.Client(
            base_url=YOUTUBE_API_BASE,
            timeout=timeout,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        )
        self._lock = threading.Lock()
        self._track_cache: dict[str, Track] = {}
        self._liked_tracks: dict[str, Track] = {}
        self._local_playlists: dict[str, tuple[Playlist, list[Track]]] = {}
        self._load_local_library()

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

    def bucket_cooldown_remaining(self, bucket: str = "player") -> float:
        return 0.0

    @property
    def rate_limit_remaining(self) -> float:
        return 0.0

    def close(self) -> None:
        self._http.close()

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
                t = track_from_dict(item, default_album="YouTube")
                self._liked_tracks[t.id] = t
                self._remember_tracks([t])
        for pl_raw in raw.get("playlists") or []:
            if not isinstance(pl_raw, dict) or not pl_raw.get("id"):
                continue
            tracks = [
                track_from_dict(t, default_album="YouTube")
                for t in (pl_raw.get("tracks") or [])
                if isinstance(t, dict) and t.get("id")
            ]
            pid = str(pl_raw["id"])
            pl = Playlist(
                id=pid,
                uri=str(pl_raw.get("uri") or f"youtube:local:{pid}"),
                name=str(pl_raw.get("name") or "Untitled"),
                owner=str(pl_raw.get("owner") or "you (local)"),
                total_tracks=len(tracks),
                public=False,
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

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self.api_key:
            raise SpotifyAPIError(
                401, "Missing YouTube Data API v3 key. Run `spotdeck auth youtube`."
            )
        q = dict(params)
        q["key"] = self.api_key
        resp = self._http.get(path, params=q)
        if resp.status_code >= 400:
            msg = resp.text
            try:
                err = resp.json().get("error", {})
                if isinstance(err, dict) and err.get("message"):
                    msg = str(err["message"])
            except ValueError:
                pass
            raise SpotifyAPIError(resp.status_code, f"YouTube API: {msg}")
        return dict(resp.json() or {})

    def _enrich_durations(self, tracks: list[Track]) -> list[Track]:
        ids = [t.id for t in tracks if t.id and t.duration_ms <= 0][:50]
        if not ids:
            return tracks
        try:
            data = self._get(
                "/videos",
                {"part": "contentDetails", "id": ",".join(ids)},
            )
            dur_map = {
                str(item.get("id")): _parse_iso8601_duration_ms(
                    str((item.get("contentDetails") or {}).get("duration") or "")
                )
                for item in data.get("items") or []
                if isinstance(item, dict) and item.get("id")
            }
            for t in tracks:
                if t.id in dur_map and dur_map[t.id] > 0:
                    t.duration_ms = dur_map[t.id]
        except Exception:
            pass
        return tracks

    def _active_device(self) -> Device:
        return Device(
            id="youtube_web_speaker",
            name="YouTube IFrame (Web Speaker)",
            type="Computer",
            is_active=True,
            volume_percent=self._volume_percent,
        )

    def _start_track(self, track: Track) -> None:
        if not self._web_player or not self._web_player.is_running:
            raise SpotifyAPIError(
                503, "YouTube playback requires Web Speaker — press 'w' to start Web Speaker."
            )
        self._web_player.enqueue_youtube_command(
            "yt_play",
            {
                "video_id": track.id,
                "label": f"{track.name} — {track.artist_display}",
                "volume_percent": self._volume_percent,
            },
        )
        self._current_track = track
        self._is_playing = True
        self._progress_ms = 0
        self._last_tick = time.time()

    def _sync_backend_state(self) -> None:
        if not self._current_track or not self._web_player or not self._web_player.is_running:
            return
        st = self._web_player.youtube_status()
        if st.last_heartbeat > 0 and st.video_id == self._current_track.id:
            self._is_playing = st.playing
            self._progress_ms = st.position_ms
            self._volume_percent = st.volume_percent
            if st.duration_ms > 0 and self._current_track.duration_ms <= 0:
                self._current_track.duration_ms = st.duration_ms
            self._last_tick = time.time()
        if self._web_player.consume_youtube_ended():
            if self._repeat == "track" and self._current_track:
                self._start_track(self._current_track)
            elif self._queue:
                self.next_track()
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
        return [self._active_device()]

    def transfer_playback(self, device_id: str, play: bool = True) -> None:
        if play and self._current_track:
            self._start_track(self._current_track)

    def _lookup_track(self, uri_or_id: str) -> Track | None:
        vid = _strip_yt_id(uri_or_id)
        with self._lock:
            if uri_or_id in self._track_cache:
                return self._track_cache[uri_or_id]
            if vid in self._track_cache:
                return self._track_cache[vid]
        if not vid:
            return None
        try:
            data = self._get("/videos", {"part": "snippet,contentDetails", "id": vid})
            items = data.get("items") or []
            if items and isinstance(items[0], dict):
                dur = _parse_iso8601_duration_ms(
                    str((items[0].get("contentDetails") or {}).get("duration") or "")
                )
                t = _track_from_yt_snippet(vid, items[0].get("snippet") or {}, dur)
                self._remember_tracks([t])
                return t
        except Exception:
            return None
        return None

    def play(
        self,
        context_uri: str | None = None,
        uris: list[str] | None = None,
        device_id: str | None = None,
    ) -> None:
        if context_uri:
            if context_uri.startswith("spotify:station:"):
                raise SpotifyAPIError(404, "Spotify station URI not applicable on YouTube")
            self._context_uri = context_uri
            tracks = self.get_playlist_tracks(context_uri)
            if not tracks:
                raise SpotifyAPIError(404, "YouTube playlist has no playable items")
            if self._shuffle and len(tracks) > 1:
                tracks = list(tracks)
                random.shuffle(tracks)
            self._queue = list(tracks[1:])
            self._start_track(tracks[0])
            return
        if uris:
            resolved = [t for u in uris if (t := self._lookup_track(u)) is not None]
            if not resolved:
                raise SpotifyAPIError(404, "Could not resolve YouTube video")
            if len(resolved) > 1:
                self._queue = list(resolved[1:]) + self._queue
            self._start_track(resolved[0])
            return
        if self._current_track and self._web_player and self._web_player.is_running:
            self._web_player.enqueue_youtube_command("yt_resume")
            self._is_playing = True
            self._last_tick = time.time()
        elif self._queue:
            self.next_track()

    def pause(self, device_id: str | None = None) -> None:
        if self._web_player and self._web_player.is_running:
            self._web_player.enqueue_youtube_command("yt_pause")
        self._is_playing = False

    def next_track(self) -> None:
        if self._current_track:
            self._history.append(self._current_track)
            self._history = self._history[-50:]
        if not self._queue:
            if self._repeat == "context" and self._history:
                self._queue = list(self._history)
                self._history.clear()
            else:
                self.pause()
                return
        self._start_track(self._queue.pop(0))

    def previous_track(self) -> None:
        if self._progress_ms > 4_000 and self._current_track:
            self.seek(0)
            return
        if self._history:
            prev = self._history.pop()
            if self._current_track:
                self._queue.insert(0, self._current_track)
            self._start_track(prev)
        elif self._current_track:
            self.seek(0)

    def seek(self, position_ms: int) -> None:
        clamped = max(0, int(position_ms))
        if self._web_player and self._web_player.is_running:
            self._web_player.enqueue_youtube_command("yt_seek", clamped)
        self._progress_ms = clamped
        self._last_tick = time.time()

    def set_volume(self, volume_percent: int) -> None:
        clamped = max(0, min(100, int(volume_percent)))
        self._volume_percent = clamped
        if self._web_player and self._web_player.is_running:
            self._web_player.enqueue_youtube_command("yt_volume", clamped)

    def set_shuffle(self, state: bool) -> None:
        self._shuffle = bool(state)
        if self._shuffle and len(self._queue) > 1:
            random.shuffle(self._queue)

    def set_repeat(self, state: str) -> None:
        self._repeat = state if state in ("off", "context", "track") else "off"

    def get_queue(self) -> list[Track]:
        return list(self._queue)

    def add_to_queue(self, uri: str) -> None:
        t = self._lookup_track(uri)
        if t:
            self._queue.append(t)

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        safe_limit = max(1, min(25, int(limit)))
        data = self._get(
            "/search",
            {
                "part": "snippet",
                "type": "video",
                "videoCategoryId": "10",  # Music category
                "q": query,
                "maxResults": safe_limit,
            },
        )
        tracks: list[Track] = []
        for item in data.get("items") or []:
            if not isinstance(item, dict):
                continue
            vid = str((item.get("id") or {}).get("videoId") or "")
            if vid:
                tracks.append(_track_from_yt_snippet(vid, item.get("snippet") or {}))
        tracks = self._enrich_durations(tracks)
        self._remember_tracks(tracks)
        return tracks

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        playlists: list[Playlist] = [
            Playlist(
                id=YT_TRENDING_MUSIC_ID,
                uri=YT_TRENDING_MUSIC_ID,
                name="YouTube Trending Music",
                owner="YouTube",
                total_tracks=20,
                public=True,
            )
        ]
        for pl, _ in self._local_playlists.values():
            playlists.append(pl)

        if self.playlist_ids:
            try:
                data = self._get(
                    "/playlists",
                    {
                        "part": "snippet,contentDetails",
                        "id": ",".join(self.playlist_ids[:25]),
                    },
                )
                for item in data.get("items") or []:
                    if not isinstance(item, dict) or not item.get("id"):
                        continue
                    sn = item.get("snippet") or {}
                    cd = item.get("contentDetails") or {}
                    pid = str(item["id"])
                    playlists.append(
                        Playlist(
                            id=pid,
                            uri=f"youtube:playlist:{pid}",
                            name=html.unescape(str(sn.get("title") or pid)),
                            owner=html.unescape(str(sn.get("channelTitle") or "YouTube")),
                            total_tracks=int(cd.get("itemCount") or 0),
                            public=True,
                        )
                    )
            except Exception:
                pass
        elif self.channel_id:
            try:
                data = self._get(
                    "/playlists",
                    {
                        "part": "snippet,contentDetails",
                        "channelId": self.channel_id,
                        "maxResults": 25,
                    },
                )
                for item in data.get("items") or []:
                    if not isinstance(item, dict) or not item.get("id"):
                        continue
                    sn = item.get("snippet") or {}
                    cd = item.get("contentDetails") or {}
                    pid = str(item["id"])
                    playlists.append(
                        Playlist(
                            id=pid,
                            uri=f"youtube:playlist:{pid}",
                            name=html.unescape(str(sn.get("title") or pid)),
                            owner=html.unescape(str(sn.get("channelTitle") or "YouTube")),
                            total_tracks=int(cd.get("itemCount") or 0),
                            public=True,
                        )
                    )
            except Exception:
                pass
        return playlists[:limit]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        if playlist_id == YT_TRENDING_MUSIC_ID:
            data = self._get(
                "/videos",
                {
                    "part": "snippet,contentDetails",
                    "chart": "mostPopular",
                    "videoCategoryId": "10",
                    "maxResults": 20,
                },
            )
            tracks = [
                _track_from_yt_snippet(
                    str(item["id"]),
                    item.get("snippet") or {},
                    _parse_iso8601_duration_ms(
                        str((item.get("contentDetails") or {}).get("duration") or "")
                    ),
                )
                for item in data.get("items") or []
                if isinstance(item, dict) and item.get("id")
            ]
            self._remember_tracks(tracks)
            return tracks

        for pid, (pl, ltracks) in self._local_playlists.items():
            if playlist_id in (pid, pl.uri):
                return list(ltracks)

        clean_pid = _strip_yt_id(playlist_id)
        data = self._get(
            "/playlistItems",
            {"part": "snippet", "playlistId": clean_pid, "maxResults": 50},
        )
        tracks = []
        for item in data.get("items") or []:
            if not isinstance(item, dict):
                continue
            sn = item.get("snippet") or {}
            vid = str((sn.get("resourceId") or {}).get("videoId") or "")
            if vid:
                tracks.append(_track_from_yt_snippet(vid, sn))
        tracks = self._enrich_durations(tracks)
        self._remember_tracks(tracks)
        return tracks

    def create_playlist(
        self, name: str, description: str = "", public: bool = False
    ) -> Playlist:
        pid = f"yt_local_{int(time.time())}_{len(self._local_playlists) + 1}"
        pl = Playlist(pid, f"youtube:local:{pid}", name, "you (local)", 0, public, description)
        self._local_playlists[pid] = (pl, [])
        self._save_local_library()
        return pl

    def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        target = next(
            (pid for pid, (pl, _) in self._local_playlists.items() if playlist_id in (pid, pl.uri)),
            None,
        )
        if target is None:
            raise SpotifyAPIError(403, "Public YouTube playlists are read-only — create a local playlist.")
        pl, tracks = self._local_playlists[target]
        for u in uris:
            t = self._lookup_track(u)
            if t:
                tracks.append(t)
        pl.total_tracks = len(tracks)
        self._save_local_library()

    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None:
        target = next(
            (pid for pid, (pl, _) in self._local_playlists.items() if playlist_id in (pid, pl.uri)),
            None,
        )
        if target is None:
            raise SpotifyAPIError(403, "Public YouTube playlists are read-only.")
        pl, _ = self._local_playlists[target]
        new_tracks = [t for u in uris if (t := self._lookup_track(u)) is not None]
        pl.total_tracks = len(new_tracks)
        self._local_playlists[target] = (pl, new_tracks)
        self._save_local_library()

    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]:
        return [_strip_yt_id(tid) in self._liked_tracks for tid in track_ids]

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
            clean = _strip_yt_id(tid)
            if clean in self._liked_tracks:
                del self._liked_tracks[clean]
                changed = True
        if changed:
            self._save_local_library()

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        return list(self._liked_tracks.values())[:limit]

    def get_album_tracks(self, album_id: str) -> list[Track]:
        if not album_id:
            return []
        data = self._get(
            "/search",
            {
                "part": "snippet",
                "type": "video",
                "channelId": album_id,
                "maxResults": 15,
            },
        )
        tracks = [
            _track_from_yt_snippet(str((i.get("id") or {}).get("videoId")), i.get("snippet") or {})
            for i in data.get("items") or []
            if isinstance(i, dict) and (i.get("id") or {}).get("videoId")
        ]
        tracks = self._enrich_durations(tracks)
        self._remember_tracks(tracks)
        return tracks


class DemoYouTubeClient:
    """Offline YouTube simulator for `--demo` mode."""

    provider_name = "youtube"

    def __init__(self) -> None:
        self._tracks = [
            Track("dQw4w9WgXcQ", "youtube:video:dQw4w9WgXcQ", "Boiler Room Live Set (Full)", ["Club Sessions"], "YouTube", 212_000, album_id="UC_demo_1", permalink_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            Track("jfKfPfyJRdk", "youtube:video:jfKfPfyJRdk", "lofi hip hop radio - beats to relax/study to", ["Lofi Girl"], "YouTube", 240_000, album_id="UC_demo_2", permalink_url="https://www.youtube.com/watch?v=jfKfPfyJRdk"),
        ]
        self._saved: set[str] = {"dQw4w9WgXcQ"}
        self._device = Device("youtube_web_speaker", "YouTube IFrame (Web Speaker)", "Computer", True, 80)
        self._idx = 0
        self._is_playing = True
        self._progress_ms = 14_000
        self._queue: list[Track] = [self._tracks[1]]

    def get_playback(self) -> PlaybackState | None:
        return PlaybackState(self._is_playing, self._progress_ms, self._tracks[self._idx], self._device, fetched_at=time.time())

    def get_devices(self) -> list[Device]:
        return [self._device]

    def transfer_playback(self, device_id: str, play: bool = True) -> None:
        self._is_playing = play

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
        self._device.volume_percent = max(0, min(100, int(volume_percent)))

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
        return [Playlist(YT_TRENDING_MUSIC_ID, YT_TRENDING_MUSIC_ID, "YouTube Trending Music", "YouTube", len(self._tracks), True)]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        return list(self._tracks)

    def create_playlist(self, name: str, description: str = "", public: bool = False) -> Playlist:
        return Playlist("yt_local_1", "youtube:local:1", name, "you", 0, public, description)

    def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        return

    def replace_playlist_items(self, playlist_id: str, uris: list[str]) -> None:
        return

    def check_saved_tracks(self, track_ids: list[str]) -> list[bool]:
        return [_strip_yt_id(tid) in self._saved for tid in track_ids]

    def save_tracks(self, track_ids: list[str]) -> None:
        self._saved.update(_strip_yt_id(t) for t in track_ids)

    def remove_saved_tracks(self, track_ids: list[str]) -> None:
        for t in track_ids:
            self._saved.discard(_strip_yt_id(t))

    def get_saved_tracks(self, limit: int = 30) -> list[Track]:
        return [t for t in self._tracks if t.id in self._saved][:limit]

    def get_album_tracks(self, album_id: str) -> list[Track]:
        return list(self._tracks)
