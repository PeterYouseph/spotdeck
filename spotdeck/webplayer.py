"""Local official-DRM Spotify Web Playback SDK speaker server for WSL2."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import mimetypes
import os
import secrets
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from spotdeck.auth import open_url_in_browser
from spotdeck.spotify import Device, PlaybackState, Track


def _is_local_client(ip_str: str) -> bool:
    """Allow loopback and private WSL2 virtual-switch addresses only."""
    try:
        addr = ipaddress.ip_address(ip_str)
        return addr.is_loopback or addr.is_private
    except ValueError:
        return False


WEB_PLAYER_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SpotDeck Web Speaker</title>
  <style>
    :root { --bg: #0e1116; --card: #161b22; --green: #1DB954; --text: #e6edf3; --muted: #8b949e; }
    * { box-sizing: border-box; }
    body {
      margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
      background: var(--bg); color: var(--text); font-family: system-ui, -apple-system, sans-serif;
    }
    .card {
      width: min(460px, 92vw); background: var(--card); border: 1px solid #2b323b;
      border-radius: 16px; padding: 28px; box-shadow: 0 18px 40px rgba(0,0,0,0.45);
    }
    h1 { margin: 0 0 6px; font-size: 1.35rem; color: var(--green); display: flex; align-items: center; gap: 8px; }
    .sub { color: var(--muted); font-size: 0.9rem; margin: 0 0 18px; }
    .status {
      padding: 12px 14px; border-radius: 10px; background: #0e1116; border: 1px solid #2b323b;
      font-size: 0.92rem; margin-bottom: 16px; line-height: 1.45;
    }
    .now { color: var(--text); font-weight: 600; margin-top: 6px; }
    .row { display: flex; gap: 10px; flex-wrap: wrap; }
    button {
      flex: 1; padding: 12px 16px; border: 0; border-radius: 999px; font-weight: 700;
      font-size: 0.95rem; cursor: pointer; background: var(--green); color: #08120b;
    }
    button.secondary { background: #262c36; color: var(--text); }
    button:disabled { opacity: 0.55; cursor: not-allowed; }
    .hint { margin-top: 16px; font-size: 0.82rem; color: var(--muted); line-height: 1.45; }
    code { color: #79c0ff; }
  </style>
</head>
<body>
  <div class="card">
    <h1>● SpotDeck Web Speaker</h1>
    <p class="sub">Unified audio bridge — Spotify DRM, Direct Streams (Audius / Radio / Local / Archive / Subsonic / Jellyfin) &amp; YouTube IFrame</p>
    <div class="status">
      <div id="status-line">Initializing Web Speaker…</div>
      <div id="now-playing" class="now"></div>
    </div>
    <div class="row">
      <button id="btn-activate">Activate Audio &amp; Connect</button>
      <button id="btn-transfer" class="secondary" disabled>Switch Spotify Here</button>
    </div>
    <audio id="direct-audio" preload="auto" crossorigin="anonymous" style="display:none"></audio>
    <div id="yt-player-host" style="margin-top:12px; display:none; border-radius:10px; overflow:hidden;"></div>
    <p class="hint">
      Keep this tab open (you can minimize it) while controlling playback, synced lyrics,
      stats, and Flow State from <code>spotdeck</code> in your terminal.
    </p>
  </div>

  <script src="https://sdk.scdn.co/spotify-player.js"></script>
  <script>
    const statusEl = document.getElementById("status-line");
    const nowEl = document.getElementById("now-playing");
    const btnActivate = document.getElementById("btn-activate");
    const btnTransfer = document.getElementById("btn-transfer");
    const directAudio = document.getElementById("direct-audio");
    const ytHost = document.getElementById("yt-player-host");

    const SESSION_NONCE = "__SPOTDECK_NONCE__";
    let player = null;
    let deviceId = "";
    let demoMode = false;
    let directTrackId = "";
    let directTrackLabel = "";
    let directVolumePercent = 80;
    let directLastReportAt = 0;
    let ytPlayer = null;
    let ytReady = false;
    let ytApiLoading = false;
    let ytPendingPlay = null;
    let ytVideoId = "";
    let ytLabel = "";
    let ytVolumePercent = 80;
    let ytPollTimer = null;
    let commandPollerStarted = false;

    async function fetchTokenInfo() {
      const resp = await fetch("/api/token", {
        cache: "no-store",
        headers: { "X-SpotDeck-Nonce": SESSION_NONCE },
      });
      if (!resp.ok) throw new Error("Token fetch failed (" + resp.status + ")");
      return await resp.json();
    }

    async function reportStatus(ready, message, extra = {}) {
      try {
        await fetch("/api/status", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-SpotDeck-Nonce": SESSION_NONCE,
          },
          body: JSON.stringify({ ready, device_id: deviceId, message, ...extra }),
        });
      } catch (_) {}
    }

    async function reportAudioStatus(extra = {}) {
      try {
        const posMs = Number.isFinite(directAudio.currentTime) ? Math.round(directAudio.currentTime * 1000) : 0;
        const durMs = Number.isFinite(directAudio.duration) ? Math.round(directAudio.duration * 1000) : 0;
        await fetch("/api/audio/status", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-SpotDeck-Nonce": SESSION_NONCE,
          },
          body: JSON.stringify({
            ready: true,
            track_id: directTrackId,
            playing: !directAudio.paused && !directAudio.ended,
            position_ms: posMs,
            duration_ms: durMs,
            volume_percent: Math.round((directAudio.volume || 0) * 100),
            ended: Boolean(directAudio.ended),
            ...extra,
          }),
        });
      } catch (_) {}
    }

    function stopDirectAudio() {
      try {
        directAudio.pause();
        directAudio.removeAttribute("src");
        directAudio.load();
      } catch (_) {}
    }

    async function reportYtStatus(extra = {}) {
      try {
        let posMs = 0;
        let durMs = 0;
        let playing = false;
        let volPct = ytVolumePercent;
        if (ytPlayer && ytReady) {
          try {
            const st = ytPlayer.getPlayerState();
            playing = st === 1;
            const ct = ytPlayer.getCurrentTime();
            const du = ytPlayer.getDuration();
            if (Number.isFinite(ct)) posMs = Math.max(0, Math.round(ct * 1000));
            if (Number.isFinite(du)) durMs = Math.max(0, Math.round(du * 1000));
            const v = ytPlayer.getVolume();
            if (Number.isFinite(v)) volPct = Math.max(0, Math.min(100, Math.round(v)));
          } catch (_) {}
        }
        await fetch("/api/yt/status", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-SpotDeck-Nonce": SESSION_NONCE,
          },
          body: JSON.stringify({
            ready: true,
            video_id: ytVideoId,
            playing,
            position_ms: posMs,
            duration_ms: durMs,
            volume_percent: volPct,
            ended: false,
            ...extra,
          }),
        });
      } catch (_) {}
    }

    function stopYouTubeAudio() {
      if (ytPollTimer) { clearInterval(ytPollTimer); ytPollTimer = null; }
      if (ytPlayer && ytReady) {
        try { ytPlayer.stopVideo(); } catch (_) {}
      }
      ytHost.style.display = "none";
    }

    function ensureYouTubePlayer(onReadyCb) {
      if (ytPlayer && ytReady) {
        onReadyCb();
        return;
      }
      ytPendingPlay = onReadyCb;
      ytHost.style.display = "block";
      if (!document.getElementById("yt-iframe-target")) {
        const inner = document.createElement("div");
        inner.id = "yt-iframe-target";
        ytHost.appendChild(inner);
      }
      if (window.YT && window.YT.Player) {
        createYouTubePlayer();
        return;
      }
      if (!ytApiLoading) {
        ytApiLoading = true;
        window.onYouTubeIframeAPIReady = () => createYouTubePlayer();
        const tag = document.createElement("script");
        tag.src = "https://www.youtube.com/iframe_api";
        document.head.appendChild(tag);
      }
    }

    function createYouTubePlayer() {
      if (ytPlayer) return;
      ytPlayer = new window.YT.Player("yt-iframe-target", {
        height: "180",
        width: "100%",
        playerVars: { autoplay: 1, controls: 1, playsinline: 1 },
        events: {
          onReady: () => {
            ytReady = true;
            ytPlayer.setVolume(ytVolumePercent);
            if (ytPendingPlay) {
              const fn = ytPendingPlay;
              ytPendingPlay = null;
              fn();
            }
          },
          onStateChange: (ev) => {
            if (ev.data === 1) {
              if (ytLabel) nowEl.textContent = "▶ [YouTube] " + ytLabel;
              reportYtStatus({ playing: true, ended: false });
            } else if (ev.data === 2) {
              if (ytLabel) nowEl.textContent = "⏸ [YouTube] " + ytLabel;
              reportYtStatus({ playing: false, ended: false });
            } else if (ev.data === 0) {
              reportYtStatus({ playing: false, ended: true });
            }
          },
          onError: (ev) => {
            reportYtStatus({ playing: false, error: "YouTube player error (code " + ev.data + ")" });
          },
        },
      });
    }

    async function playYouTube(cmdVal) {
      if (!cmdVal || !cmdVal.video_id) return;
      if (player) { try { await player.pause(); } catch (_) {} }
      stopDirectAudio();
      ytVideoId = cmdVal.video_id;
      ytLabel = cmdVal.label || "YouTube Track";
      if (typeof cmdVal.volume_percent === "number") {
        ytVolumePercent = Math.max(0, Math.min(100, Math.round(cmdVal.volume_percent)));
      }
      statusEl.textContent = "Streaming YouTube via Official IFrame Player";
      nowEl.textContent = "▶ [YouTube] " + ytLabel;
      ensureYouTubePlayer(() => {
        ytHost.style.display = "block";
        ytPlayer.setVolume(ytVolumePercent);
        ytPlayer.loadVideoById(ytVideoId);
        if (ytPollTimer) clearInterval(ytPollTimer);
        ytPollTimer = setInterval(() => {
          if (ytPlayer && ytReady && ytPlayer.getPlayerState() === 1) {
            reportYtStatus();
          }
        }, 1000);
        reportYtStatus({ playing: true, position_ms: 0, ended: false });
      });
    }

    async function playDirectAudio(cmdVal) {
      if (!cmdVal || !cmdVal.url) return;
      if (player) {
        try { await player.pause(); } catch (_) {}
      }
      stopYouTubeAudio();
      stopDirectAudio();
      directTrackId = cmdVal.track_id || "";
      directTrackLabel = cmdVal.label || "Audio Track";
      if (typeof cmdVal.volume_percent === "number") {
        directVolumePercent = Math.max(0, Math.min(100, Math.round(cmdVal.volume_percent)));
      }
      directAudio.volume = directVolumePercent / 100;
      directAudio.src = cmdVal.url;
      directAudio.play().catch((err) => {
        statusEl.textContent = "Click 'Activate Audio' to allow playback (" + err.message + ")";
        reportAudioStatus({ error: err.message });
      });
      statusEl.textContent = "Streaming audio via SpotDeck Web Speaker";
      nowEl.textContent = "▶ " + directTrackLabel;
      reportAudioStatus({ playing: true, position_ms: 0, ended: false });
    }

    directAudio.addEventListener("play", () => {
      if (directTrackLabel) nowEl.textContent = "▶ [Audius] " + directTrackLabel;
      reportAudioStatus({ playing: true, ended: false });
    });
    directAudio.addEventListener("pause", () => {
      if (directTrackLabel && !directAudio.ended) nowEl.textContent = "⏸ [Audius] " + directTrackLabel;
      reportAudioStatus({ playing: false });
    });
    directAudio.addEventListener("ended", () => {
      reportAudioStatus({ playing: false, ended: true });
    });
    directAudio.addEventListener("error", () => {
      const code = directAudio.error ? directAudio.error.code : "unknown";
      reportAudioStatus({ playing: false, error: "Audio playback error (code " + code + ")" });
    });
    directAudio.addEventListener("timeupdate", () => {
      const now = Date.now();
      if (now - directLastReportAt >= 900) {
        directLastReportAt = now;
        reportAudioStatus();
      }
    });

    async function handleLocalCommand(cmd) {
      if (cmd.action === "audio_play") {
        await playDirectAudio(cmd.value);
      } else if (cmd.action === "audio_pause") {
        directAudio.pause();
        reportAudioStatus({ playing: false });
      } else if (cmd.action === "audio_resume") {
        await directAudio.play().catch(() => {});
        reportAudioStatus({ playing: !directAudio.paused });
      } else if (cmd.action === "audio_toggle_play") {
        if (directAudio.paused) await directAudio.play().catch(() => {});
        else directAudio.pause();
        reportAudioStatus({ playing: !directAudio.paused });
      } else if (cmd.action === "audio_seek") {
        const secs = Math.max(0, (Number(cmd.value) || 0) / 1000);
        if (Number.isFinite(directAudio.duration)) {
          directAudio.currentTime = Math.min(directAudio.duration, secs);
        } else {
          directAudio.currentTime = secs;
        }
        reportAudioStatus();
      } else if (cmd.action === "audio_volume") {
        directVolumePercent = Math.max(0, Math.min(100, Math.round(Number(cmd.value) || 0)));
        directAudio.volume = directVolumePercent / 100;
        reportAudioStatus({ volume_percent: directVolumePercent });
      } else if (cmd.action === "audio_stop") {
        stopDirectAudio();
        reportAudioStatus({ playing: false, ended: false });
      } else if (cmd.action === "yt_play") {
        await playYouTube(cmd.value);
      } else if (cmd.action === "yt_pause") {
        if (ytPlayer && ytReady) ytPlayer.pauseVideo();
        reportYtStatus({ playing: false });
      } else if (cmd.action === "yt_resume") {
        if (ytPlayer && ytReady) ytPlayer.playVideo();
        reportYtStatus({ playing: true });
      } else if (cmd.action === "yt_seek") {
        if (ytPlayer && ytReady) ytPlayer.seekTo(Math.max(0, (Number(cmd.value) || 0) / 1000), true);
        reportYtStatus();
      } else if (cmd.action === "yt_volume") {
        ytVolumePercent = Math.max(0, Math.min(100, Math.round(Number(cmd.value) || 0)));
        if (ytPlayer && ytReady) ytPlayer.setVolume(ytVolumePercent);
        reportYtStatus({ volume_percent: ytVolumePercent });
      } else if (cmd.action === "yt_stop") {
        stopYouTubeAudio();
        reportYtStatus({ playing: false, ended: false });
      } else if (player && !demoMode) {
        if (cmd.action === "toggle_play" || cmd.action === "resume") {
          const st = await player.getCurrentState().catch(() => null);
          if (!st) {
            await transferHere();
          } else if (cmd.action === "resume") {
            await player.resume();
          } else {
            await player.togglePlay();
          }
        }
        else if (cmd.action === "pause") await player.pause();
        else if (cmd.action === "next") await player.nextTrack();
        else if (cmd.action === "previous") await player.previousTrack();
        else if (cmd.action === "seek") await player.seek(Number(cmd.value) || 0);
        else if (cmd.action === "volume") {
          const pct = Math.max(0, Math.min(100, Math.round(Number(cmd.value) || 0)));
          currentVolumePercent = pct;
          await player.setVolume(pct / 100);
        }
      }
    }

    let commandEventSource = null;

    async function pollCommandsOnce() {
      try {
        const resp = await fetch("/api/commands", {
          cache: "no-store",
          headers: { "X-SpotDeck-Nonce": SESSION_NONCE },
        });
        if (!resp.ok) return;
        const data = await resp.json();
        for (const cmd of data.commands || []) {
          await handleLocalCommand(cmd);
        }
      } catch (_) {}
    }

    function startCommandPoller() {
      if (commandPollerStarted) return;
      commandPollerStarted = true;
      // Primary: Server-Sent Events push wakes minimized/paused tabs immediately (immune to setInterval throttling!)
      if (typeof EventSource === "function") {
        commandEventSource = new EventSource("/api/events?nonce=" + encodeURIComponent(SESSION_NONCE));
        commandEventSource.onmessage = async (ev) => {
          try {
            const data = JSON.parse(ev.data);
            for (const cmd of data.commands || []) {
              await handleLocalCommand(cmd);
            }
          } catch (_) {}
        };
      }
      // Fallback poll only when SSE isn't open
      setInterval(() => {
        if (!commandEventSource || commandEventSource.readyState !== 1) {
          pollCommandsOnce();
        }
      }, 2000);
    }

    async function transferHere() {
      if (!deviceId || demoMode) return;
      try {
        const { access_token } = await fetchTokenInfo();
        const resp = await fetch("https://api.spotify.com/v1/me/player", {
          method: "PUT",
          headers: {
            "Authorization": "Bearer " + access_token,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ device_ids: [deviceId], play: true }),
        });
        if (resp.ok || resp.status === 204) {
          statusEl.textContent = "Playing on SpotDeck Web Speaker! You can minimize this tab.";
          reportStatus(true, "Active & playing");
        } else {
          statusEl.textContent = "Speaker ready — start a track from SpotDeck TUI or Spotify.";
        }
      } catch (err) {
        statusEl.textContent = "Transfer error: " + err.message;
      }
    }

    let currentVolumePercent = 80;

    async function initPlayer() {
      startCommandPoller();
      reportAudioStatus({ ready: true });

      const info = await fetchTokenInfo();
      demoMode = Boolean(info.demo);
      if (demoMode) {
        statusEl.textContent = "Demo / Audius Web Speaker ready — click 'Activate Audio' to unlock audio.";
        reportStatus(false, "Demo mode preview");
        return;
      }
      if (!info.access_token) {
        statusEl.textContent = "Audius Web Speaker ready! Click 'Activate Audio' once to unlock browser playback.";
        reportStatus(false, "Audius ready");
        return;
      }

      player = new Spotify.Player({
        name: info.device_name || "SpotDeck Web Speaker",
        getOAuthToken: async (cb) => {
          try {
            const fresh = await fetchTokenInfo();
            cb(fresh.access_token);
          } catch (e) {
            statusEl.textContent = "Token error: " + e.message;
          }
        },
        volume: 0.8,
      });

      player.addListener("ready", ({ device_id }) => {
        deviceId = device_id;
        statusEl.textContent = "Connected as SpotDeck Web Speaker! Click 'Activate Audio' or play from your terminal.";
        btnTransfer.disabled = false;
        reportStatus(true, "Connected");
      });

      player.addListener("not_ready", () => {
        statusEl.textContent = "Speaker went offline. Reconnecting…";
        btnTransfer.disabled = true;
        reportStatus(false, "Offline");
      });

      let stateTimer = null;
      const repeatMap = ["off", "context", "track"];

      player.addListener("player_state_changed", (state) => {
        if (!state || !state.track_window || !state.track_window.current_track) {
          nowEl.textContent = "";
          return;
        }
        const t = state.track_window.current_track;
        const artists = (t.artists || []).map(a => a.name).join(", ");
        const icon = state.paused ? "⏸" : "▶";
        nowEl.textContent = `${icon} ${t.name} — ${artists}`;

        const images = (t.album && t.album.images) || [];
        const currentTrack = {
          id: t.id || "",
          uri: t.uri || "",
          name: t.name || "Unknown Track",
          artists: (t.artists || []).map((a) => a.name).filter(Boolean),
          album: (t.album && t.album.name) || "",
          album_uri: (t.album && t.album.uri) || "",
          image_url: images.length ? (images[0].url || "") : "",
          duration_ms: t.duration_ms || state.duration || 0,
        };
        const nextTracks = (state.track_window.next_tracks || []).map((nt) => ({
          id: nt.id || "",
          uri: nt.uri || "",
          name: nt.name || "Unknown Track",
          artists: (nt.artists || []).map((a) => a.name).filter(Boolean),
          album: (nt.album && nt.album.name) || "",
          duration_ms: nt.duration_ms || 0,
        }));
        const payload = {
          current_track_id: t.id || "",
          current_track: currentTrack,
          is_playing: !state.paused,
          position_ms: state.position || 0,
          shuffle_state: Boolean(state.shuffle),
          repeat_state: repeatMap[state.repeat_mode || 0] || "off",
          next_tracks: nextTracks,
        };
        if (stateTimer) clearTimeout(stateTimer);
        stateTimer = setTimeout(async () => {
          let volumePercent = currentVolumePercent;
          try {
            if (player && typeof player.getVolume === "function") {
              const vol = await player.getVolume();
              if (typeof vol === "number" && !Number.isNaN(vol)) {
                volumePercent = Math.round(Math.max(0, Math.min(1, vol)) * 100);
                currentVolumePercent = volumePercent;
              }
            }
          } catch (_) {}
          reportStatus(true, state.paused ? "Paused" : "Playing", {
            ...payload,
            volume_percent: volumePercent,
          });
        }, 50);
      });

      player.addListener("authentication_error", ({ message }) => {
        statusEl.textContent = "Auth error (" + message + "). Re-run `spotdeck auth` to grant 'streaming' scope.";
        reportStatus(false, "Auth error: " + message);
      });

      player.addListener("account_error", ({ message }) => {
        statusEl.textContent = "Account error: " + message + " (Spotify Premium required).";
        reportStatus(false, "Account error");
      });

      player.addListener("initialization_error", ({ message }) => {
        statusEl.textContent = "DRM/Browser init error: " + message;
        reportStatus(false, "Init error");
      });

      await player.connect();
    }

    btnActivate.addEventListener("click", async () => {
      try {
        directAudio.muted = true;
        await directAudio.play().catch(() => {});
        directAudio.pause();
        directAudio.muted = false;
        reportAudioStatus({ ready: true });
      } catch (_) {}
      if (player) {
        if (typeof player.activateElement === "function") {
          await player.activateElement();
        }
        await transferHere();
      } else {
        statusEl.textContent = "Audio unlocked! Play any Audius track from your terminal.";
      }
    });

    btnTransfer.addEventListener("click", transferHere);

    // Ensure command poller & direct audio work even if Spotify SDK script hasn't fired yet
    startCommandPoller();
    reportAudioStatus({ ready: true });

    window.onSpotifyWebPlaybackSDKReady = () => {
      initPlayer().catch((err) => {
        statusEl.textContent = "Setup error: " + err.message;
      });
    };
  </script>
</body>
</html>
"""


