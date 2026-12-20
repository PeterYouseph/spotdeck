"""DIY Mood/Vibe Queue DJ — zero-cost replacement for Spotify's removed /recommendations."""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

from spotdeck.spotify import SpotifyClientProtocol, Track

USER_AGENT = "SpotDeck/0.3.0 (https://github.com/PeterYouseph/spotdeck)"

# Built-in vibe keyword expansions so Vibe DJ always works offline/zero-key
VIBE_SEEDS: dict[str, list[str]] = {
    "lofi": ["lofi hip hop study beats", "chillhop instrumental", "jazzhop late night"],
    "coding": ["synthwave instrumental", "ambient electronic focus", "deep focus beats"],
    "focus": ["deep focus instrumental", "minimal piano study", "ambient electronic"],
    "synth": ["retrowave synthwave", "outrun midnight drive", "cyberpunk darksynth"],
    "chill": ["downtempo chillout", "bossa nova acoustic", "indie chill evening"],
    "hype": ["electronic drum and bass", "indie rock energetic", "workout electronic"],
    "jazz": ["modern jazz trio", "midnight saxophone jazz", "bossa nova espresso"],
    "rain": ["rainy day acoustic", "melancholy piano indie", "ambient rain lofi"],
    "rock": ["alternative rock classic", "indie rock guitar", "post rock instrumental"],
}


@dataclass
class VibeResult:
    prompt: str
    engine: str
    tracks: list[Track]
    queued_count: int = 0
    playlist_name: str = ""


def _parse_artist_track_lines(raw_text: str) -> list[str]:
    queries: list[str] = []
    for line in raw_text.splitlines():
        cleaned = re.sub(r"^\s*(?:\d+[\.\)]\s*|[-*•]\s*)", "", line).strip()
        cleaned = cleaned.strip('"').strip("'")
        if len(cleaned) >= 4 and len(cleaned) <= 120:
            queries.append(cleaned)
    return queries


def _query_ollama(prompt: str, count: int, ollama_url: str, model: str) -> list[str]:
    """Optional local LLM track suggestion via Ollama (100% free, local)."""
    sys_prompt = (
        f"Suggest {count} real songs that fit this mood/vibe: {prompt}. "
        "Output ONLY one 'Artist - Song Title' per line, no numbering or commentary."
    )
    try:
        resp = httpx.post(
            f"{ollama_url.rstrip('/')}/api/generate",
            json={"model": model, "prompt": sys_prompt, "stream": False},
            timeout=8.0,
        )
        if resp.status_code == 200:
            text = str(resp.json().get("response") or "")
            return _parse_artist_track_lines(text)[: count * 2]
    except (httpx.HTTPError, ValueError):
        return []
    return []


def _query_lastfm_similar(seed_artist: str, seed_track: str, api_key: str, count: int) -> list[str]:
    """Optional free Last.fm track.getSimilar lookup when API key is configured."""
    if not api_key or not seed_artist or not seed_track:
        return []
    try:
        resp = httpx.get(
            "https://ws.audioscrobbler.com/2.0/",
            params={
                "method": "track.getsimilar",
                "artist": seed_artist,
                "track": seed_track,
                "api_key": api_key,
                "format": "json",
                "limit": max(5, count * 2),
            },
            headers={"User-Agent": USER_AGENT},
            timeout=5.0,
        )
        if resp.status_code == 200:
            items = (resp.json().get("similartracks") or {}).get("track") or []
            out: list[str] = []
            for item in items:
                if isinstance(item, dict):
                    name = str(item.get("name") or "")
                    artist = str((item.get("artist") or {}).get("name") or "")
                    if name and artist:
                        out.append(f"{artist} {name}")
            return out
    except (httpx.HTTPError, ValueError):
        return []
    return []


