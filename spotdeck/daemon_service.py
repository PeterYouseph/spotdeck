"""systemd --user service installer for running the SpotDeck tracker daemon automatically on WSL."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SERVICE_NAME = "spotdeck-tracker.service"


@dataclass
class ServiceResult:
    unit_path: Path
    systemd_available: bool
    enabled: bool
    message: str


def get_systemd_user_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "systemd" / "user"


def resolve_spotdeck_executable() -> str:
    found = shutil.which("spotdeck")
    if found:
        return found
    candidate = Path(sys.executable).parent / "spotdeck"
    if candidate.exists():
        return str(candidate)
    return f"{sys.executable} -m spotdeck.cli"


def render_systemd_unit(exec_cmd: str, interval_seconds: float = 10.0) -> str:
    return (
        "[Unit]\n"
        "Description=SpotDeck Local SQLite Spotify Listening Tracker\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={exec_cmd} daemon --interval {interval_seconds:g}\n"
        "Restart=on-failure\n"
        "RestartSec=15\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _systemd_user_running() -> bool:
    if not shutil.which("systemctl"):
        return False
    res = subprocess.run(
        ["systemctl", "--user", "is-system-running"],
        capture_output=True,
        text=True,
        check=False,
    )
    out = (res.stdout or "").strip()
    return out in ("running", "degraded", "starting")


def install_daemon_service(
    interval_seconds: float = 10.0,
    *,
    unit_dir: Path | None = None,
    enable_now: bool = True,
) -> ServiceResult:
    target_dir = unit_dir or get_systemd_user_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    unit_path = target_dir / SERVICE_NAME
    exec_cmd = resolve_spotdeck_executable()
    unit_path.write_text(
        render_systemd_unit(exec_cmd, interval_seconds=interval_seconds),
        encoding="utf-8",
    )

    if not enable_now or not _systemd_user_running():
        return ServiceResult(
            unit_path=unit_path,
            systemd_available=False,
            enabled=False,
            message=(
                f"Wrote unit file to {unit_path}. "
                "systemd --user is not active in this shell — enable systemd in /etc/wsl.conf "
                "([boot]\\nsystemd=true) or run `systemctl --user enable --now spotdeck-tracker.service`."
            ),
        )

    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    en = subprocess.run(
        ["systemctl", "--user", "enable", "--now", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
    )
    if en.returncode == 0:
        return ServiceResult(
            unit_path=unit_path,
            systemd_available=True,
            enabled=True,
            message=f"Installed and started {SERVICE_NAME} ({unit_path}).",
        )
    return ServiceResult(
        unit_path=unit_path,
        systemd_available=True,
        enabled=False,
        message=f"Wrote {unit_path}, but systemctl enable returned: {en.stderr.strip()}",
    )


def uninstall_daemon_service(*, unit_dir: Path | None = None) -> str:
    target_dir = unit_dir or get_systemd_user_dir()
    unit_path = target_dir / SERVICE_NAME
    if _systemd_user_running():
        subprocess.run(["systemctl", "--user", "disable", "--now", SERVICE_NAME], check=False)
    if unit_path.exists():
        unit_path.unlink()
        if _systemd_user_running():
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
        return f"Removed {unit_path}."
    return f"No service file found at {unit_path}."