@dataclass
class WebPlayerStatus:
    running: bool = False
    url: str = ""
    ready: bool = False
    device_id: str = ""
    device_name: str = "SpotDeck Web Speaker"
    message: str = "Stopped"
    last_heartbeat: float = 0.0
    current_track_id: str = ""
    volume_percent: int = 80
    playback: PlaybackState | None = None
    next_tracks: list[Track] = field(default_factory=list)


@dataclass
class DirectAudioStatus:
    ready: bool = False
    playing: bool = False
    track_id: str = ""
    position_ms: int = 0
    duration_ms: int = 0
    volume_percent: int = 80
    ended: bool = False
    error: str = ""
    last_heartbeat: float = 0.0


@dataclass
class YouTubeWebStatus:
    ready: bool = False
    playing: bool = False
    video_id: str = ""
    position_ms: int = 0
    duration_ms: int = 0
    volume_percent: int = 80
    ended: bool = False
    error: str = ""
    last_heartbeat: float = 0.0


class WebPlayerServer:
    """Embedded local HTTP server hosting Spotify DRM SDK, direct HTML5 audio, local file Range streaming, and YouTube IFrame."""

    def __init__(
        self,
        token_getter: Callable[[], str] | None = None,
        *,
        device_name: str = "SpotDeck Web Speaker",
        port: int = 8890,
        demo_mode: bool = False,
    ) -> None:
        self._token_getter = token_getter
        self.device_name = device_name
        self.port = port
        self.demo_mode = demo_mode
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._cmd_cond = threading.Condition(self._lock)
        self._stopping = False
        self._status = WebPlayerStatus(device_name=device_name)
        self._audio_status = DirectAudioStatus()
        self._yt_status = YouTubeWebStatus()
        self._local_files: dict[str, Path] = {}
        self._commands: list[dict[str, Any]] = []
        self._nonce: str = secrets.token_urlsafe(32)

    def register_local_file(self, path: Path) -> str:
        """Allowlist a local audio file and return its nonce-protected local HTTP URL."""
        resolved = path.expanduser().resolve()
        file_id = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:24]
        with self._lock:
            self._local_files[file_id] = resolved
        qs = urllib.parse.urlencode({"id": file_id, "nonce": self._nonce})
        return f"{self.url}api/local/file?{qs}"

    def enqueue_youtube_command(self, action: str, value: Any = None) -> bool:
        """Queue an Official YouTube IFrame command for the Web Speaker browser tab."""
        with self._lock:
            if not self.is_running:
                return False
            if action == "yt_volume" and value is not None:
                try:
                    self._yt_status.volume_percent = max(0, min(100, int(round(float(value)))))
                except (TypeError, ValueError):
                    pass
            if action == "yt_play":
                self._yt_status.ended = False
                self._yt_status.error = ""
            self._commands.append({"action": action, "value": value})
            self._cmd_cond.notify_all()
            return True

    def youtube_status(self) -> YouTubeWebStatus:
        with self._lock:
            return YouTubeWebStatus(
                ready=self._yt_status.ready,
                playing=self._yt_status.playing,
                video_id=self._yt_status.video_id,
                position_ms=self._yt_status.position_ms,
                duration_ms=self._yt_status.duration_ms,
                volume_percent=self._yt_status.volume_percent,
                ended=self._yt_status.ended,
                error=self._yt_status.error,
                last_heartbeat=self._yt_status.last_heartbeat,
            )

    def consume_youtube_ended(self) -> bool:
        with self._lock:
            if self._yt_status.ended:
                self._yt_status.ended = False
                return True
            return False

    def set_token_getter(self, token_getter: Callable[[], str] | None) -> None:
        with self._lock:
            self._token_getter = token_getter

    @property
    def session_nonce(self) -> str:
        return self._nonce

    def enqueue_audio_command(self, action: str, value: Any = None) -> bool:
        """Queue a direct HTML5 audio command (Audius) for the Web Speaker browser tab."""
        with self._lock:
            if not self.is_running:
                return False
            if action == "audio_volume" and value is not None:
                try:
                    self._audio_status.volume_percent = max(0, min(100, int(round(float(value)))))
                except (TypeError, ValueError):
                    pass
            if action == "audio_play":
                self._audio_status.ended = False
                self._audio_status.error = ""
            self._commands.append({"action": action, "value": value})
            self._cmd_cond.notify_all()
            return True

    def audio_status(self) -> DirectAudioStatus:
        with self._lock:
            return DirectAudioStatus(
                ready=self._audio_status.ready,
                playing=self._audio_status.playing,
                track_id=self._audio_status.track_id,
                position_ms=self._audio_status.position_ms,
                duration_ms=self._audio_status.duration_ms,
                volume_percent=self._audio_status.volume_percent,
                ended=self._audio_status.ended,
                error=self._audio_status.error,
                last_heartbeat=self._audio_status.last_heartbeat,
            )

    def consume_audio_ended(self) -> bool:
        with self._lock:
            if self._audio_status.ended:
                self._audio_status.ended = False
                return True
            return False

    def enqueue_command(self, action: str, value: Any = None) -> bool:
        """Queue a playback command directly for the browser Web Playback SDK (0 Web API quota)."""
        with self._lock:
            if not self.is_running or not self._status.ready:
                return False
            if action == "volume" and value is not None:
                try:
                    vol = max(0, min(100, int(round(float(value)))))
                    self._status.volume_percent = vol
                    if self._status.playback and self._status.playback.device:
                        self._status.playback.device.volume_percent = vol
                except (TypeError, ValueError):
                    pass
            self._commands.append({"action": action, "value": value})
            self._cmd_cond.notify_all()
            return True

    def pop_commands(self) -> list[dict[str, Any]]:
        with self._lock:
            out = list(self._commands)
            self._commands.clear()
            return out

    def wait_for_commands(self, timeout: float = 15.0) -> list[dict[str, Any]]:
        with self._cmd_cond:
            if not self._commands and not self._stopping:
                self._cmd_cond.wait(timeout=timeout)
            out = list(self._commands)
            self._commands.clear()
            return out

    @property
    def is_running(self) -> bool:
        return self._server is not None

    @property
    def url(self) -> str:
        port = self._server.server_address[1] if self._server else self.port
        return f"http://127.0.0.1:{port}/"

    def status(self) -> WebPlayerStatus:
        with self._lock:
            return WebPlayerStatus(
                running=self.is_running,
                url=self.url if self.is_running else "",
                ready=self._status.ready,
                device_id=self._status.device_id,
                device_name=self.device_name,
                message=self._status.message,
                last_heartbeat=self._status.last_heartbeat,
                current_track_id=self._status.current_track_id,
                volume_percent=self._status.volume_percent,
                playback=self._status.playback,
                next_tracks=list(self._status.next_tracks),
            )

    def start(self, open_browser: bool = True) -> tuple[bool, str]:
        if self.is_running:
            return True, f"Web Speaker already running at {self.url}"

        parent = self

        class Handler(BaseHTTPRequestHandler):
            def _drain_request_body(self) -> None:
                """Drain request body before closing so BSD/macOS won't send TCP RST."""
                raw_len = self.headers.get("Content-Length")
                if not raw_len:
                    return
                try:
                    remaining = min(max(0, int(raw_len)), 65536)
                except ValueError:
                    return
                if remaining > 0:
                    try:
                        self.rfile.read(remaining)
                    except OSError:
                        pass

            def _send_empty(self, code: int, extra_headers: dict[str, str] | None = None) -> None:
                self.send_response(code)
                if extra_headers:
                    for key, val in extra_headers.items():
                        self.send_header(key, val)
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()

            def _check_local(self) -> bool:
                if not _is_local_client(self.client_address[0]):
                    self._drain_request_body()
                    self._send_empty(403)
                    return False
                return True

            def _check_nonce(self) -> bool:
                provided = self.headers.get("X-SpotDeck-Nonce") or ""
                if not secrets.compare_digest(provided, parent._nonce):
                    self._drain_request_body()
                    self._send_empty(403)
                    return False
                return True

            def do_GET(self) -> None:  # noqa: N802
                if not self._check_local():
                    return
                if self.path in ("/", "/index.html", "/player"):
                    html = WEB_PLAYER_HTML.replace("__SPOTDECK_NONCE__", parent._nonce)
                    body = html.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if self.path == "/api/token":
                    if not self._check_nonce():
                        return
                    if parent.demo_mode:
                        payload: dict[str, Any] = {"demo": True, "device_name": parent.device_name}
                        code = 200
                    elif parent._token_getter is None:
                        payload = {
                            "demo": False,
                            "access_token": "",
                            "device_name": parent.device_name,
                        }
                        code = 200
                    else:
                        try:
                            tok = parent._token_getter()
                            payload = {
                                "demo": False,
                                "access_token": tok,
                                "device_name": parent.device_name,
                            }
                            code = 200
                        except Exception as exc:
                            payload = {"error": str(exc)}
                            code = 500
                    body = json.dumps(payload).encode("utf-8")
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if self.path.startswith("/api/events"):
                    parsed_req = urllib.parse.urlparse(self.path)
                    if parsed_req.path != "/api/events":
                        self._send_empty(404)
                        return
                    qs = urllib.parse.parse_qs(parsed_req.query)
                    provided = (qs.get("nonce") or [self.headers.get("X-SpotDeck-Nonce") or ""])[0]
                    if not secrets.compare_digest(provided, parent._nonce):
                        self._send_empty(403)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()
                    try:
                        self.wfile.write(b": connected\n\n")
                        self.wfile.flush()
                        while parent.is_running and not parent._stopping:
                            cmds = parent.wait_for_commands(timeout=15.0)
                            if not parent.is_running or parent._stopping:
                                break
                            if cmds:
                                chunk = f"data: {json.dumps({'commands': cmds})}\n\n".encode("utf-8")
                            else:
                                chunk = b": ping\n\n"
                            self.wfile.write(chunk)
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    return

                if self.path.startswith("/api/local/file"):
                    parsed_req = urllib.parse.urlparse(self.path)
                    if parsed_req.path != "/api/local/file":
                        self._send_empty(404)
                        return
                    qs = urllib.parse.parse_qs(parsed_req.query)
                    provided = (qs.get("nonce") or [self.headers.get("X-SpotDeck-Nonce") or ""])[0]
                    if not secrets.compare_digest(provided, parent._nonce):
                        self._send_empty(403)
                        return
                    file_id = (qs.get("id") or [""])[0]
                    with parent._lock:
                        fpath = parent._local_files.get(file_id)
                    if fpath is None or not fpath.is_file():
                        self._send_empty(404)
                        return
                    file_size = fpath.stat().st_size
                    ctype = mimetypes.guess_type(str(fpath))[0] or "application/octet-stream"
                    range_hdr = self.headers.get("Range")
                    start = 0
                    end = file_size - 1
                    status_code = 200
                    if range_hdr and range_hdr.startswith("bytes="):
                        try:
                            spec = range_hdr.removeprefix("bytes=").split(",")[0].strip()
                            lo_s, hi_s = spec.split("-", 1)
                            if lo_s:
                                start = max(0, int(lo_s))
                            if hi_s:
                                end = min(file_size - 1, int(hi_s))
                            if start <= end < file_size:
                                status_code = 206
                            else:
                                self._send_empty(416, {"Content-Range": f"bytes */{file_size}"})
                                return
                        except ValueError:
                            start, end, status_code = 0, file_size - 1, 200
                    length = max(0, end - start + 1)
                    self.send_response(status_code)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(length))
                    if status_code == 206:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                    self.end_headers()
                    try:
                        with fpath.open("rb") as fh:
                            fh.seek(start)
                            remaining = length
                            while remaining > 0:
                                chunk = fh.read(min(65536, remaining))
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                remaining -= len(chunk)
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    return

                if self.path == "/api/commands":
                    if not self._check_nonce():
                        return
                    cmds = parent.pop_commands()
                    body = json.dumps({"commands": cmds}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                self._send_empty(404)

            def do_POST(self) -> None:  # noqa: N802
                if not self._check_local():
                    return
                if self.path not in ("/api/status", "/api/audio/status", "/api/yt/status"):
                    self._drain_request_body()
                    self._send_empty(404)
                    return
                if not self._check_nonce():
                    return
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(min(length, 32768))
                try:
                    data = json.loads(raw.decode("utf-8"))
                except ValueError:
                    self._send_empty(400)
                    return

                if self.path == "/api/yt/status":
                    with parent._lock:
                        parent._yt_status.ready = bool(data.get("ready", True))
                        if "playing" in data:
                            parent._yt_status.playing = bool(data.get("playing", False))
                        if "video_id" in data:
                            parent._yt_status.video_id = str(data.get("video_id") or "")
                        if "position_ms" in data and isinstance(data["position_ms"], (int, float)):
                            parent._yt_status.position_ms = max(0, int(data["position_ms"]))
                        if "duration_ms" in data and isinstance(data["duration_ms"], (int, float)):
                            parent._yt_status.duration_ms = max(0, int(data["duration_ms"]))
                        raw_yt_vol = data.get("volume_percent")
                        if isinstance(raw_yt_vol, (int, float)) and not isinstance(raw_yt_vol, bool):
                            parent._yt_status.volume_percent = max(0, min(100, int(round(raw_yt_vol))))
                        if "ended" in data:
                            parent._yt_status.ended = bool(data["ended"])
                        if "error" in data:
                            parent._yt_status.error = str(data.get("error") or "")
                        parent._yt_status.last_heartbeat = time.time()
                    body = b'{"ok":true}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if self.path == "/api/audio/status":
                    with parent._lock:
                        parent._audio_status.ready = bool(data.get("ready", True))
                        if "playing" in data:
                            parent._audio_status.playing = bool(data.get("playing", False))
                        if "track_id" in data:
                            parent._audio_status.track_id = str(data.get("track_id") or "")
                        if "position_ms" in data and isinstance(data["position_ms"], (int, float)):
                            parent._audio_status.position_ms = max(0, int(data["position_ms"]))
                        if "duration_ms" in data and isinstance(data["duration_ms"], (int, float)):
                            parent._audio_status.duration_ms = max(0, int(data["duration_ms"]))
                        raw_aud_vol = data.get("volume_percent")
                        if isinstance(raw_aud_vol, (int, float)) and not isinstance(raw_aud_vol, bool):
                            parent._audio_status.volume_percent = max(0, min(100, int(round(raw_aud_vol))))
                        if "ended" in data:
                            parent._audio_status.ended = bool(data["ended"])
                        if "error" in data:
                            parent._audio_status.error = str(data.get("error") or "")
                        parent._audio_status.last_heartbeat = time.time()
                    body = b'{"ok":true}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                raw_next: Any = data.get("next_tracks")
                parsed_next: list[Track] | None = None
                if isinstance(raw_next, list):
                    parsed_next = []
                    for item in raw_next:
                        if isinstance(item, dict) and item.get("name"):
                            artists_raw = item.get("artists") or []
                            artists = [str(a) for a in artists_raw if a]
                            parsed_next.append(
                                Track(
                                    id=str(item.get("id") or ""),
                                    uri=str(item.get("uri") or ""),
                                    name=str(item.get("name") or "Unknown Track"),
                                    artists=artists,
                                    album=str(item.get("album") or ""),
                                    duration_ms=int(item.get("duration_ms") or 0),
                                )
                            )
                raw_vol = data.get("volume_percent")
                parsed_vol: int | None = None
                if isinstance(raw_vol, (int, float)) and not isinstance(raw_vol, bool):
                    parsed_vol = max(0, min(100, int(round(raw_vol))))

                with parent._lock:
                    effective_vol = (
                        parsed_vol if parsed_vol is not None else parent._status.volume_percent
                    )
                    parent._status.volume_percent = effective_vol

                raw_cur: Any = data.get("current_track")
                parsed_playback: PlaybackState | None = None
                if isinstance(raw_cur, dict) and raw_cur.get("name"):
                    cur_artists = [str(a) for a in (raw_cur.get("artists") or []) if a]
                    album_uri = str(raw_cur.get("album_uri") or "")
                    album_id = album_uri.split(":")[-1] if album_uri.startswith("spotify:album:") else ""
                    cur_track = Track(
                        id=str(raw_cur.get("id") or ""),
                        uri=str(raw_cur.get("uri") or ""),
                        name=str(raw_cur.get("name") or "Unknown Track"),
                        artists=cur_artists,
                        album=str(raw_cur.get("album") or ""),
                        duration_ms=int(raw_cur.get("duration_ms") or 0),
                        image_url=str(raw_cur.get("image_url") or ""),
                        album_id=album_id,
                        album_uri=album_uri,
                    )
                    dev_id = str(data.get("device_id") or "")
                    parsed_playback = PlaybackState(
                        is_playing=bool(data.get("is_playing", False)),
                        progress_ms=int(data.get("position_ms") or 0),
                        track=cur_track,
                        device=Device(
                            id=dev_id,
                            name=parent.device_name,
                            type="Computer",
                            is_active=True,
                            volume_percent=effective_vol,
                        ),
                        shuffle_state=bool(data.get("shuffle_state", False)),
                        repeat_state=str(data.get("repeat_state") or "off"),
                        fetched_at=time.time(),
                    )

                with parent._lock:
                    parent._status.ready = bool(data.get("ready", False))
                    parent._status.device_id = str(data.get("device_id") or "")
                    parent._status.message = str(data.get("message") or "Connected")
                    parent._status.last_heartbeat = time.time()
                    if "current_track_id" in data:
                        parent._status.current_track_id = str(data.get("current_track_id") or "")
                    if parsed_playback is not None:
                        parent._status.playback = parsed_playback
                    if parsed_next is not None:
                        parent._status.next_tracks = parsed_next
                body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        bind_host = "0.0.0.0" if os.environ.get("WSL_DISTRO_NAME") else "127.0.0.1"
        try:
            server = ThreadingHTTPServer((bind_host, self.port), Handler)
        except OSError:
            # Fallback to any free local port if 8890 is busy
            server = ThreadingHTTPServer((bind_host, 0), Handler)

        server.daemon_threads = True
        self._stopping = False
        self._server = server
        with self._lock:
            self._status.running = True
            self._status.message = f"Listening at {self.url} — open in browser & click Activate"

        self._thread = threading.Thread(target=server.serve_forever, daemon=True)
        self._thread.start()

        if open_browser:
            open_url_in_browser(self.url)
        return True, f"Web Speaker started at {self.url}"

    def stop(self) -> str:
        if not self._server:
            return "Web Speaker is not running."
        with self._cmd_cond:
            self._stopping = True
            self._cmd_cond.notify_all()
        srv = self._server
        self._server = None
        srv.shutdown()
        srv.server_close()
        with self._lock:
            self._status.running = False
            self._status.ready = False
            self._status.device_id = ""
            self._status.message = "Stopped"
            self._status.current_track_id = ""
            self._status.volume_percent = 80
            self._status.playback = None
            self._status.next_tracks = []
            self._audio_status = DirectAudioStatus()
            self._yt_status = YouTubeWebStatus()
            self._local_files.clear()
        return "Stopped SpotDeck Web Speaker."
