"""Optional local mpv audio player controller (JSON IPC socket) for Audius / direct audio streaming."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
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


class MpvPlayer:
    """Zero-dependency mpv controller using mpv's Unix JSON IPC socket."""

    def __init__(self, binary: str = "mpv") -> None:
        self.binary = binary
        self._proc: subprocess.Popen[bytes] | None = None
        self._ipc_path = Path(tempfile.gettempdir()) / f"spotdeck-mpv-{os.getpid()}.sock"
        self._lock = threading.Lock()
        self._volume_percent: int = 80
        self._last_url: str = ""
        self._has_loaded: bool = False

    def binary_path(self) -> str | None:
        return shutil.which(self.binary)

    @property
    def is_available(self) -> bool:
        return self.binary_path() is not None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _ensure_process(self) -> bool:
        if self.is_running:
            return True
        bin_path = self.binary_path()
        if not bin_path:
            return False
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
                f"--input-ipc-server={self._ipc_path}",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        # Wait briefly for IPC socket creation
        deadline = time.time() + 2.5
        while time.time() < deadline:
            if self._ipc_path.exists():
                return True
            if self._proc.poll() is not None:
                return False
            time.sleep(0.05)
        return self._ipc_path.exists()

    def _ipc_command(self, *args: Any) -> Any:
        if not self.is_running or not self._ipc_path.exists():
            return None
        payload = json.dumps({"command": list(args)}).encode("utf-8") + b"\n"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.6)
                sock.connect(str(self._ipc_path))
                sock.sendall(payload)
                data = b""
                while b"\n" not in data:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    data += chunk
            line = data.split(b"\n", 1)[0].decode("utf-8", errors="ignore").strip()
            if not line:
                return None
            parsed = json.loads(line)
            if parsed.get("error") == "success":
                return parsed.get("data")
            return None
        except OSError:
            return None
        except ValueError:
            return None

    def play_url(self, url: str, *, volume_percent: int | None = None) -> tuple[bool, str]:
        with self._lock:
            if volume_percent is not None:
                self._volume_percent = max(0, min(100, int(volume_percent)))
            if not self._ensure_process():
                return (
                    False,
                    f"`{self.binary}` is not installed. Install mpv (`sudo apt install mpv`) "
                    "or switch audio output to Web Speaker.",
                )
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
            try:
                self._ipc_path.unlink(missing_ok=True)
            except OSError:
                pass
