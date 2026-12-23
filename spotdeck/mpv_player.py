"""Cross-platform local mpv audio player controller (Unix socket + Windows Named Pipe IPC)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class MpvStatus:
    available: bool = False
    running: bool = False
    playing: bool = False
    position_ms: int = 0
    duration_ms: int = 0
    volume_percent: int = 80
    ended: bool = False
    error: str = ""


def _install_hint(binary: str) -> str:
    if sys.platform == "win32":
        return f"`{binary}` is not installed. Install via `winget install mpv` or switch audio output to Web Speaker."
    if sys.platform == "darwin":
        return f"`{binary}` is not installed. Install via `brew install mpv` or switch audio output to Web Speaker."
    return f"`{binary}` is not installed. Install via `sudo apt install mpv` or switch audio output to Web Speaker."


def _default_unix_ipc_path() -> Path:
    candidate = Path(tempfile.gettempdir()) / f"spotdeck-mpv-{os.getpid()}.sock"
    # macOS limits AF_UNIX sun_path to 104 bytes; fall back to /tmp if TMPDIR is deep
    if len(str(candidate).encode("utf-8")) >= 96 and Path("/tmp").is_dir():
        return Path("/tmp") / f"sd-mpv-{os.getpid()}.sock"
    return candidate


class MpvPlayer:
    """Zero-dependency mpv controller using Unix JSON IPC (Linux/WSL2/macOS) or Named Pipe (Windows)."""

    def __init__(self, binary: str = "mpv") -> None:
        self.binary = binary
        self._proc: subprocess.Popen[bytes] | None = None
        self._is_windows = os.name == "nt"
        self._ipc_path = _default_unix_ipc_path()
        self._pipe_name = rf"\\.\pipe\spotdeck-mpv-{os.getpid()}"
        self._lock = threading.Lock()
        self._volume_percent: int = 80
        self._last_url: str = ""
        self._has_loaded: bool = False

    @property
    def ipc_target(self) -> str:
        return self._pipe_name if self._is_windows else str(self._ipc_path)

    def binary_path(self) -> str | None:
        return shutil.which(self.binary)

    @property
    def is_available(self) -> bool:
        return self.binary_path() is not None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _build_env(self) -> dict[str, str]:
        env = dict(os.environ)
        # Ensure WSLg PulseAudio socket is discovered even in minimal shell sessions
        if (
            not self._is_windows
            and env.get("WSL_DISTRO_NAME")
            and not env.get("PULSE_SERVER")
            and Path("/mnt/wslg/PulseServer").exists()
        ):
            env["PULSE_SERVER"] = "unix:/mnt/wslg/PulseServer"
        return env

    def _ipc_ready(self) -> bool:
        if self._is_windows:
            try:
                with open(self._pipe_name, "r+b", buffering=0):
                    return True
            except OSError:
                return False
        return self._ipc_path.exists()

    def _ensure_process(self) -> bool:
        if self.is_running:
            return True
        bin_path = self.binary_path()
        if not bin_path:
            return False
        if not self._is_windows:
            try:
                self._ipc_path.unlink(missing_ok=True)
            except OSError:
                pass
        self._proc = subprocess.Popen(
            [
                bin_path,
                "--no-video",
                "--no-terminal",
                "--idle=yes",
                "--force-window=no",
                f"--volume={self._volume_percent}",
                f"--input-ipc-server={self.ipc_target}",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=self._build_env(),
        )
        deadline = time.time() + 2.5
        while time.time() < deadline:
            if self._ipc_ready():
                return True
            if self._proc.poll() is not None:
                return False
            time.sleep(0.05)
        return self._ipc_ready()

    def _send_ipc_payload(self, payload: bytes) -> bytes:
        if self._is_windows:
            with open(self._pipe_name, "r+b", buffering=0) as pipe:
                pipe.write(payload)
                pipe.flush()
                return pipe.readline()
        af_unix = getattr(socket, "AF_UNIX", None)
        if af_unix is None or not self._ipc_path.exists():
            return b""
        with socket.socket(af_unix, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.6)
            sock.connect(str(self._ipc_path))
            sock.sendall(payload)
            data = b""
            while b"\n" not in data:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
            return data

    def _ipc_command(self, *args: Any) -> Any:
        if not self.is_running:
            return None
        payload = json.dumps({"command": list(args)}).encode("utf-8") + b"\n"
        try:
            raw = self._send_ipc_payload(payload)
            line = raw.split(b"\n", 1)[0].decode("utf-8", errors="ignore").strip()
            if not line:
                return None
            parsed = json.loads(line)
            if parsed.get("error") == "success":
                return parsed.get("data")
            return None
        except (OSError, ValueError):
            return None

    def play_url(self, url: str, *, volume_percent: int | None = None) -> tuple[bool, str]:
        with self._lock:
            if volume_percent is not None:
                self._volume_percent = max(0, min(100, int(volume_percent)))
            if not self._ensure_process():
                return False, _install_hint(self.binary)
            self._last_url = url
            self._has_loaded = True
            self._ipc_command("set_property", "volume", self._volume_percent)
            self._ipc_command("set_property", "pause", False)
            self._ipc_command("loadfile", url, "replace")
            return True, "Playing via local mpv"

    def pause(self) -> None:
        with self._lock:
            self._ipc_command("set_property", "pause", True)

    def resume(self) -> None:
        with self._lock:
            self._ipc_command("set_property", "pause", False)

    def seek(self, position_ms: int) -> None:
        with self._lock:
            secs = max(0.0, float(position_ms) / 1000.0)
            self._ipc_command("seek", secs, "absolute")

    def set_volume(self, volume_percent: int) -> None:
        with self._lock:
            self._volume_percent = max(0, min(100, int(volume_percent)))
            if self.is_running:
                self._ipc_command("set_property", "volume", self._volume_percent)

    def get_status(self) -> MpvStatus:
        with self._lock:
            avail = self.is_available
            if not self.is_running:
                return MpvStatus(
                    available=avail,
                    running=False,
                    playing=False,
                    volume_percent=self._volume_percent,
                )
            paused = self._ipc_command("get_property", "pause")
            pos = self._ipc_command("get_property", "time-pos")
            dur = self._ipc_command("get_property", "duration")
            vol = self._ipc_command("get_property", "volume")
            idle = self._ipc_command("get_property", "idle-active")
            eof = self._ipc_command("get_property", "eof-reached")

            if isinstance(vol, (int, float)):
                self._volume_percent = max(0, min(100, int(round(vol))))

            ended = bool(self._has_loaded and (eof is True or idle is True))
            if ended:
                self._has_loaded = False

            return MpvStatus(
                available=avail,
                running=True,
                playing=bool(not paused and not idle and pos is not None),
                position_ms=max(0, int(float(pos) * 1000)) if isinstance(pos, (int, float)) else 0,
                duration_ms=max(0, int(float(dur) * 1000)) if isinstance(dur, (int, float)) else 0,
                volume_percent=self._volume_percent,
                ended=ended,
            )

    def stop(self) -> None:
        with self._lock:
            self._has_loaded = False
            proc = self._proc
            self._proc = None
            if proc is not None and proc.poll() is None:
                try:
                    self._ipc_command("quit")
                except Exception:
                    pass
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            if not self._is_windows:
                try:
                    self._ipc_path.unlink(missing_ok=True)
                except OSError:
                    pass
