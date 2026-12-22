"""Zero-infra Spotify OAuth 2.0 PKCE authentication for WSL/local environments."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"

DEFAULT_SCOPES = [
    "streaming",
    "user-read-email",
    "user-read-playback-state",
    "user-modify-playback-state",
    "user-read-currently-playing",
    "user-read-recently-played",
    "user-top-read",
    "user-library-read",
    "user-library-modify",
    "playlist-read-private",
    "playlist-read-collaborative",
    "playlist-modify-private",
    "playlist-modify-public",
]


class AuthError(RuntimeError):
    """Raised when Spotify OAuth authentication or token refresh fails."""


@dataclass
class TokenData:
    access_token: str
    token_type: str
    expires_at: float
    refresh_token: str = ""
    scope: str = ""

    @property
    def is_expired(self) -> bool:
        return time.time() >= (self.expires_at - 60)

    def to_dict(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "token_type": self.token_type,
            "expires_at": self.expires_at,
            "refresh_token": self.refresh_token,
            "scope": self.scope,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TokenData":
        return cls(
            access_token=str(data["access_token"]),
            token_type=str(data.get("token_type", "Bearer")),
            expires_at=float(data["expires_at"]),
            refresh_token=str(data.get("refresh_token", "")),
            scope=str(data.get("scope", "")),
        )


def generate_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_authorize_url(
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    state: str,
    scopes: list[str] | None = None,
) -> str:
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": " ".join(scopes or DEFAULT_SCOPES),
        "code_challenge_method": "S256",
        "code_challenge": code_challenge,
        "state": state,
    }
    return f"{AUTHORIZE_URL}?{urllib.parse.urlencode(params)}"


def open_url_in_browser(url: str) -> bool:
    """Open an http/https URL in the Windows browser when inside WSL, or system browser."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    if any(ch in url for ch in ('"', "'", "`", ";", "\n", "\r", "$", "|")):
        return False

    if os.environ.get("WSL_DISTRO_NAME"):
        for cmd in (
            ["wslview", url],
            ["powershell.exe", "-NoProfile", "-Command", f'Start-Process "{url}"'],
            ["cmd.exe", "/c", "start", "", url.replace("&", "^&")],
        ):
            if shutil.which(cmd[0]):
                try:
                    subprocess.Popen(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    return True
                except OSError:
                    continue
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def save_token(token: TokenData, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(token.to_dict(), indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_token(path: Path) -> TokenData | None:
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return TokenData.from_dict(raw)
    except (OSError, ValueError, KeyError):
        return None


class SpotifyAuthManager:
    """Manages PKCE login, local loopback callback, and automatic token refresh."""

    def __init__(self, client_id: str, redirect_uri: str, token_path: Path) -> None:
        self.client_id = client_id.strip()
        self.redirect_uri = redirect_uri.strip()
        self.token_path = token_path
        self._lock = threading.Lock()
        self._token: TokenData | None = load_token(token_path)

    @property
    def has_token(self) -> bool:
        return self._token is not None

    def get_access_token(self) -> str:
        with self._lock:
            if not self._token:
                self._token = load_token(self.token_path)
            if not self._token:
                raise AuthError(
                    "Not logged in yet. Run `spotdeck auth` first (or use `spotdeck --demo`)."
                )
            if self._token.is_expired:
                if not self._token.refresh_token:
                    raise AuthError(
                        "Access token expired and no refresh token found. Re-run `spotdeck auth`."
                    )
                self._token = self._refresh_token(self._token.refresh_token)
                save_token(self._token, self.token_path)
            return self._token.access_token

    def _refresh_token(self, refresh_token: str) -> TokenData:
        if not self.client_id:
            raise AuthError("Missing Spotify client_id in config.")
        resp = httpx.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": self.client_id,
            },
            timeout=15.0,
        )
        if resp.status_code != 200:
            raise AuthError(
                f"Failed to refresh Spotify token ({resp.status_code}): {resp.text}"
            )
        payload = resp.json()
        existing_scope = self._token.scope if self._token else ""
        return TokenData(
            access_token=payload["access_token"],
            token_type=payload.get("token_type", "Bearer"),
            expires_at=time.time() + float(payload.get("expires_in", 3600)),
            refresh_token=payload.get("refresh_token") or refresh_token,
            scope=payload.get("scope") or existing_scope,
        )

    def exchange_code(self, code: str, code_verifier: str) -> TokenData:
        resp = httpx.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "client_id": self.client_id,
                "code_verifier": code_verifier,
            },
            timeout=15.0,
        )
        if resp.status_code != 200:
            raise AuthError(
                f"Failed to exchange auth code ({resp.status_code}): {resp.text}"
            )
        payload = resp.json()
        token = TokenData(
            access_token=payload["access_token"],
            token_type=payload.get("token_type", "Bearer"),
            expires_at=time.time() + float(payload.get("expires_in", 3600)),
            refresh_token=payload.get("refresh_token", ""),
            scope=payload.get("scope", ""),
        )
        save_token(token, self.token_path)
        self._token = token
        return token

    def login_interactive(
        self,
        open_browser: bool = True,
        timeout_seconds: int = 180,
        on_url: Any = None,
    ) -> TokenData:
        """Run PKCE OAuth with a temporary local loopback callback server."""
        if not self.client_id:
            raise AuthError("Spotify Client ID is required before running `spotdeck auth`.")

        parsed = urllib.parse.urlparse(self.redirect_uri)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 8888
        expected_path = parsed.path or "/callback"

        verifier, challenge = generate_pkce_pair()
        state = secrets.token_urlsafe(24)
        auth_url = build_authorize_url(
            self.client_id, self.redirect_uri, challenge, state
        )

        result: dict[str, str | None] = {"code": None, "error": None}
        done_event = threading.Event()

        class CallbackHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                req = urllib.parse.urlparse(self.path)
                if req.path != expected_path:
                    self.send_response(404)
                    self.end_headers()
                    return
                qs = urllib.parse.parse_qs(req.query)
                returned_state = (qs.get("state") or [""])[0]
                if "error" in qs:
                    result["error"] = qs["error"][0]
                    body = "<h2>SpotDeck auth failed.</h2><p>You can close this tab.</p>"
                elif returned_state != state:
                    result["error"] = "state_mismatch"
                    body = "<h2>State mismatch.</h2><p>Please retry auth.</p>"
                elif "code" in qs:
                    result["code"] = qs["code"][0]
                    body = (
                        "<html><body style='font-family:sans-serif;background:#111;color:#1DB954;"
                        "display:flex;align-items:center;justify-content:center;height:100vh;'>"
                        "<div><h1>SpotDeck Connected!</h1>"
                        "<p style='color:#ddd'>You can close this browser tab and return to your terminal.</p>"
                        "</div></body></html>"
                    )
                else:
                    result["error"] = "missing_code"
                    body = "<h2>Missing authorization code.</h2>"

                encoded = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
                done_event.set()

            def log_message(self, format: str, *args: Any) -> None:
                return

        # Bind 0.0.0.0 on WSL so Windows->WSL2 localhost forwarding reaches the callback cleanly
        bind_host = "0.0.0.0" if os.environ.get("WSL_DISTRO_NAME") else host
        server = HTTPServer((bind_host, port), CallbackHandler)
        server.timeout = 1.0
        thread = threading.Thread(target=self._serve_until_done, args=(server, done_event), daemon=True)
        thread.start()

        def _stdin_paste_fallback() -> None:
            while not done_event.is_set():
                try:
                    line = sys.stdin.readline()
                except Exception:
                    break
                if not line:
                    break
                pasted = line.strip()
                if "code=" in pasted:
                    qs = urllib.parse.parse_qs(urllib.parse.urlparse(pasted).query)
                    pasted_state = (qs.get("state") or [""])[0]
                    if pasted_state and not secrets.compare_digest(pasted_state, state):
                        result["error"] = "state_mismatch"
                        done_event.set()
                        break
                    if "code" in qs:
                        result["code"] = qs["code"][0]
                        done_event.set()
                        break

        threading.Thread(target=_stdin_paste_fallback, daemon=True).start()

        if on_url:
            on_url(auth_url)
        if open_browser:
            open_url_in_browser(auth_url)

        try:
            if not done_event.wait(timeout=timeout_seconds):
                raise AuthError(
                    f"Timed out after {timeout_seconds}s waiting for Spotify callback at {self.redirect_uri}."
                )
        finally:
            done_event.set()
            server.server_close()

        if result["error"]:
            raise AuthError(f"Spotify authorization error: {result['error']}")
        if not result["code"]:
            raise AuthError("No authorization code received from Spotify.")

        return self.exchange_code(result["code"], verifier)

    @staticmethod
    def _serve_until_done(server: HTTPServer, done_event: threading.Event) -> None:
        while not done_event.is_set():
            server.handle_request()
