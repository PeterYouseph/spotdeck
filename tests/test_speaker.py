"""Tests for native WSL speaker integration (go-librespot + WSLg PulseAudio)."""

import os
import stat
from pathlib import Path

import spotdeck.librespot as librespot_mod
from spotdeck.config import LibrespotConfig
from spotdeck.librespot import LibrespotManager


def test_speaker_manager_detects_bundled_go_librespot_and_writes_config(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))

    # Create a deterministic fake bundled binary so test passes on fresh clones / CI
    fake_tools = tmp_path / ".tools"
    (fake_tools / "lib").mkdir(parents=True)
    fake_bin = fake_tools / "go-librespot"
    fake_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    os.chmod(fake_bin, stat.S_IRWXU)
    monkeypatch.setattr(librespot_mod, "_project_tools_dir", lambda: fake_tools)

    mgr = LibrespotManager(LibrespotConfig(device_name="WSL-SpotDeck", backend="pulseaudio"))
    diag = mgr.diagnose()
    assert diag.backend_engine == "go-librespot"
    assert diag.binary_path == str(fake_bin)

    cmd = mgr.build_command()
    assert cmd[0] == str(fake_bin)
    assert "--config_dir" in cmd

    cfg_file = mgr.go_librespot_config_dir / "config.yml"
    assert cfg_file.exists()
    yml = cfg_file.read_text(encoding="utf-8")
    assert 'device_name: "WSL-SpotDeck"' in yml
    assert 'audio_backend: "pulseaudio"' in yml
    assert 'type: "interactive"' in yml
    assert "callback_port: 8889" in yml

    env = mgr.build_env()
    assert str(fake_tools / "lib") in env.get("LD_LIBRARY_PATH", "")

    # Before first login, background start should politely ask to run `speaker login`
    ok, msg = mgr.start()
    assert ok is False
    assert "spotdeck speaker login" in msg