def _query_musicbrainz_tag(tag_query: str, count: int) -> list[str]:
    """Free, zero-key MusicBrainz recording tag search."""
    words = [w for w in re.findall(r"[a-zA-Z0-9]+", tag_query.lower()) if len(w) >= 3]
    if not words:
        return []
    tag = words[0]
    try:
        resp = httpx.get(
            "https://musicbrainz.org/ws/2/recording/",
            params={"query": f"tag:{tag}", "fmt": "json", "limit": max(5, count * 2)},
            headers={"User-Agent": USER_AGENT},
            timeout=5.0,
        )
        if resp.status_code == 200:
            recs = resp.json().get("recordings") or []
            out: list[str] = []
            for rec in recs:
                if not isinstance(rec, dict):
                    continue
                title = str(rec.get("title") or "")
                credits = rec.get("artist-credit") or []
                artist = ""
                if credits and isinstance(credits[0], dict):
                    artist = str(credits[0].get("name") or "")
                if title and artist:
                    out.append(f"{artist} {title}")
            return out
    except (httpx.HTTPError, ValueError):
        return []
    return []


def expand_vibe_queries(prompt: str) -> list[str]:
    """Expand a natural-language vibe into Spotify-friendly search queries."""
    clean = prompt.strip()
    if not clean:
        return []
    lower = clean.lower()
    queries: list[str] = [clean]
    for key, expansions in VIBE_SEEDS.items():
        if key in lower:
            queries.extend(expansions)
    # Deduplicate preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for q in queries:
        k = q.lower()
        if k not in seen:
            seen.add(k)
            unique.append(q)
    return unique


def generate_vibe_tracks(
    client: SpotifyClientProtocol,
    prompt: str,
    *,
    count: int = 6,
    queue_tracks: bool = False,
    playlist_name: str = "",
    use_external: bool = True,
    lastfm_api_key: str = "",
    ollama_url: str = "",
    ollama_model: str = "llama3.2",
    seed_track: Track | None = None,
) -> VibeResult:
    """Discover tracks matching a mood/vibe and optionally queue or save them."""
    target_count = max(1, min(20, int(count)))
    engine = "spotify-vibe"
    candidate_queries: list[str] = []

    if use_external:
        if ollama_url:
            llm_qs = _query_ollama(prompt, target_count, ollama_url, ollama_model)
            if llm_qs:
                engine = f"ollama:{ollama_model}"
                candidate_queries.extend(llm_qs)

        if not candidate_queries and lastfm_api_key and seed_track:
            lfm_qs = _query_lastfm_similar(
                seed_track.artists[0] if seed_track.artists else "",
                seed_track.name,
                lastfm_api_key,
                target_count,
            )
            if lfm_qs:
                engine = "lastfm-similar"
                candidate_queries.extend(lfm_qs)

        if not candidate_queries and prompt.strip():
            mb_qs = _query_musicbrainz_tag(prompt, target_count)
            if mb_qs:
                engine = "musicbrainz-tag"
                candidate_queries.extend(mb_qs)

    candidate_queries.extend(expand_vibe_queries(prompt))
    if seed_track and seed_track.artists:
        candidate_queries.append(seed_track.artists[0])

    resolved: list[Track] = []
    seen_ids: set[str] = {seed_track.id} if seed_track else set()

    for query in candidate_queries:
        if len(resolved) >= target_count:
            break
        per_q = 2 if engine != "spotify-vibe" else min(10, target_count)
        try:
            hits = client.search_tracks(query, limit=per_q)
        except Exception:
            continue
        for track in hits:
            if track.id and track.id not in seen_ids:
                seen_ids.add(track.id)
                resolved.append(track)
                if len(resolved) >= target_count:
                    break

    queued = 0
    if queue_tracks:
        for track in resolved:
            try:
                client.add_to_queue(track.uri)
                queued += 1
            except Exception:
                break

    created_playlist = ""
    if playlist_name.strip() and resolved:
        pl = client.create_playlist(
            name=playlist_name.strip(),
            description=f"Vibe DJ playlist for '{prompt}' generated by SpotDeck.",
            public=False,
        )
        client.add_items_to_playlist(pl.id, [t.uri for t in resolved])
        created_playlist = pl.name

    return VibeResult(
        prompt=prompt,
        engine=engine,
        tracks=resolved,
        queued_count=queued,
        playlist_name=created_playlist,
    )
