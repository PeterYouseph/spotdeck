"""Go to Radio engine: tries Spotify station URI first, falls back to DIY Seed Radio."""

from __future__ import annotations

from dataclasses import dataclass, field

from spotdeck.config import VibeConfig
from spotdeck.spotify import Playlist, SpotifyAPIError, SpotifyClientProtocol, Track
from spotdeck.vibe import generate_vibe_tracks


@dataclass
class RadioResult:
    mode: str  # "spotify-station" | "diy-seed-radio"
    seed_label: str
    station_uri: str = ""
    queued_count: int = 0
    tracks: list[Track] = field(default_factory=list)


def start_radio(
    client: SpotifyClientProtocol,
    *,
    track: Track | None = None,
    playlist: Playlist | None = None,
    query: str = "",
    count: int = 8,
    device_id: str | None = None,
    use_external: bool = True,
    vibe_cfg: VibeConfig | None = None,
) -> RadioResult:
    """Start Song/Playlist/Query Radio via Spotify station URI with automatic DIY fallback."""
    vibe = vibe_cfg or VibeConfig()
    seed_track = track
    station_uri = ""
    seed_label = ""
    prompt = ""

    if playlist is not None and playlist.id:
        station_uri = f"spotify:station:playlist:{playlist.id}"
        seed_label = f"Playlist '{playlist.name}'"
        prompt = playlist.name
        if seed_track is None:
            try:
                pl_tracks = client.get_playlist_tracks(playlist.id)
                if pl_tracks:
                    seed_track = pl_tracks[0]
                    prompt = f"{seed_track.artist_display} {playlist.name}"
            except Exception:
                pass
    elif seed_track is not None and seed_track.id:
        station_uri = f"spotify:station:track:{seed_track.id}"
        seed_label = f"{seed_track.name} — {seed_track.artist_display}"
        prompt = f"{seed_track.artist_display} {seed_track.name}"
    elif query.strip():
        hits = client.search_tracks(query.strip(), limit=1)
        if hits:
            seed_track = hits[0]
            station_uri = f"spotify:station:track:{seed_track.id}"
            seed_label = f"{seed_track.name} — {seed_track.artist_display}"
            prompt = f"{seed_track.artist_display} {query.strip()}"
        else:
            seed_label = query.strip()
            prompt = query.strip()
    else:
        raise ValueError("Provide a track, playlist, or query to start Radio.")

    # 1. Try Spotify's native station URI first
    if station_uri:
        try:
            client.play(context_uri=station_uri, device_id=device_id)
            return RadioResult(
                mode="spotify-station",
                seed_label=seed_label,
                station_uri=station_uri,
            )
        except SpotifyAPIError:
            pass

    # 2. Seamless DIY Seed Radio fallback (works on all 2026 Dev Mode accounts!)
    vibe_res = generate_vibe_tracks(
        client,
        prompt or seed_label,
        count=max(3, min(15, count)),
        queue_tracks=False,
        use_external=use_external,
        lastfm_api_key=vibe.lastfm_api_key,
        ollama_url=vibe.ollama_url,
        ollama_model=vibe.ollama_model,
        seed_track=seed_track,
    )

    queued = 0
    if seed_track is not None and seed_track.uri and playlist is None:
        # Ensure seed track is playing (or keep current playing if already active)
        cur = client.get_playback()
        if not cur or not cur.track or cur.track.id != seed_track.id:
            try:
                client.play(uris=[seed_track.uri], device_id=device_id)
            except Exception:
                pass
    elif vibe_res.tracks:
        try:
            client.play(uris=[vibe_res.tracks[0].uri], device_id=device_id)
        except Exception:
            pass

    for t in vibe_res.tracks:
        try:
            client.add_to_queue(t.uri)
            queued += 1
        except Exception:
            break

    return RadioResult(
        mode=f"diy-radio ({vibe_res.engine})",
        seed_label=seed_label,
        station_uri=station_uri,
        queued_count=queued,
        tracks=vibe_res.tracks,
    )
