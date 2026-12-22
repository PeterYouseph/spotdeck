"""Tests for SpotifyClient HTTP 429 Retry-After backoff."""

from pathlib import Path

import httpx
import pytest

from spotdeck.auth import SpotifyAuthManager, TokenData, save_token
from spotdeck.spotify import SpotifyAPIError, SpotifyClient


def test_spotify_client_retries_on_http_429(tmp_path: Path, monkeypatch) -> None:
    token_path = tmp_path / "token.json"
    save_token(
        TokenData(access_token="tok_test", token_type="Bearer", expires_at=9_999_999_999.0),
        token_path,
    )
    auth = SpotifyAuthManager("cid", "http://127.0.0.1:8888/callback", token_path)
    calls = {"n": 0}
    sleeps: list[float] = []
    monkeypatch.setattr("spotdeck.spotify.time.sleep", lambda s: sleeps.append(s))

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "2"}, text="rate limited")
        return httpx.Response(200, json={"devices": []})

    with SpotifyClient(auth, max_retries=2, max_retry_wait=5.0) as client:
        client._http = httpx.Client(
            base_url="https://api.spotify.com/v1",
            transport=httpx.MockTransport(handler),
        )
        devices = client.get_devices()

    assert devices == []
    assert calls["n"] == 2
    assert sleeps == [2.0]


def test_spotify_client_raises_after_exhausting_429_retries(tmp_path: Path, monkeypatch) -> None:
    token_path = tmp_path / "token.json"
    save_token(
        TokenData(access_token="tok_test", token_type="Bearer", expires_at=9_999_999_999.0),
        token_path,
    )
    auth = SpotifyAuthManager("cid", "http://127.0.0.1:8888/callback", token_path)
    monkeypatch.setattr("spotdeck.spotify.time.sleep", lambda _s: None)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": {"message": "Too many"}})

    with SpotifyClient(auth, max_retries=1) as client:
        client._http = httpx.Client(
            base_url="https://api.spotify.com/v1",
            transport=httpx.MockTransport(handler),
        )
        with pytest.raises(SpotifyAPIError) as exc_info:
            client.get_devices()

    assert exc_info.value.status_code == 429


def test_spotify_client_enforces_cooldown_without_rearming_long_retry_after(
    tmp_path: Path, monkeypatch
) -> None:
    token_path = tmp_path / "token.json"
    save_token(
        TokenData(access_token="tok_test", token_type="Bearer", expires_at=9_999_999_999.0),
        token_path,
    )
    auth = SpotifyAuthManager("cid", "http://127.0.0.1:8888/callback", token_path)
    network_calls = {"n": 0}
    sleeps: list[float] = []
    monkeypatch.setattr("spotdeck.spotify.time.sleep", lambda s: sleeps.append(s))

    def handler(request: httpx.Request) -> httpx.Response:
        network_calls["n"] += 1
        if request.url.path.startswith("/v1/me/player"):
            return httpx.Response(
                429,
                headers={"Retry-After": "45"},
                json={"error": {"status": 429, "message": "Too many requests", "reason": "QUOTA_EXCEEDED"}},
            )
        if request.url.path.startswith("/v1/me/playlists"):
            return httpx.Response(200, json={"items": [], "next": None})
        return httpx.Response(200, json={"tracks": {"items": []}})

    with SpotifyClient(auth, max_retries=2, max_retry_wait=3.0) as client:
        client._http = httpx.Client(
            base_url="https://api.spotify.com/v1",
            transport=httpx.MockTransport(handler),
        )
        # First /me/player call hits 429 with Retry-After=45 -> must NOT sleep/retry immediately!
        with pytest.raises(SpotifyAPIError) as exc1:
            client.get_devices()
        assert exc1.value.status_code == 429
        assert exc1.value.retry_after == 45.0
        assert sleeps == []
        assert network_calls["n"] == 1
        assert client.rate_limit_remaining > 40.0

        # Second /me/player call during cooldown must be blocked locally (0 extra network calls!)
        with pytest.raises(SpotifyAPIError) as exc2:
            client.get_playback()
        assert exc2.value.status_code == 429
        assert network_calls["n"] == 1

        # Independent buckets (/me/playlists and /search) MUST continue working!
        assert client.get_user_playlists() == []
        assert client.search_tracks("synth") == []
        assert network_calls["n"] == 3


def test_spotify_client_uses_2026_me_library_endpoints_and_404_fallback(tmp_path: Path) -> None:
    token_path = tmp_path / "token.json"
    save_token(
        TokenData(access_token="tok_test", token_type="Bearer", expires_at=9_999_999_999.0),
        token_path,
    )
    auth = SpotifyAuthManager("cid", "http://127.0.0.1:8888/callback", token_path)
    seen: list[tuple[str, str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, str(request.url.query.decode("utf-8"))))
        if request.method == "GET" and request.url.path == "/v1/me/library/contains":
            uris = request.url.params.get("uris", "").split(",")
            return httpx.Response(200, json=[u.endswith(":t1") for u in uris])
        if request.method in ("PUT", "DELETE") and request.url.path == "/v1/me/library":
            return httpx.Response(200)
        return httpx.Response(404)

    with SpotifyClient(auth) as client:
        client._http = httpx.Client(
            base_url="https://api.spotify.com/v1",
            transport=httpx.MockTransport(handler),
        )
        assert client.check_saved_tracks(["t1", "spotify:track:t2"]) == [True, False]
        client.save_tracks(["t1"])
        client.remove_saved_tracks(["spotify:track:t1"])

    assert seen == [
        ("GET", "/v1/me/library/contains", "uris=spotify%3Atrack%3At1%2Cspotify%3Atrack%3At2"),
        ("PUT", "/v1/me/library", "uris=spotify%3Atrack%3At1"),
        ("DELETE", "/v1/me/library", "uris=spotify%3Atrack%3At1"),
    ]

    # Verify defensive 404 fallback to legacy /me/tracks
    fallback_seen: list[tuple[str, str]] = []

    def fallback_handler(request: httpx.Request) -> httpx.Response:
        fallback_seen.append((request.method, request.url.path))
        if request.url.path.startswith("/v1/me/library"):
            return httpx.Response(404, json={"error": {"message": "Not found"}})
        if request.method == "GET" and request.url.path == "/v1/me/tracks/contains":
            return httpx.Response(200, json=[True])
        return httpx.Response(200)

    with SpotifyClient(auth) as client:
        client._http = httpx.Client(
            base_url="https://api.spotify.com/v1",
            transport=httpx.MockTransport(fallback_handler),
        )
        assert client.check_saved_tracks(["t1"]) == [True]
        client.save_tracks(["t1"])
        client.remove_saved_tracks(["t1"])

    assert fallback_seen == [
        ("GET", "/v1/me/library/contains"),
        ("GET", "/v1/me/tracks/contains"),
        ("PUT", "/v1/me/library"),
        ("PUT", "/v1/me/tracks"),
        ("DELETE", "/v1/me/library"),
        ("DELETE", "/v1/me/tracks"),
    ]
