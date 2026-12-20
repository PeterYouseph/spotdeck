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
