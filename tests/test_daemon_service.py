"""Tests for systemd --user daemon service unit generator."""

from pathlib import Path

from spotdeck.daemon_service import (
    install_daemon_service,
    render_systemd_unit,
    uninstall_daemon_service,
)


def test_render_install_and_uninstall_systemd_unit(tmp_path: Path) -> None:
    unit_text = render_systemd_unit("/usr/local/bin/spotdeck", interval_seconds=15)
    assert "ExecStart=/usr/local/bin/spotdeck daemon --interval 15" in unit_text
    assert "Restart=on-failure" in unit_text

    res = install_daemon_service(interval_seconds=12, unit_dir=tmp_path, enable_now=False)
    assert res.unit_path.exists()
    assert "--interval 12" in res.unit_path.read_text(encoding="utf-8")

    msg = uninstall_daemon_service(unit_dir=tmp_path)
    assert "Removed" in msg
    assert not res.unit_path.exists()
