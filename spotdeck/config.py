"""Configuration management for SpotDeck (XDG TOML config & local data paths)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888/callback"
SUPPORTED_PROVIDERS = ("spotify", "audius")


def get_config_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "spotdeck"


def get_data_dir() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "spotdeck"


def get_cache_dir() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "spotdeck"


@dataclass
class FlowConfig:
    enabled_by_default: bool = False
    focus_minutes: int = 25
    short_break_minutes: int = 5
    long_break_minutes: int = 15
    cycles_before_long_break: int = 4
    focus_playlist: str = ""
    break_playlist: str = ""
    focus_volume: int | None = None
    break_volume: int | None = None
    hook_tracks: dict[str, str] = field(
        default_factory=lambda: {
            "build-pass": "",
            "build-fail": "",
            "commit": "",
        }
    )


@dataclass
class ArchiverConfig:
    source_playlist: str = "Discover Weekly"
    archive_playlist: str = "Discover Weekly Archive"


@dataclass
class LibrespotConfig:
    enabled: bool = False
    device_name: str = "WSL-SpotDeck"
    backend: str = "pulseaudio"
    bitrate: int = 320
    binary: str = "librespot"


@dataclass
class VibeConfig:
    lastfm_api_key: str = ""
    ollama_url: str = ""
    ollama_model: str = "llama3.2"


@dataclass
class AudiusConfig:
    app_name: str = "SpotDeck"
    api_key: str = ""
    handle: str = ""
    audio_backend: str = "web_speaker"  # "web_speaker" or "mpv"
    mpv_binary: str = "mpv"


@dataclass
class AppConfig:
    active_provider: str = "spotify"
    client_id: str = ""
    redirect_uri: str = DEFAULT_REDIRECT_URI
    theme: str = "spotdeck"
    visual_mode: str = "art"
    poll_interval_seconds: float = 12.0
    daemon_poll_seconds: float = 20.0
    skip_threshold_seconds: float = 30.0
    skip_threshold_ratio: float = 0.4
    flow: FlowConfig = field(default_factory=FlowConfig)
    archiver: ArchiverConfig = field(default_factory=ArchiverConfig)
    librespot: LibrespotConfig = field(default_factory=LibrespotConfig)
    vibe: VibeConfig = field(default_factory=VibeConfig)
    audius: AudiusConfig = field(default_factory=AudiusConfig)

    @property
    def config_path(self) -> Path:
        return get_config_dir() / "config.toml"

    @property
    def token_path(self) -> Path:
        return get_data_dir() / "token.json"

    @property
    def audius_library_path(self) -> Path:
        return get_data_dir() / "audius_library.json"

    @property
    def db_path(self) -> Path:
        return get_data_dir() / "history.db"

    @property
    def quotes_path(self) -> Path:
        return get_data_dir() / "quotes.md"

    @property
    def canvases_dir(self) -> Path:
        return get_data_dir() / "canvases"

    @property
    def cache_dir(self) -> Path:
        return get_cache_dir()


def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _fmt_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return f'"{_toml_escape(str(value))}"'


def render_config_toml(cfg: AppConfig) -> str:
    lines: list[str] = [
        "# SpotDeck configuration (zero-infra local setup)",
        f'active_provider = {_fmt_value(cfg.active_provider)}',
        f'client_id = {_fmt_value(cfg.client_id)}',
        f'redirect_uri = {_fmt_value(cfg.redirect_uri)}',
        f'theme = {_fmt_value(cfg.theme)}',
        f'visual_mode = {_fmt_value(cfg.visual_mode)}',
        f"poll_interval_seconds = {cfg.poll_interval_seconds}",
        f"daemon_poll_seconds = {cfg.daemon_poll_seconds}",
        f"skip_threshold_seconds = {cfg.skip_threshold_seconds}",
        f"skip_threshold_ratio = {cfg.skip_threshold_ratio}",
        "",
        "[flow]",
        f"enabled_by_default = {_fmt_value(cfg.flow.enabled_by_default)}",
        f"focus_minutes = {cfg.flow.focus_minutes}",
        f"short_break_minutes = {cfg.flow.short_break_minutes}",
        f"long_break_minutes = {cfg.flow.long_break_minutes}",
        f"cycles_before_long_break = {cfg.flow.cycles_before_long_break}",
        f'focus_playlist = {_fmt_value(cfg.flow.focus_playlist)}',
        f'break_playlist = {_fmt_value(cfg.flow.break_playlist)}',
    ]
    if cfg.flow.focus_volume is not None:
        lines.append(f"focus_volume = {cfg.flow.focus_volume}")
    if cfg.flow.break_volume is not None:
        lines.append(f"break_volume = {cfg.flow.break_volume}")

    lines.extend(["", "[flow.hook_tracks]"])
    for event_name, target in sorted(cfg.flow.hook_tracks.items()):
        lines.append(f'"{_toml_escape(event_name)}" = {_fmt_value(target)}')

    lines.extend(
        [
            "",
            "[archiver]",
            f'source_playlist = {_fmt_value(cfg.archiver.source_playlist)}',
            f'archive_playlist = {_fmt_value(cfg.archiver.archive_playlist)}',
            "",
            "[librespot]",
            f"enabled = {_fmt_value(cfg.librespot.enabled)}",
            f'device_name = {_fmt_value(cfg.librespot.device_name)}',
            f'backend = {_fmt_value(cfg.librespot.backend)}',
            f"bitrate = {cfg.librespot.bitrate}",
            f'binary = {_fmt_value(cfg.librespot.binary)}',
            "",
            "[vibe]",
            f'lastfm_api_key = {_fmt_value(cfg.vibe.lastfm_api_key)}',
            f'ollama_url = {_fmt_value(cfg.vibe.ollama_url)}',
            f'ollama_model = {_fmt_value(cfg.vibe.ollama_model)}',
            "",
            "[audius]",
            f'app_name = {_fmt_value(cfg.audius.app_name)}',
            f'api_key = {_fmt_value(cfg.audius.api_key)}',
            f'handle = {_fmt_value(cfg.audius.handle)}',
            f'audio_backend = {_fmt_value(cfg.audius.audio_backend)}',
            f'mpv_binary = {_fmt_value(cfg.audius.mpv_binary)}',
            "",
        ]
    )
    return "\n".join(lines)


def load_config(path: Path | None = None) -> AppConfig:
    cfg = AppConfig()
    config_path = path or cfg.config_path
    if config_path.exists():
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
        provider_raw = str(raw.get("active_provider", cfg.active_provider)).strip().lower()
        if provider_raw in SUPPORTED_PROVIDERS:
            cfg.active_provider = provider_raw
        cfg.client_id = str(raw.get("client_id", cfg.client_id))
        cfg.redirect_uri = str(raw.get("redirect_uri", cfg.redirect_uri))
        cfg.theme = str(raw.get("theme", cfg.theme))
        cfg.visual_mode = str(raw.get("visual_mode", cfg.visual_mode))
        cfg.poll_interval_seconds = float(
            raw.get("poll_interval_seconds", cfg.poll_interval_seconds)
        )
        cfg.daemon_poll_seconds = float(
            raw.get("daemon_poll_seconds", cfg.daemon_poll_seconds)
        )
        cfg.skip_threshold_seconds = float(
            raw.get("skip_threshold_seconds", cfg.skip_threshold_seconds)
        )
        cfg.skip_threshold_ratio = float(
            raw.get("skip_threshold_ratio", cfg.skip_threshold_ratio)
        )

        flow_raw = raw.get("flow", {})
        if isinstance(flow_raw, dict):
            cfg.flow.enabled_by_default = bool(
                flow_raw.get("enabled_by_default", cfg.flow.enabled_by_default)
            )
            cfg.flow.focus_minutes = int(
                flow_raw.get("focus_minutes", cfg.flow.focus_minutes)
            )
            cfg.flow.short_break_minutes = int(
                flow_raw.get("short_break_minutes", cfg.flow.short_break_minutes)
            )
            cfg.flow.long_break_minutes = int(
                flow_raw.get("long_break_minutes", cfg.flow.long_break_minutes)
            )
            cfg.flow.cycles_before_long_break = int(
                flow_raw.get(
                    "cycles_before_long_break", cfg.flow.cycles_before_long_break
                )
            )
            cfg.flow.focus_playlist = str(
                flow_raw.get("focus_playlist", cfg.flow.focus_playlist)
            )
            cfg.flow.break_playlist = str(
                flow_raw.get("break_playlist", cfg.flow.break_playlist)
            )
            if "focus_volume" in flow_raw:
                cfg.flow.focus_volume = int(flow_raw["focus_volume"])
            if "break_volume" in flow_raw:
                cfg.flow.break_volume = int(flow_raw["break_volume"])
            hooks_raw = flow_raw.get("hook_tracks", {})
            if isinstance(hooks_raw, dict):
                cfg.flow.hook_tracks.update(
                    {str(k): str(v) for k, v in hooks_raw.items()}
                )

        arch_raw = raw.get("archiver", {})
        if isinstance(arch_raw, dict):
            cfg.archiver.source_playlist = str(
                arch_raw.get("source_playlist", cfg.archiver.source_playlist)
            )
            cfg.archiver.archive_playlist = str(
                arch_raw.get("archive_playlist", cfg.archiver.archive_playlist)
            )

        ls_raw = raw.get("librespot", {})
        if isinstance(ls_raw, dict):
            cfg.librespot.enabled = bool(ls_raw.get("enabled", cfg.librespot.enabled))
            cfg.librespot.device_name = str(
                ls_raw.get("device_name", cfg.librespot.device_name)
            )
            cfg.librespot.backend = str(ls_raw.get("backend", cfg.librespot.backend))
            cfg.librespot.bitrate = int(ls_raw.get("bitrate", cfg.librespot.bitrate))
            cfg.librespot.binary = str(ls_raw.get("binary", cfg.librespot.binary))

        vibe_raw = raw.get("vibe", {})
        if isinstance(vibe_raw, dict):
            cfg.vibe.lastfm_api_key = str(
                vibe_raw.get("lastfm_api_key", cfg.vibe.lastfm_api_key)
            )
            cfg.vibe.ollama_url = str(vibe_raw.get("ollama_url", cfg.vibe.ollama_url))
            cfg.vibe.ollama_model = str(
                vibe_raw.get("ollama_model", cfg.vibe.ollama_model)
            )

        au_raw = raw.get("audius", {})
        if isinstance(au_raw, dict):
            cfg.audius.app_name = str(au_raw.get("app_name", cfg.audius.app_name))
            cfg.audius.api_key = str(au_raw.get("api_key", cfg.audius.api_key))
            cfg.audius.handle = str(au_raw.get("handle", cfg.audius.handle)).lstrip("@")
            backend = str(au_raw.get("audio_backend", cfg.audius.audio_backend)).strip().lower()
            if backend in ("web_speaker", "mpv"):
                cfg.audius.audio_backend = backend
            cfg.audius.mpv_binary = str(au_raw.get("mpv_binary", cfg.audius.mpv_binary))

    # Environment variable overrides for convenience
    env_client_id = os.environ.get("SPOTDECK_CLIENT_ID") or os.environ.get(
        "SPOTIFY_CLIENT_ID"
    )
    if env_client_id:
        cfg.client_id = env_client_id.strip()

    env_au_key = os.environ.get("SPOTDECK_AUDIUS_API_KEY") or os.environ.get(
        "AUDIUS_API_KEY"
    )
    if env_au_key:
        cfg.audius.api_key = env_au_key.strip()

    env_au_handle = os.environ.get("SPOTDECK_AUDIUS_HANDLE") or os.environ.get(
        "AUDIUS_HANDLE"
    )
    if env_au_handle:
        cfg.audius.handle = env_au_handle.strip().lstrip("@")

    return cfg


def save_config(cfg: AppConfig, path: Path | None = None) -> Path:
    config_path = path or cfg.config_path
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(render_config_toml(cfg), encoding="utf-8")
    if cfg.audius.api_key:
        try:
            os.chmod(config_path, 0o600)
        except OSError:
            pass
    return config_path
