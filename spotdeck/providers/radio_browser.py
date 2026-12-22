"""Free open Radio Browser API client (40,000+ live internet radio stations, zero API key)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx

from spotdeck import __version__
from spotdeck.providers.base import DirectAudioClientBase
from spotdeck.spotify import Device, PlaybackState, Playlist, SpotifyAPIError, Track
from spotdeck.webplayer import WebPlayerServer

RADIO_MIRRORS = (
    "https://de1.api.radio-browser.info/json",
    "https://fr1.api.radio-browser.info/json",
    "https://nl1.api.radio-browser.info/json",
    "https://at1.api.radio-browser.info/json",
)

GENRE_COLLECTIONS: tuple[tuple[str, str, str], ...] = (
    ("radio:genre:top", "Top Global Live Radio", ""),
    ("radio:genre:lofi", "Lo-Fi & Chill Beats Radio", "lofi"),
    ("radio:genre:electronic", "Electronic & Techno Radio", "electronic"),
    ("radio:genre:jazz", "Jazz & Soul Radio", "jazz"),
    ("radio:genre:rock", "Rock & Indie Radio", "rock"),
    ("radio:genre:brazil", "Brazil / MPB / Funk Radio", "brazil"),
    ("radio:genre:ambient", "Ambient & Deep Focus Radio", "ambient"),
)


def _station_to_track(raw: dict[str, Any]) -> Track:
    uuid = str(raw.get("stationuuid") or raw.get("changeuuid") or "")
    name = str(raw.get("name") or "Live Radio Station").strip()
    country = str(raw.get("countrycode") or raw.get("country") or "Live").strip()
    tags_raw = str(raw.get("tags") or "")
    first_tag = tags_raw.split(",")[0].strip() if tags_raw else "Live Radio"
    bitrate = int(raw.get("bitrate") or 0)
    codec = str(raw.get("codec") or "").strip()
    meta = f"{country}" + (f" · {codec} {bitrate}k" if bitrate else "")
    stream_url = str(raw.get("url_resolved") or raw.get("url") or "").strip()
    favicon = str(raw.get("favicon") or "").strip()
    homepage = str(raw.get("homepage") or stream_url).strip()

    return Track(
        id=uuid,
        uri=f"radio:station:{uuid}" if uuid else "",
        name=name,
        artists=[meta],
        album=first_tag or "Live Radio",
        duration_ms=0,
        image_url=favicon if favicon.startswith("http") else "",
        album_id=first_tag,
        permalink_url=homepage,
    )


class RadioBrowserClient(DirectAudioClientBase):
    """Open Radio Browser client with curated live genres, search, favorites, and Web Speaker / mpv playback."""

    provider_name = "radio"
    device_prefix = "radio"
    display_label = "Radio Browser"
    is_live_stream = True

    def __init__(
        self,
        *,
        library_path: Path | None = None,
        web_player: WebPlayerServer | None = None,
        audio_backend: str = "web_speaker",
        mpv_binary: str = "mpv",
        timeout: float = 10.0,
    ) -> None:
        super().__init__(
            library_path=library_path,
            web_player=web_player,
            audio_backend=audio_backend,
            mpv_binary=mpv_binary,
        )
        self._stream_urls: dict[str, str] = {}
        self._http = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": f"SpotDeck/{__version__}"},
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        )

    def close(self) -> None:
        super().close()
        self._http.close()

    def _get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        last_exc: Exception | None = None
        for base in RADIO_MIRRORS:
            try:
                resp = self._http.get(f"{base}{path}", params=params)
                if resp.status_code == 200:
                    return resp.json()
            except Exception as exc:
                last_exc = exc
                continue
        if last_exc:
            raise SpotifyAPIError(503, f"Radio Browser unreachable: {last_exc}")
        raise SpotifyAPIError(503, "Radio Browser API returned no data")

    def _ingest_stations(self, raw_list: Any) -> list[Track]:
        tracks: list[Track] = []
        if not isinstance(raw_list, list):
            return tracks
        for raw in raw_list:
            if not isinstance(raw, dict):
                continue
            stream_url = str(raw.get("url_resolved") or raw.get("url") or "").strip()
            if not stream_url.startswith("http"):
                continue
            t = _station_to_track(raw)
            if not t.id:
                continue
            self._stream_urls[t.id] = stream_url
            tracks.append(t)
        self._remember_tracks(tracks)
        return tracks

    def _resolve_stream_url(self, track: Track) -> str:
        if track.id in self._stream_urls:
            return self._stream_urls[track.id]
        # Lookup station by UUID if restored from local favorites
        try:
            data = self._get_json(f"/stations/byuuid/{track.id}")
            tracks = self._ingest_stations(data)
            if tracks and track.id in self._stream_urls:
                return self._stream_urls[track.id]
        except Exception:
            pass
        if track.permalink_url.startswith("http"):
            return track.permalink_url
        raise SpotifyAPIError(404, f"Stream URL unavailable for station '{track.name}'")

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        safe_limit = max(1, min(40, int(limit)))
        q = query.strip()
        if not q:
            data = self._get_json(
                "/stations/topvote",
                params={"limit": safe_limit, "hidebroken": "true"},
            )
            return self._ingest_stations(data)[:safe_limit]

        # Try combined name search first, then tag search if sparse
        by_name = self._ingest_stations(
            self._get_json(
                "/stations/search",
                params={
                    "name": q,
                    "limit": safe_limit,
                    "hidebroken": "true",
                    "order": "clickcount",
                    "reverse": "true",
                },
            )
        )
        if len(by_name) >= safe_limit:
            return by_name[:safe_limit]
        by_tag = self._ingest_stations(
            self._get_json(
                "/stations/search",
                params={
                    "tag": q.lower(),
                    "limit": safe_limit,
                    "hidebroken": "true",
                    "order": "clickcount",
                    "reverse": "true",
                },
            )
        )
        seen = {t.id for t in by_name}
        merged = list(by_name)
        for t in by_tag:
            if t.id not in seen:
                seen.add(t.id)
                merged.append(t)
        return merged[:safe_limit]

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        playlists: list[Playlist] = [
            Playlist(
                id=gid,
                uri=gid,
                name=label,
                owner="Radio Browser",
                total_tracks=20,
                public=True,
                description=f"Live internet radio stations ({tag or 'top global'}).",
            )
            for gid, label, tag in GENRE_COLLECTIONS
        ]
        for pl, _ in self._local_playlists.values():
            playlists.append(pl)
        return playlists[:limit]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        for gid, _label, tag in GENRE_COLLECTIONS:
            if playlist_id == gid:
                if not tag:
                    data = self._get_json(
                        "/stations/topclick",
                        params={"limit": 20, "hidebroken": "true"},
                    )
                else:
                    data = self._get_json(
                        "/stations/search",
                        params={
                            "tag": tag,
                            "limit": 20,
                            "hidebroken": "true",
                            "order": "clickcount",
                            "reverse": "true",
                        },
                    )
                return self._ingest_stations(data)
        return super().get_playlist_tracks(playlist_id)

    def get_album_tracks(self, album_id: str) -> list[Track]:
        if not album_id:
            return []
        return self.search_tracks(album_id, limit=15)


class DemoRadioBrowserClient:
    """Offline Radio Browser simulator for `--demo` mode."""

    provider_name = "radio"

    def __init__(self) -> None:
        self._stations: list[Track] = [
            Track(
                id="rad_1",
                uri="radio:station:rad_1",
                name="SomaFM Groove Salad",
                artists=["US · MP3 128k"],
                album="ambient",
                duration_ms=0,
                album_id="ambient",
                permalink_url="https://somafm.com/groovesalad/",
            ),
            Track(
                id="rad_2",
                uri="radio:station:rad_2",
                name="Nightwave Plaza (Vaporwave)",
                artists=["JP · MP3 192k"],
                album="lofi",
                duration_ms=0,
                album_id="lofi",
                permalink_url="https://plaza.one/",
            ),
            Track(
                id="rad_3",
                uri="radio:station:rad_3",
                name="Berlin Underground Techno FM",
                artists=["DE · AAC 160k"],
                album="techno",
                duration_ms=0,
                album_id="techno",
                permalink_url="https://example.org/techno",
            ),
        ]
        self._saved: set[str] = {"rad_1"}
        self._devices = [
            Device("radio_web_speaker", "Radio Browser Web Speaker", "Computer", True, 75),
            Device("radio_mpv", "Radio Browser Local (mpv)", "Speaker", False, 75),
        ]
        self._idx = 0
        self._is_playing = True
        self._queue: list[Track] = [self._stations[1], self._stations[2]]

    def get_playback(self) -> PlaybackState | None:
        return PlaybackState(
            is_playing=self._is_playing,
            progress_ms=0,
            track=self._stations[self._idx],
            device=next((d for d in self._devices if d.is_active), self._devices[0]),
            shuffle_state=False,
            repeat_state="off",
            context_uri="radio:genre:top",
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
            for i, s in enumerate(self._stations):
                if s.uri == uris[0] or s.id == uris[0]:
                    self._idx = i
                    break
        self._is_playing = True

    def pause(self, device_id: str | None = None) -> None:
        self._is_playing = False

    def next_track(self) -> None:
        self._idx = (self._idx + 1) % len(self._stations)

    def previous_track(self) -> None:
        self._idx = (self._idx - 1) % len(self._stations)

    def seek(self, position_ms: int) -> None:
        return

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
        for s in self._stations:
            if s.uri == uri or s.id == uri:
                self._queue.append(s)

    def search_tracks(self, query: str, limit: int = 10) -> list[Track]:
        q = query.strip().lower()
        matches = [s for s in self._stations if q in s.name.lower() or q in s.album.lower()]
        return (matches or self._stations)[:limit]

    def get_user_playlists(self, limit: int = 50) -> list[Playlist]:
        return [
            Playlist(gid, gid, label, "Radio Browser", len(self._stations), True)
            for gid, label, _ in GENRE_COLLECTIONS[:3]
        ][:limit]

    def get_playlist_tracks(self, playlist_id: str) -> list[Track]:
        return list(self._stations)

    def create_playlist(self, name: str, description: str = "", public: bool = False) -> Playlist:
        return Playlist("rad_local_1", "radio:local:1", name, "you", 0, public, description)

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
        return [s for s in self._stations if s.id in self._saved][:limit]

    def get_album_tracks(self, album_id: str) -> list[Track]:
        return list(self._stations)
