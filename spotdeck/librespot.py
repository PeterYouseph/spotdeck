"""Native WSL Spotify Connect speaker manager (go-librespot / librespot + WSLg PulseAudio)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import httpx

from spotdeck.auth import open_url_in_browser
from spotdeck.config import LibrespotConfig, get_cache_dir, get_config_dir

OAUTH_URL_RE = re.compile(r"https://accounts\.spotify\.com/authorize\S+")


def _project_tools_dir() -> Path:
    return Path(__file__).resolve().parent.parent / ".tools"


@dataclass
class SpeakerDiagnostics:
    is_wsl: bool
    wslg_gui_enabled: bool
    pulse_socket_present: bool
    pactl_available: bool
    backend_engine: str | None  # "go-librespot" | "librespot" | "spotifyd" | None
    binary_path: str | None
    credentials_cached: bool
    running: bool = False

    @property
    def ready_for_native_audio(self) -> bool:
        return self.binary_path is not None


class LibrespotManager:
    """Manages native WSL audio playback via go-librespot (bundled) or librespot."""

    def __init__(self, cfg: LibrespotConfig) -> None:
        self.cfg = cfg
        self._proc: subprocess.Popen[bytes] | None = None

    @property
    def go_librespot_config_dir(self) -> Path:
        return get_config_dir() / "go-librespot"

    @property
    def go_librespot_credentials_path(self) -> Path:
        return self.go_librespot_config_dir / "credentials.json"

    def _detect_engine(self) -> tuple[str | None, str | None]:
        tools = _project_tools_dir()
        bundled_go = tools / "go-librespot"
        if bundled_go.is_file() and os.access(bundled_go, os.X_OK):
            return "go-librespot", str(bundled_go)
        if found := shutil.which("go-librespot"):
            return "go-librespot", found
        if found := (shutil.which(self.cfg.binary) or shutil.which("librespot")):
            return "librespot", found
        if found := shutil.which("spotifyd"):
            return "spotifyd", found
        return None, None

    def diagnose(self) -> SpeakerDiagnostics:
        pulse_socket = Path("/mnt/wslg/PulseServer")
        engine, binary_path = self._detect_engine()
        if engine == "go-librespot":
            creds_cached = self.go_librespot_credentials_path.exists()
        else:
            creds_cached = (get_cache_dir() / "librespot" / "credentials.json").exists()

        return SpeakerDiagnostics(
            is_wsl=bool(os.environ.get("WSL_DISTRO_NAME")),
            wslg_gui_enabled=os.environ.get("WSL2_GUI_APPS_ENABLED") == "1",
            pulse_socket_present=pulse_socket.exists(),
            pactl_available=shutil.which("pactl") is not None,
            backend_engine=engine,
            binary_path=binary_path,
            credentials_cached=creds_cached,
            running=self.is_running,
        )

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def ensure_go_librespot_config(self) -> Path:
        """Write a WSLg-ready PulseAudio config.yml for go-librespot."""
        cfg_dir = self.go_librespot_config_dir
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_file = cfg_dir / "config.yml"

        pulse_socket = "/mnt/wslg/PulseServer"
        socket_line = (
            f'audio_backend_runtime_socket: "{pulse_socket}"\n'
            if Path(pulse_socket).exists() or os.environ.get("WSL_DISTRO_NAME")
            else ""
        )
        content = (
            f'device_name: "{self.cfg.device_name}"\n'
            'device_type: "computer"\n'
            f'audio_backend: "{self.cfg.backend}"\n'
            f"{socket_line}"
            f"bitrate: {self.cfg.bitrate}\n"
            "zeroconf_enabled: true\n"
            "credentials:\n"
            '  type: "interactive"\n'
            "  interactive:\n"
            "    callback_port: 8889\n"
        )
        cfg_file.write_text(content, encoding="utf-8")
        return cfg_file

    def build_env(self) -> dict[str, str]:
        env = os.environ.copy()
        if Path("/mnt/wslg/PulseServer").exists() and "PULSE_SERVER" not in env:
            env["PULSE_SERVER"] = "unix:/mnt/wslg/PulseServer"
        tools_lib = _project_tools_dir() / "lib"
        if tools_lib.is_dir():
            existing = env.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = (
                f"{tools_lib}:{existing}" if existing else str(tools_lib)
            )
        return env

    def build_command(self, enable_oauth: bool = True) -> list[str]:
        engine, binary_path = self._detect_engine()
        if engine == "go-librespot" and binary_path:
            self.ensure_go_librespot_config()
            return [binary_path, "--config_dir", str(self.go_librespot_config_dir)]

        binary = binary_path or self.cfg.binary
        cache_dir = get_cache_dir() / "librespot"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            binary,
            "--name",
            self.cfg.device_name,
            "--bitrate",
            str(self.cfg.bitrate),
            "--backend",
            self.cfg.backend,
            "--cache",
            str(cache_dir),
            "--device-type",
            "computer",
        ]
        if enable_oauth:
            cmd.append("--enable-oauth")
        return cmd

    def run_foreground(self, open_browser: bool = True) -> int:
        """Run the WSL speaker interactively, with WSL2 paste-URL loopback relay fallback."""
        diag = self.diagnose()
        if not diag.binary_path:
            raise FileNotFoundError(
                "No native speaker binary found (expected go-librespot or librespot)."
            )
        cmd = self.build_command(enable_oauth=True)
        env = self.build_env()
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        stop_stdin = threading.Event()
        opened_browser = False

        def _stdin_relay() -> None:
            while not stop_stdin.is_set() and proc.poll() is None:
                try:
                    line = sys.stdin.readline()
                except Exception:
                    break
                if not line:
                    break
                pasted = line.strip()
                if pasted.startswith("http://127.0.0.1:") or pasted.startswith("http://localhost:"):
                    local_url = pasted.replace("http://localhost:", "http://127.0.0.1:", 1)
                    try:
                        resp = httpx.get(local_url, timeout=10.0)
                        print(
                            f"\n[SpotDeck] Forwarded callback inside WSL (HTTP {resp.status_code})! "
                            "Speaker authentication completing...",
                            flush=True,
                        )
                    except Exception as exc:
                        print(f"\n[SpotDeck] Could not forward callback URL: {exc}", flush=True)

        stdin_thread = threading.Thread(target=_stdin_relay, daemon=True)
        stdin_thread.start()

        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                print(raw_line, end="", flush=True)
                if not opened_browser:
                    m = OAUTH_URL_RE.search(raw_line)
                    if m:
                        opened_browser = True
                        if open_browser:
                            open_url_in_browser(m.group(0))
                        print(
                            "\n[SpotDeck WSL Tip] If your Windows browser shows '127.0.0.1 refused' "
                            "after clicking Approve,\n"
                            "copy the full URL from your browser address bar "
                            "(http://127.0.0.1:8889/login?code=...) and paste it right here + Enter!\n",
                            flush=True,
                        )
            return int(proc.wait())
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
            return 0
        finally:
            stop_stdin.set()

    def start(self, enable_oauth: bool = False) -> tuple[bool, str]:
        if self.is_running:
            return True, f"WSL speaker already running as '{self.cfg.device_name}'."
        diag = self.diagnose()
        if not diag.binary_path:
            return (
                False,
                "No native speaker binary found. Install go-librespot or librespot.",
            )
        if diag.backend_engine == "go-librespot" and not diag.credentials_cached:
            return (
                False,
                "First-time speaker login needed! Run `spotdeck speaker login` in WSL once "
                "to authorize Spotify audio playback.",
            )

        log_path = get_cache_dir() / "speaker.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = self.build_command(enable_oauth=enable_oauth)
        env = self.build_env()
        try:
            log_file = open(log_path, "ab")
            self._proc = subprocess.Popen(
                cmd,
                env=env,
                stdout=log_file,
                stderr=log_file,
            )
            log_file.close()
            return (
                True,
                f"Started WSL speaker '{self.cfg.device_name}' ({diag.backend_engine}, PID {self._proc.pid}).",
            )
        except OSError as exc:
            return False, f"Failed to start WSL speaker: {exc}"

    def stop(self) -> str:
        if not self.is_running or self._proc is None:
            return "WSL speaker is not running."
        self._proc.terminate()
        try:
            self._proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self._proc.kill()
        self._proc = None
        return "Stopped WSL speaker."
