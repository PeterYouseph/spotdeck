"""SpotDeck Textual TUI: Terminal Music Cockpit, Synced Lyrics, Tracker & Flow State."""

from __future__ import annotations

import asyncio
import math
import time
from datetime import datetime
from typing import Any

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.theme import Theme
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    ProgressBar,
    Select,
    Static,
    TabbedContent,
    TabPane,
)

from spotdeck.archiver import archive_playlist
from spotdeck.art import VISUAL_MODE_LABELS, VISUAL_MODES, AlbumArtRenderer
from spotdeck.audius import AudiusClient, DemoAudiusClient
from spotdeck.config import SUPPORTED_PROVIDERS, AppConfig, save_config
from spotdeck.db import HistoryDB
from spotdeck.flow import FlowStateEngine
from spotdeck.librespot import LibrespotManager
from spotdeck.lyrics import LyricsProvider, LyricsResult
from spotdeck.playlists import (
    bookmark_lyric_quote,
    copy_to_clipboard,
    deduplicate_playlist,
    sort_playlist,
)
from spotdeck.providers import (
    DemoInternetArchiveClient,
    DemoJellyfinClient,
    DemoLocalMusicClient,
    DemoRadioBrowserClient,
    DemoSubsonicClient,
    DemoYouTubeClient,
    DirectAudioClientBase,
    YouTubeClient,
    get_provider_capabilities,
)
from spotdeck.radio import start_radio
from spotdeck.spotify import (
    Device,
    PlaybackState,
    Playlist,
    SpotifyAPIError,
    SpotifyClientProtocol,
    Track,
)
from spotdeck.tracker import ListeningTracker
from spotdeck.vibe import generate_vibe_tracks
from spotdeck.webplayer import WebPlayerServer
from spotdeck.wrapped_export import export_wrapped_html


def _render_visualizer(track_id: str, position_ms: int, is_playing: bool, bars: int = 28) -> str:
    """Render a smooth playback-reactive Unicode spectrum strip."""
    glyphs = "▁▂▃▄▅▆▇█"
    if not is_playing:
        return f"[dim]{'▁' * bars}[/]"
    seed = sum(ord(ch) for ch in (track_id or "spotdeck")) % 37
    t = position_ms / 240.0
    out: list[str] = []
    for i in range(bars):
        wave = (
            math.sin(t + i * 0.55 + seed) * 0.45
            + math.cos(t * 1.4 - i * 0.35) * 0.35
            + 0.55
        )
        # Taper slightly toward edges like a real frequency analyzer
        edge = 1.0 - abs((i - (bars - 1) / 2.0) / (bars / 1.7)) * 0.35
        level = max(0.0, min(1.0, wave * edge))
        out.append(glyphs[min(len(glyphs) - 1, int(level * len(glyphs)))])
    return f"[bold #1DB954]{''.join(out)}[/]"


def _fmt_ms(ms: int) -> str:
    total_sec = max(0, int(ms // 1000))
    mins, secs = divmod(total_sec, 60)
    return f"{mins:02d}:{secs:02d}"


def _render_hourly_heatmap(counts: list[int]) -> str:
    blocks = " ▁▂▃▄▅▆▇█"
    peak = max(counts) if counts else 0
    if peak == 0:
        bars = "▁" * 24
    else:
        bars = "".join(
            blocks[min(len(blocks) - 1, round((c / peak) * (len(blocks) - 1)))]
            if c > 0
            else "·"
            for c in counts
        )
    return (
        f"24h Activity: [bold #1DB954]{bars}[/]\n"
        f"              00  04  08  12  16  20  23"
    )


SPOTDECK_THEME = Theme(
    name="spotdeck",
    primary="#1DB954",
    secondary="#1ed760",
    accent="#1DB954",
    foreground="#e6edf3",
    background="#0e1116",
    surface="#13171e",
    panel="#161b22",
    success="#1DB954",
    warning="#d29922",
    error="#f85149",
    dark=True,
)


class SpotDeckApp(App[None]):
    """Cross-platform Terminal Music Cockpit built with Textual."""

    TITLE = "SpotDeck"
    SUB_TITLE = "Terminal Music Cockpit"

    CSS = """
    Screen {
        background: $background;
        color: $text;
    }

    Header {
        background: $panel;
        color: $primary;
    }

    Footer {
        background: $panel;
    }

    #status-strip {
        height: 1;
        background: $panel;
        color: $text-muted;
        padding: 0 2;
    }

    #main-tabs {
        height: 1fr;
    }

    #main-tabs ContentSwitcher {
        height: 1fr;
    }

    TabPane {
        height: 1fr;
        padding: 0 1;
    }

    .panel {
        border: round $panel-lighten-1;
        background: $surface;
        padding: 0 1;
        margin: 0 1 1 0;
    }

    .panel-title {
        color: $primary;
        text-style: bold;
        margin-bottom: 0;
    }

    #cockpit-grid {
        height: 1fr;
    }

    #left-col {
        width: 46;
        min-width: 34;
        height: 1fr;
    }

    #right-col {
        width: 1fr;
        height: 1fr;
    }

    #album-art {
        height: 10;
        content-align: center middle;
        margin: 1 0;
    }

    #track-title {
        text-style: bold;
        color: $text;
    }

    #track-artist {
        color: $primary;
    }

    #track-album {
        color: $text-muted;
        margin-bottom: 0;
    }

    #progress-row {
        height: 1;
        margin-bottom: 0;
    }

    #progress-bar {
        width: 1fr;
    }

    #time-label {
        width: 14;
        text-align: right;
        color: $text-muted;
    }

    #visualizer-strip {
        height: 1;
        margin-bottom: 0;
        content-align: center middle;
    }

    #controls-row {
        height: auto;
        margin-bottom: 0;
    }

    #controls-row Button, #track-actions-row Button {
        width: 1fr;
        min-width: 5;
        padding: 0;
        margin-right: 1;
    }

    #btn-vup, #btn-visual {
        margin-right: 0;
    }

    .-ansi #controls-row Button, .-ansi #track-actions-row Button {
        min-width: 5;
        padding: 0;
    }

    #track-actions-row {
        height: auto;
        margin-bottom: 0;
    }

    #device-select {
        margin-top: 0;
    }

    #lyrics-panel {
        height: 2fr;
        min-height: 7;
    }

    #lyrics-scroll {
        height: 1fr;
    }

    #queue-panel {
        height: 1fr;
        min-height: 6;
    }

    #queue-scroll {
        height: 1fr;
    }

    #queue-content {
        width: 1fr;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }

    #search-scroll, #stats-scroll, #flow-scroll {
        height: 1fr;
    }

    #search-bar, #search-actions {
        height: auto;
        margin-bottom: 1;
    }

    #search-bar Input {
        width: 1fr;
        margin-right: 1;
    }

    #search-bar Button, #search-actions Button {
        min-width: 8;
        padding: 0 1;
        margin-right: 1;
    }

    #search-results {
        height: 8;
        min-height: 5;
        margin-bottom: 1;
    }

    #playlists-table {
        height: 8;
        min-height: 5;
    }

    #tab-search .panel, #tab-stats .panel, #tab-flow .panel {
        height: auto;
    }

    #stats-controls {
        height: auto;
        margin-bottom: 1;
    }

    #stats-controls Button {
        min-width: 6;
        padding: 0 1;
        margin-right: 1;
    }

    #stats-summary {
        margin-bottom: 1;
    }

    #stats-tables {
        height: auto;
        min-height: 8;
    }

    #top-tracks-table, #top-artists-table {
        width: 1fr;
        height: 8;
        min-height: 6;
        margin-right: 1;
    }

    #recent-plays-table {
        height: 9;
        min-height: 5;
        margin-top: 1;
    }

    #flow-timer-display {
        text-style: bold;
        color: $primary;
        margin: 1 0;
    }

    .inline-row {
        height: auto;
        margin-bottom: 1;
    }

    .inline-row Input {
        width: 1fr;
        margin-right: 1;
    }

    .inline-row Button {
        min-width: 6;
        padding: 0 1;
        margin-right: 1;
    }

    /* Responsive breakpoints applied dynamically on resize */
    .-narrow .panel {
        padding: 0 1;
        margin: 0 0 1 0;
    }

    .-narrow #left-col {
        width: 39;
        min-width: 34;
    }

    .-narrow #stats-tables {
        layout: vertical;
        height: auto;
    }

    .-narrow #top-tracks-table, .-narrow #top-artists-table {
        width: 1fr;
        height: 7;
        margin-right: 0;
        margin-bottom: 1;
    }

    .-ultra-narrow #cockpit-grid {
        layout: vertical;
        overflow-y: auto;
    }

    .-ultra-narrow #left-col {
        width: 1fr;
        height: auto;
        min-width: 0;
    }

    .-ultra-narrow #right-col {
        width: 1fr;
        height: auto;
    }

    .-ultra-narrow #lyrics-panel {
        height: 10;
    }

    .-ultra-narrow #queue-panel {
        height: 7;
    }

    .-short Button {
        height: 1;
        border: none;
        padding: 0 1;
    }

    .-short #controls-row Button, .-short #track-actions-row Button {
        padding: 0;
    }

    .-ansi.-short Button {
        min-width: 5;
        padding: 0 1;
        border: none;
    }

    .-ansi.-short #controls-row Button, .-ansi.-short #track-actions-row Button {
        padding: 0;
    }

    .-short #album-art {
        margin: 0;
    }

    .-short .panel {
        padding: 0 1;
        margin: 0 0 1 0;
    }

    .-short .panel-title {
        margin-bottom: 0;
    }

    .-short #track-album, .-short #progress-row, .-short #visualizer-strip, .-short #controls-row, .-short #track-actions-row {
        margin-bottom: 0;
    }

    .-short #search-results, .-short #playlists-table {
        height: 6;
    }
    """

    BINDINGS = [
        Binding("space", "toggle_play", "Play/Pause"),
        Binding("n", "next_track", "Next"),
        Binding("p", "prev_track", "Prev"),
        Binding("[", "seek_back", "-10s", show=False),
        Binding("]", "seek_forward", "+10s", show=False),
        Binding("left", "seek_back", "-10s", show=False),
        Binding("right", "seek_forward", "+10s", show=False),
        Binding("s", "toggle_shuffle", "Shuf"),
        Binding("l", "cycle_repeat", "Rep"),
        Binding("+", "vol_up", "Vol+"),
        Binding("=", "vol_up", "Vol+", show=False),
        Binding("-", "vol_down", "Vol-"),
        Binding("k", "toggle_karaoke", "Karaoke"),
        Binding("v", "cycle_visual_mode", "Visual"),
        Binding("g", "go_to_radio", "Radio"),
        Binding("h", "toggle_like", "Like"),
        Binding("o", "go_to_album", "Album", show=False),
        Binding("c", "copy_track_link", "CopyLink", show=False),
        Binding("b", "bookmark_lyric", "Quote", show=False),
        Binding("a", "queue_highlighted", "Queue", show=False),
        Binding("f", "toggle_flow", "Flow"),
        Binding("w", "toggle_web_speaker", "WebSpeaker"),
        Binding("m", "cycle_provider", "Service"),
        Binding("t", "cycle_theme", "Theme"),
        Binding("/", "focus_search", "Search"),
        Binding("1", "tab_cockpit", "1:Cockpit", show=False),
        Binding("2", "tab_search", "2:Search", show=False),
        Binding("3", "tab_stats", "3:Stats", show=False),
        Binding("4", "tab_flow", "4:Flow", show=False),
        Binding("r", "refresh_all", "Refresh"),
        Binding("escape", "blur_input", "Unfocus", show=False),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(
        self,
        client: SpotifyClientProtocol,
        config: AppConfig,
        db: HistoryDB,
        *,
        demo_mode: bool = False,
        start_flow: bool = False,
        start_speaker: bool = False,
        start_web_speaker: bool = False,
        token_getter: Any = None,
        open_web_speaker_browser: bool = True,
        clients: dict[str, SpotifyClientProtocol] | None = None,
        active_provider: str | None = None,
    ) -> None:
        super().__init__()
        self._clients: dict[str, SpotifyClientProtocol] = dict(clients) if clients else {}
        primary_provider = str(getattr(client, "provider_name", "spotify"))
        self._clients.setdefault(primary_provider, client)
        if demo_mode:
            demo_defaults: dict[str, Any] = {
                "audius": DemoAudiusClient,
                "radio": DemoRadioBrowserClient,
                "local": DemoLocalMusicClient,
                "youtube": DemoYouTubeClient,
                "archive": DemoInternetArchiveClient,
                "subsonic": DemoSubsonicClient,
                "jellyfin": DemoJellyfinClient,
            }
            for prov_id, cls in demo_defaults.items():
                if prov_id not in self._clients:
                    self._clients[prov_id] = cls()

        chosen = (active_provider or primary_provider).strip().lower()
        self._active_provider: str = chosen if chosen in self._clients else primary_provider
        self.client: SpotifyClientProtocol = self._clients[self._active_provider]
        self.config = config
        self.db = db
        self.demo_mode = demo_mode
        self._start_flow_on_mount = start_flow
        self._start_speaker_on_mount = start_speaker
        self._start_web_speaker_on_mount = start_web_speaker
        self._open_web_speaker_browser = open_web_speaker_browser

        self.tracker = ListeningTracker(
            db,
            skip_threshold_seconds=config.skip_threshold_seconds,
            skip_threshold_ratio=config.skip_threshold_ratio,
        )
        self.flow = FlowStateEngine(config.flow, self.client, db=db)
        self.lyrics_provider = LyricsProvider(config.cache_dir, demo_mode=demo_mode)
        self.art_renderer = AlbumArtRenderer(config.cache_dir, canvases_dir=config.canvases_dir)
        self.librespot = LibrespotManager(config.librespot)
        self.web_player = WebPlayerServer(
            token_getter=token_getter,
            demo_mode=demo_mode,
        )
        for prov_client in self._clients.values():
            attach_fn = getattr(prov_client, "attach_web_player", None)
            if callable(attach_fn):
                attach_fn(self.web_player)
        self._audio_mode: str = "remote"
        self._karaoke_fullscreen: bool = False
        self._web_speaker_was_ready: bool = False
        self._last_audio_wp_heartbeat: float = 0.0
        self._last_yt_wp_heartbeat: float = 0.0
        self._stats_provider: str = "all"
        self._visual_mode: str = (
            config.visual_mode if config.visual_mode in VISUAL_MODES else "art"
        )
        self._visual_frame_idx: int = 0
        self._current_track_liked: bool = False
        self._art_size: tuple[int, int] = (26, 10)

        self.register_theme(SPOTDECK_THEME)
        initial_theme = config.theme if config.theme in self.available_themes else "spotdeck"
        self.theme = initial_theme

        self._playback: PlaybackState | None = None
        self._devices: list[Device] = []
        self._api_queue: list[Track] = []
        self._queue: list[Track] = []
        self._search_tracks: list[Track] = []
        self._playlists: list[Playlist] = []
        self._current_lyrics: LyricsResult | None = None
        self._last_track_id: str = ""
        self._queue_fetched_for_track_id: str = ""
        self._last_device_signature: tuple[tuple[tuple[str, str], ...], str] | None = None
        self._last_wp_heartbeat: float = 0.0
        self._poll_in_flight: bool = False
        self._poll_pending: bool = False
        self._poll_count: int = 0
        self._extras_task: asyncio.Task[None] | None = None
        self._visual_warm_task: asyncio.Task[None] | None = None
        self._delayed_refresh_timer: Any = None
        self._queue_refresh_timer: Any = None
        self._poll_timer: Any = None
        self._clock_timer: Any = None
        self._queue_refresh_in_flight: bool = False
        self._last_rendered_time_str: str = ""
        self._last_rendered_lyric_key: tuple[str, int, str] | None = None
        self._stats_days: int | None = 30
        self._status_message: str = "DEMO MODE (no credentials needed)" if demo_mode else "LIVE Spotify"

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static(self._status_message, id="status-strip")

        with TabbedContent(id="main-tabs"):
            with TabPane("1 · Cockpit", id="tab-cockpit"):
                with Horizontal(id="cockpit-grid"):
                    with VerticalScroll(id="left-col", classes="panel"):
                        yield Static("NOW PLAYING", classes="panel-title")
                        yield Static("", id="album-art")
                        yield Static("No track playing", id="track-title")
                        yield Static("—", id="track-artist")
                        yield Static("", id="track-album")
                        with Horizontal(id="progress-row"):
                            yield ProgressBar(total=100, show_eta=False, show_percentage=False, id="progress-bar")
                            yield Static("00:00 / 00:00", id="time-label")
                        yield Static("", id="visualizer-strip")
                        with Horizontal(id="controls-row"):
                            yield Button("|<", id="btn-prev")
                            yield Button("▶‖", id="btn-play", variant="success")
                            yield Button(">|", id="btn-next")
                            yield Button("-", id="btn-vdown")
                            yield Button("+", id="btn-vup")
                        with Horizontal(id="track-actions-row"):
                            yield Button("♡ Like", id="btn-like")
                            yield Button("Radio", id="btn-radio")
                            yield Button("Album", id="btn-album")
                            yield Button("Visual", id="btn-visual")
                        yield Label("Music Service:")
                        provider_options = []
                        for pid in SUPPORTED_PROVIDERS:
                            cap = get_provider_capabilities(pid)
                            if pid in self._clients:
                                provider_options.append((f"● {cap.label}", pid))
                            else:
                                provider_options.append((f"○ {cap.label} (setup)", pid))
                        yield Select[str](
                            options=provider_options,
                            allow_blank=False,
                            value=self._active_provider,
                            id="provider-select",
                        )
                        yield Label("Audio Mode:")
                        yield Select[str](
                            options=[
                                ("Remote Control (Spotify App / Phone)", "remote"),
                                ("Web Speaker (Official DRM Browser Tab)", "web_speaker"),
                            ],
                            allow_blank=False,
                            value="web_speaker" if self._start_web_speaker_on_mount else "remote",
                            id="audio-mode-select",
                        )
                        yield Label("Playback Device:")
                        yield Select[str](
                            options=[("Loading devices...", "__none__")],
                            allow_blank=False,
                            value="__none__",
                            id="device-select",
                        )

                    with Vertical(id="right-col"):
                        with Vertical(id="lyrics-panel", classes="panel"):
                            yield Static("SYNCED LYRICS (LRCLIB)", classes="panel-title")
                            with VerticalScroll(id="lyrics-scroll"):
                                yield Static("Play a track to load synced lyrics...", id="lyrics-content")
                        with Vertical(id="queue-panel", classes="panel"):
                            yield Static("UP NEXT QUEUE", classes="panel-title")
                            with VerticalScroll(id="queue-scroll"):
                                yield Static("Queue is empty.", id="queue-content")

            with TabPane("2 · Library", id="tab-search"):
                with VerticalScroll(id="search-scroll"):
                    with Vertical(classes="panel"):
                        yield Static("SEARCH & LIKED TRACKS (Enter=Play · a=Queue · g=Radio · h=Like)", classes="panel-title")
                        with Horizontal(id="search-bar"):
                            yield Input(placeholder="Search song, artist, or album...", id="search-input")
                            yield Button("Search", id="btn-search", variant="primary")
                            yield Button("Liked", id="btn-load-liked")
                        with Horizontal(id="search-actions"):
                            yield Button("Play", id="btn-play-search", variant="success")
                            yield Button("+ Queue", id="btn-queue-search")
                            yield Button("Radio", id="btn-radio-search")
                            yield Button("+ Playlist", id="btn-add-to-playlist")
                        with Horizontal(classes="inline-row"):
                            yield Input(
                                placeholder="DIY Vibe DJ (e.g. 'lofi coding', 'midnight synth')...",
                                id="vibe-input",
                            )
                            yield Button("Vibe Queue", id="btn-vibe-queue", variant="primary")
                        yield DataTable(id="search-results", cursor_type="row")
                        yield Static("YOUR PLAYLISTS", id="playlists-panel-title", classes="panel-title")
                        with Horizontal(classes="inline-row"):
                            yield Button("Play Playlist", id="btn-play-playlist", variant="success")
                            yield Button("Playlist Radio", id="btn-radio-playlist")
                            yield Button("Reload", id="btn-reload-playlists")
                        yield DataTable(id="playlists-table", cursor_type="row")

            with TabPane("3 · Wrapped", id="tab-stats"):
                with VerticalScroll(id="stats-scroll"):
                    with Vertical(classes="panel"):
                        with Horizontal(id="stats-controls"):
                            yield Button("7d", id="btn-stats-7")
                            yield Button("30d", id="btn-stats-30", variant="primary")
                            yield Button("All", id="btn-stats-all")
                            yield Select[str](
                                options=[("All Services", "all")]
                                + [
                                    (get_provider_capabilities(pid).label, pid)
                                    for pid in SUPPORTED_PROVIDERS
                                ],
                                allow_blank=False,
                                value="all",
                                id="stats-provider-select",
                            )
                            yield Button("Refresh", id="btn-stats-refresh")
                            yield Button("Export HTML", id="btn-stats-export", variant="success")
                        yield Static("Loading local SQLite listening stats...", id="stats-summary")
                        yield Static("", id="stats-services")
                        yield Static("", id="stats-heatmap")
                        with Horizontal(id="stats-tables"):
                            yield DataTable(id="top-tracks-table")
                            yield DataTable(id="top-artists-table")
                        yield Static("RECENTLY LOGGED PLAYS", classes="panel-title")
                        yield DataTable(id="recent-plays-table")

            with TabPane("4 · Flow & Tools", id="tab-flow"):
                with VerticalScroll(id="flow-scroll"):
                    with Vertical(classes="panel"):
                        yield Static("FLOW STATE AUTO-DJ (OPTIONAL POMODORO)", classes="panel-title")
                        yield Static("IDLE · 00:00 · Cycles: 0", id="flow-timer-display")
                        yield Static("Press 'f' anywhere or click below to toggle Flow State.", id="flow-action-log")
                        with Horizontal(classes="inline-row"):
                            yield Button("Toggle (f)", id="btn-flow-toggle", variant="success")
                            yield Button("Focus", id="btn-flow-focus")
                            yield Button("Break", id="btn-flow-break")
                            yield Button("Stop", id="btn-flow-stop", variant="error")
                        with Horizontal(classes="inline-row"):
                            yield Input(
                                value=self.config.flow.focus_playlist,
                                placeholder="Focus playlist name or URI (e.g. Deep Focus Coding)",
                                id="input-focus-pl",
                            )
                            yield Input(
                                value=self.config.flow.break_playlist,
                                placeholder="Break playlist name or URI (e.g. Pomodoro Break Vibes)",
                                id="input-break-pl",
                            )
                            yield Button("Save", id="btn-save-flow", variant="primary")

                    with Vertical(classes="panel"):
                        yield Static("WEEKLY PLAYLIST ARCHIVER & POWER-TOOLS", classes="panel-title")
                        with Horizontal(classes="inline-row"):
                            yield Input(
                                value=self.config.archiver.source_playlist,
                                placeholder="Source playlist (e.g. Discover Weekly)",
                                id="input-arch-src",
                            )
                            yield Input(
                                value=self.config.archiver.archive_playlist,
                                placeholder="Archive target (e.g. Discover Weekly Archive)",
                                id="input-arch-dst",
                            )
                            yield Button("Archive", id="btn-archive-now", variant="success")
                        with Horizontal(classes="inline-row"):
                            yield Button("Dedupe", id="btn-pl-dedupe")
                            yield Button("Sort Date", id="btn-pl-sort-date")
                            yield Button("Sort Artist", id="btn-pl-sort-artist")
                        yield Static("Ready to archive, deduplicate, or sort playlists.", id="archive-status")

                    with Vertical(classes="panel"):
                        yield Static("APPEARANCE, THEME & VISUAL MODE ('t' Theme · 'v' Visual)", classes="panel-title")
                        theme_names = ["spotdeck"] + sorted(
                            k for k in self.available_themes if k != "spotdeck"
                        )
                        with Horizontal(classes="inline-row"):
                            yield Select[str](
                                options=[(name, name) for name in theme_names],
                                allow_blank=False,
                                value=self.theme,
                                id="theme-select",
                            )
                            yield Button("Next Theme (t)", id="btn-next-theme", variant="primary")
                        with Horizontal(classes="inline-row"):
                            yield Select[str](
                                options=[(VISUAL_MODE_LABELS[m], m) for m in VISUAL_MODES],
                                allow_blank=False,
                                value=self._visual_mode,
                                id="visual-mode-select",
                            )
                            yield Button("Cycle Visual (v)", id="btn-cycle-visual")

                    with Vertical(classes="panel"):
                        yield Static("AUDIO OUTPUT MODE (REMOTE vs OFFICIAL WEB SPEAKER)", classes="panel-title")
                        yield Static("", id="speaker-diag")
                        with Horizontal(classes="inline-row"):
                            yield Button("Remote", id="btn-mode-remote")
                            yield Button("Web Speaker", id="btn-web-start", variant="success")
                            yield Button("Stop Web", id="btn-web-stop")
                        with Horizontal(classes="inline-row"):
                            yield Button("Start librespot", id="btn-speaker-start")
                            yield Button("Stop librespot", id="btn-speaker-stop")

        yield Footer()

    async def on_mount(self) -> None:
        self._init_tables()
        self._apply_responsive_layout(self.size.width, self.size.height)
        if self.demo_mode:
            self.db.seed_demo_data_if_empty()
            if not self.config.flow.focus_playlist:
                self.config.flow.focus_playlist = "Deep Focus Coding"
                self.query_one("#input-focus-pl", Input).value = "Deep Focus Coding"
            if not self.config.flow.break_playlist:
                self.config.flow.break_playlist = "Pomodoro Break Vibes"
                self.query_one("#input-break-pl", Input).value = "Pomodoro Break Vibes"

        if self._start_flow_on_mount:
            self.flow.start_focus()
        if self._start_web_speaker_on_mount or self._provider_needs_web_speaker(self._active_provider):
            self._set_audio_mode("web_speaker")
        elif self._start_speaker_on_mount:
            ok, msg = self.librespot.start()
            self._set_status(msg if ok else f"Speaker: {msg}")

        self._apply_provider_ui()
        self._refresh_stats_view()
        self._refresh_flow_view()
        self._refresh_speaker_view()

        # Load playlists and playback independently (separate Spotify rate-limit buckets!)
        await asyncio.gather(
            self._poll_spotify(force_devices=True, force_queue=True),
            self._load_playlists(),
        )

        safe_interval = (
            self.config.poll_interval_seconds
            if self.demo_mode
            else max(8.0, self.config.poll_interval_seconds)
        )
        self._poll_timer = self.set_interval(safe_interval, self._poll_spotify)
        self._clock_timer = self.set_interval(0.5, self._tick_ui_clock)

    async def on_unmount(self) -> None:
        self.tracker.flush()
        for task in (self._extras_task, self._visual_warm_task):
            if task and not task.done():
                task.cancel()
        for timer in (
            self._delayed_refresh_timer,
            self._queue_refresh_timer,
            self._poll_timer,
            self._clock_timer,
        ):
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass
        if self.web_player.is_running:
            self.web_player.stop()
        if self.librespot.is_running:
            self.librespot.stop()
        self.lyrics_provider.close()
        self.art_renderer.close()
        closed: set[int] = set()
        for c in (*self._clients.values(), self.client):
            if id(c) in closed:
                continue
            closed.add(id(c))
            if hasattr(c, "close"):
                try:
                    c.close()
                except Exception:
                    pass

    def on_resize(self, event: events.Resize) -> None:
        self._apply_responsive_layout(event.size.width, event.size.height)

    def _compute_art_size(self, width: int, height: int) -> tuple[int, int]:
        if height < 21:
            return (0, 0)
        if width < 95 or height < 28:
            return (14, 5)
        if width < 114 or height < 36:
            return (20, 8)
        return (26, 10)

    def _apply_responsive_layout(self, width: int, height: int) -> None:
        """Apply responsive CSS classes and scale album art to fit any terminal window."""
        self.screen.set_class(width < 102, "-narrow")
        self.screen.set_class(width < 76, "-ultra-narrow")
        self.screen.set_class(height < 34, "-short")

        try:
            self._render_like_button(width=width)
        except Exception:
            pass

        new_art_size = self._compute_art_size(width, height)
        try:
            art_widget = self.query_one("#album-art", Static)
        except Exception:
            self._art_size = new_art_size
            return
        if new_art_size == (0, 0):
            art_widget.display = False
        else:
            art_widget.display = True
            art_widget.styles.height = new_art_size[1]

        if new_art_size != self._art_size:
            self._art_size = new_art_size
            if new_art_size != (0, 0) and self._playback and self._playback.track:
                t = self._playback.track
                seed = f"{t.id}:{t.album}"
                if self.art_renderer.has_cached_mode(
                    mode=self._visual_mode,
                    track_id=t.id,
                    image_url=t.image_url,
                    fallback_seed=seed,
                    width=new_art_size[0],
                    height_rows=new_art_size[1],
                ):
                    art_widget.update(
                        self.art_renderer.render_mode_frame(
                            mode=self._visual_mode,
                            track_id=t.id,
                            image_url=t.image_url,
                            fallback_seed=seed,
                            frame_idx=self._visual_frame_idx,
                            is_playing=self._playback.is_playing,
                            width=new_art_size[0],
                            height_rows=new_art_size[1],
                        )
                    )
                else:
                    if self._visual_warm_task and not self._visual_warm_task.done():
                        self._visual_warm_task.cancel()
                    self._visual_warm_task = asyncio.create_task(
                        self._warm_visual_mode(t, self._visual_mode)
                    )

    def _init_tables(self) -> None:
        sr = self.query_one("#search-results", DataTable)
        sr.add_columns("Track", "Artist", "Album", "Len")

        pl = self.query_one("#playlists-table", DataTable)
        pl.add_columns("Playlist", "Owner", "Tracks")

        tt = self.query_one("#top-tracks-table", DataTable)
        tt.add_columns("Top Track", "Artist", "Plays", "Mins")

        ta = self.query_one("#top-artists-table", DataTable)
        ta.add_columns("Top Artist", "Plays", "Mins")

        rp = self.query_one("#recent-plays-table", DataTable)
        rp.add_columns("Time", "Service", "Track", "Artist", "Played", "Status", "Device")

    def _provider_needs_web_speaker(self, provider_id: str) -> bool:
        if self.demo_mode:
            return False
        cap = get_provider_capabilities(provider_id)
        if cap.uses_youtube_iframe:
            return True
        if cap.uses_web_speaker_direct_audio:
            sub_cfg = getattr(self.config, provider_id, None)
            backend = getattr(sub_cfg, "audio_backend", "web_speaker")
            return str(backend) == "web_speaker"
        return False

    def _apply_provider_ui(self) -> None:
        """Adapt Cockpit & Library labels, placeholders, and control availability per active service."""
        cap = get_provider_capabilities(self._active_provider)
        try:
            self.query_one("#btn-album", Button).label = cap.album_button_label
            self.query_one("#btn-radio", Button).disabled = not cap.supports_radio_action
            self.query_one("#search-input", Input).placeholder = cap.search_placeholder
            self.query_one("#playlists-panel-title", Static).update(cap.playlists_title)
            self.query_one("#btn-load-liked", Button).label = cap.like_noun
            if cap.is_live_stream:
                self.query_one("#progress-bar", ProgressBar).update(total=100, progress=100)
                self.query_one("#time-label", Static).update(f"[bold {cap.accent_color}]● LIVE[/]")
        except Exception:
            pass

    def _set_status(self, msg: str) -> None:
        mode_tag = "[bold cyan]DEMO[/]" if self.demo_mode else "[bold #1DB954]LIVE[/]"
        cap = get_provider_capabilities(self._active_provider)
        prov_tag = f"[bold {cap.accent_color}]{cap.label.upper()}[/]"
        flow_st = self.flow.status()
        flow_tag = (
            f" · [bold #1DB954]FLOW:{flow_st.phase.value.upper()} {flow_st.formatted_remaining}[/]"
            if flow_st.enabled
            else ""
        )
        self._status_message = f"{mode_tag} · {prov_tag}{flow_tag} · {msg}"
        self.query_one("#status-strip", Static).update(self._status_message)

    def _is_rate_limited(self, bucket: str = "player") -> float:
        fn = getattr(self.client, "bucket_cooldown_remaining", None)
        if callable(fn):
            return float(fn(bucket) or 0.0)
        return float(getattr(self.client, "rate_limit_remaining", 0.0) or 0.0)

    def _web_speaker_controls_available(self) -> bool:
        """True when Official-DRM Web Speaker is connected and can accept 0-quota local SDK commands."""
        if self._active_provider != "spotify" or self.demo_mode or not self.web_player.is_running:
            return False
        st = self.web_player.status()
        return bool(st.ready and st.device_id)

    async def _switch_provider(self, provider: str) -> None:
        target = provider.strip().lower()
        if target == self._active_provider:
            return
        if target not in self._clients:
            try:
                sel = self.query_one("#provider-select", Select)
                with sel.prevent(Select.Changed):
                    sel.value = self._active_provider
            except Exception:
                pass
            cap = get_provider_capabilities(target)
            self._set_status(cap.setup_hint or f"{cap.label} is not configured yet")
            return

        # Pause local audio cleanly if switching away from a local/web-speaker provider
        if self._active_provider != "spotify":
            try:
                await asyncio.to_thread(self.client.pause)
            except Exception:
                pass

        self._active_provider = target
        self.client = self._clients[target]
        self.flow.client = self.client
        self.config.active_provider = target
        if not self.demo_mode:
            try:
                save_config(self.config)
            except OSError:
                pass

        try:
            sel = self.query_one("#provider-select", Select)
            with sel.prevent(Select.Changed):
                sel.value = target
        except Exception:
            pass

        # Clear transient per-provider UI caches
        self._playback = None
        self._devices = []
        self._api_queue = []
        self._queue = []
        self._search_tracks = []
        self._playlists = []
        self._current_lyrics = None
        self._last_track_id = ""
        self._queue_fetched_for_track_id = ""
        self._last_device_signature = None
        self._current_track_liked = False
        self._render_like_button()
        self._render_playback()
        self._render_queue()
        self._render_lyrics(force=True)
        try:
            self.query_one("#search-results", DataTable).clear()
            self.query_one("#playlists-table", DataTable).clear()
        except Exception:
            pass

        if self._provider_needs_web_speaker(target) and not self.web_player.is_running:
            self._set_audio_mode("web_speaker")

        self._apply_provider_ui()
        self._refresh_speaker_view()
        cap = get_provider_capabilities(target)
        self._set_status(f"Switched music service to {cap.label}")
        await asyncio.gather(
            self._poll_spotify(force_devices=True, force_queue=True),
            self._load_playlists(),
        )

    async def action_cycle_provider(self) -> None:
        if self._input_is_focused():
            return
        available = [p for p in SUPPORTED_PROVIDERS if p in self._clients]
        if len(available) < 2:
            return
        idx = available.index(self._active_provider) if self._active_provider in available else 0
        nxt = available[(idx + 1) % len(available)]
        await self._switch_provider(nxt)

    def _apply_local_playback(
        self, state: PlaybackState | None, api_queue: list[Track] | None = None
    ) -> None:
        """Apply a PlaybackState (from Web API or local Web Speaker SDK) to the UI."""
        self._playback = state
        if api_queue is not None:
            self._api_queue = list(api_queue)
            if state and state.track:
                self._queue_fetched_for_track_id = state.track.id
        self._queue = self._resolve_effective_queue(self._api_queue, state)

        committed = self.tracker.process_state(state, provider=self._active_provider)
        if committed is not None:
            self._refresh_stats_view()

        self._render_playback()
        self._render_queue()

        track_changed = bool(
            state and state.track and state.track.id != self._last_track_id
        )
        if track_changed and state and state.track:
            self._last_track_id = state.track.id
            if self._extras_task and not self._extras_task.done():
                self._extras_task.cancel()
            self._extras_task = asyncio.create_task(
                self._load_track_extras(state.track)
            )
            # When track changed via local Web Speaker SDK push, fetch full upcoming
            # queue once (debounced) because SDK track_window.next_tracks only buffers 1-2 items.
            if api_queue is None:
                self._schedule_queue_refresh(0.8)
        elif (
            api_queue is None
            and state
            and state.track
            and not self._api_queue
            and self._queue_fetched_for_track_id != state.track.id
        ):
            self._schedule_queue_refresh(0.8)

    async def _poll_spotify(
        self, *, force_devices: bool = False, force_queue: bool = False
    ) -> None:
        # Strict 429 cooldown check for the 'player' bucket only — never re-arm 429s
        cooldown = self._is_rate_limited("player")
        if cooldown > 0:
            mins = max(1, int(round(cooldown)))
            label = f"{mins // 3600}h {(mins % 3600) // 60:02d}m" if mins >= 3600 else f"{mins}s"
            self._set_status(
                f"Player API cooldown ({label}) — Playlists, Search, Liked & Web Speaker SDK still work"
            )
            return

        if self._poll_in_flight:
            self._poll_pending = True
            return
        self._poll_in_flight = True
        try:
            self._poll_count += 1

            # When Spotify Web Speaker is streaming live SDK state locally, skip periodic Web API polls!
            if (
                self._active_provider == "spotify"
                and not force_devices
                and not force_queue
                and self.web_player.is_running
            ):
                wp_live = self.web_player.status()
                if wp_live.ready and wp_live.playback is not None:
                    return

            # Adaptive idle slowdown: poll half as often when nothing is playing
            if (
                not force_devices
                and not force_queue
                and (self._playback is None or not self._playback.is_playing)
                and self._poll_count % 2 == 0
            ):
                return

            try:
                state = await asyncio.to_thread(self.client.get_playback)
            except SpotifyAPIError as exc:
                if exc.status_code == 429:
                    self._set_status(exc.message)
                else:
                    self._set_status(f"API error: {exc}")
                return
            except Exception as exc:
                self._set_status(f"API error: {exc}")
                return

            track_changed = bool(
                state and state.track and state.track.id != self._last_track_id
            )
            need_devices = (
                force_devices
                or not self._devices
                or self._poll_count % 6 == 1
                or (state is not None and state.device is None)
            )
            need_queue = (
                force_queue
                or track_changed
                or not self._api_queue
                or self._poll_count % 5 == 1
            )

            devices = self._devices
            if need_devices and self._is_rate_limited() <= 0:
                try:
                    devices = await asyncio.to_thread(self.client.get_devices)
                except Exception:
                    pass

            api_queue: list[Track] | None = None
            if need_queue and self._is_rate_limited() <= 0:
                try:
                    api_queue = await asyncio.to_thread(self.client.get_queue)
                except Exception:
                    pass

            self._devices = devices
            self._render_devices()
            self._apply_local_playback(state, api_queue)

            if self._active_provider == "spotify" and self.web_player.is_running:
                wp_st = self.web_player.status()
                self._last_wp_heartbeat = wp_st.last_heartbeat
                self._refresh_speaker_view()
                if wp_st.ready and wp_st.device_id and not self._web_speaker_was_ready:
                    self._web_speaker_was_ready = True
                    if self._is_rate_limited() <= 0:
                        try:
                            await asyncio.to_thread(
                                self.client.transfer_playback, wp_st.device_id, True
                            )
                            self._set_status("Auto-connected to SpotDeck Web Speaker!")
                        except Exception:
                            self._set_status("SpotDeck Web Speaker ready in device list")
                elif not wp_st.ready:
                    self._web_speaker_was_ready = False

            dev_name = state.device.name if (state and state.device) else "No active device"
            self._set_status(f"Device: {dev_name}")
        finally:
            self._poll_in_flight = False
            if self._poll_pending and self._is_rate_limited() <= 0:
                self._poll_pending = False
                self._schedule_delayed_refresh(0.4)
            else:
                self._poll_pending = False

    async def _resolve_target_device_id(self) -> str | None:
        """Pick an active or available Spotify device so first-time Play never fails with 404."""
        if self._playback and self._playback.device and self._playback.device.id:
            return self._playback.device.id

        if self.web_player.is_running:
            wp_st = self.web_player.status()
            if wp_st.ready and wp_st.device_id:
                return wp_st.device_id

        try:
            sel_val = str(self.query_one("#device-select", Select).value)
            if sel_val and sel_val != "__none__":
                return sel_val
        except Exception:
            pass

        if not self._devices:
            try:
                self._devices = await asyncio.to_thread(self.client.get_devices)
                self._render_devices()
            except Exception:
                return None

        active = next((d.id for d in self._devices if d.is_active and d.id), None)
        if active:
            return active
        return self._devices[0].id if self._devices else None

    async def _play_with_device_fallback(
        self,
        *,
        context_uri: str | None = None,
        uris: list[str] | None = None,
    ) -> None:
        """Start playback, automatically targeting an available device if none is active yet."""
        target_id = await self._resolve_target_device_id()
        try:
            await asyncio.to_thread(self.client.play, context_uri, uris, target_id)
        except SpotifyAPIError as exc:
            if exc.status_code == 404:
                # Refresh devices once and retry with the first discovered device
                self._devices = await asyncio.to_thread(self.client.get_devices)
                self._render_devices()
                retry_id = self._devices[0].id if self._devices else None
                if retry_id and retry_id != target_id:
                    await asyncio.to_thread(self.client.play, context_uri, uris, retry_id)
                    return
                raise SpotifyAPIError(
                    404,
                    "No active Spotify device found. Open Spotify or click 'Activate Audio' in the Web Speaker tab.",
                ) from exc
            raise

    def _resolve_effective_queue(
        self, api_queue: list[Track], state: PlaybackState | None
    ) -> list[Track]:
        """Combine Web Playback SDK live next_tracks with Spotify Web API /me/player/queue."""
        current_id = state.track.id if (state and state.track) else ""
        repeat_one = bool(state and state.repeat_state == "track")
        cleaned_api: list[Track] = list(api_queue)
        if cleaned_api and current_id and not repeat_one:
            # Drop stale already-played prefix if playback advanced ahead of cached API queue
            for idx, track in enumerate(cleaned_api[:4]):
                if track.id == current_id:
                    cleaned_api = cleaned_api[idx + 1 :]
                    break

        if self._active_provider == "spotify" and self.web_player.is_running:
            wp_st = self.web_player.status()
            active_is_web = bool(
                state
                and state.device
                and wp_st.device_id
                and (
                    state.device.id == wp_st.device_id
                    or state.device.name == wp_st.device_name
                )
            )
            if wp_st.next_tracks and (active_is_web or not cleaned_api):
                merged: list[Track] = []
                seen_ids: set[str] = {current_id} if (current_id and not repeat_one) else set()
                for track in wp_st.next_tracks:
                    key = track.id or track.uri or track.name
                    if key not in seen_ids:
                        seen_ids.add(key)
                        merged.append(track)
                # Append deeper lookahead from Web API /me/player/queue
                for track in cleaned_api:
                    key = track.id or track.uri or track.name
                    if key not in seen_ids:
                        seen_ids.add(key)
                        merged.append(track)
                return merged

        return cleaned_api

    def _schedule_queue_refresh(self, delay_seconds: float = 0.8) -> None:
        """Debounced single-endpoint `/me/player/queue` refresh (keeps Web Speaker lookahead full)."""
        if self._is_rate_limited("player") > 0:
            return
        if self._queue_refresh_timer is not None:
            try:
                self._queue_refresh_timer.stop()
            except Exception:
                pass
        self._queue_refresh_timer = self.set_timer(
            delay_seconds,
            lambda: asyncio.create_task(self._refresh_queue_only()),
        )

    async def _refresh_queue_only(self) -> None:
        if self._queue_refresh_in_flight or self._is_rate_limited("player") > 0:
            return
        self._queue_refresh_in_flight = True
        try:
            fresh = await asyncio.to_thread(self.client.get_queue)
            self._api_queue = list(fresh)
            if self._playback and self._playback.track:
                self._queue_fetched_for_track_id = self._playback.track.id
            self._queue = self._resolve_effective_queue(self._api_queue, self._playback)
            self._render_queue()
        except Exception:
            pass
        finally:
            self._queue_refresh_in_flight = False

    def _schedule_delayed_refresh(self, delay_seconds: float = 0.7) -> None:
        if self._is_rate_limited() > 0:
            return
        if self._delayed_refresh_timer is not None:
            try:
                self._delayed_refresh_timer.stop()
            except Exception:
                pass
        self._delayed_refresh_timer = self.set_timer(
            delay_seconds,
            lambda: asyncio.create_task(self._poll_spotify(force_queue=True)),
        )

    async def _load_track_extras(self, track: Track) -> None:
        """Load album art, liked status, and LRCLIB lyrics concurrently without blocking UI."""
        self._visual_frame_idx = 0
        self._last_rendered_lyric_key = None
        self.query_one("#lyrics-content", Static).update("Fetching synced lyrics...")

        async def _fetch_art() -> Text:
            aw, ah = self._art_size
            if aw <= 0 or ah <= 0:
                return Text("")
            return await asyncio.to_thread(
                self.art_renderer.render_mode_frame,
                mode=self._visual_mode,
                track_id=track.id,
                image_url=track.image_url,
                fallback_seed=f"{track.id}:{track.album}",
                frame_idx=0,
                is_playing=bool(self._playback and self._playback.is_playing),
                width=aw,
                height_rows=ah,
            )

        async def _fetch_liked() -> bool:
            try:
                saved = await asyncio.to_thread(self.client.check_saved_tracks, [track.id])
                return bool(saved and saved[0])
            except Exception:
                return False

        async def _fetch_lyrics() -> LyricsResult:
            cap = get_provider_capabilities(self._active_provider)
            if not cap.supports_lyrics:
                return LyricsResult(
                    track_id=track.id,
                    plain="Live broadcast stream — synced lyrics are not applicable.",
                )
            return await asyncio.to_thread(self.lyrics_provider.get_lyrics, track)

        art_text, liked, lyrics = await asyncio.gather(
            _fetch_art(), _fetch_liked(), _fetch_lyrics()
        )
        # Guard against stale responses if the user already skipped to another track
        if self._last_track_id != track.id:
            return

        self.query_one("#album-art", Static).update(art_text)
        self._current_track_liked = liked
        self._render_like_button()
        self._current_lyrics = lyrics
        self._render_lyrics(force=True)

    def _render_like_button(self, width: int | None = None) -> None:
        btn = self.query_one("#btn-like", Button)
        w = self.size.width if width is None else width
        compact = w < 102
        if self._current_track_liked:
            btn.label = "♥" if compact else "♥ Liked"
            btn.variant = "success"
        else:
            btn.label = "♡" if compact else "♡ Like"
            btn.variant = "default"

    def _tick_ui_clock(self) -> None:
        if not self.is_running:
            return
        try:
            on_cockpit = self.query_one("#main-tabs", TabbedContent).active == "tab-cockpit"
        except Exception:
            return
        if on_cockpit and self._playback and self._playback.track:
            t = self._playback.track
            cap = get_provider_capabilities(self._active_provider)
            pos = self._playback.estimated_progress_ms
            try:
                if cap.is_live_stream:
                    self.query_one("#progress-bar", ProgressBar).update(total=100, progress=100)
                    time_str = f"[bold {cap.accent_color}]● LIVE[/]"
                else:
                    dur = max(1, t.duration_ms)
                    bar = self.query_one("#progress-bar", ProgressBar)
                    bar.update(total=dur, progress=min(pos, dur))
                    time_str = f"{_fmt_ms(pos)} / {_fmt_ms(dur)}"
                if time_str != self._last_rendered_time_str:
                    self._last_rendered_time_str = time_str
                    self.query_one("#time-label", Static).update(time_str)
                self.query_one("#visualizer-strip", Static).update(
                    _render_visualizer(t.id, pos, self._playback.is_playing)
                )
                if self._visual_mode != "art" and self._art_size != (0, 0):
                    aw, ah = self._art_size
                    if self._playback.is_playing:
                        self._visual_frame_idx = (self._visual_frame_idx + 1) % 10_000
                    seed = f"{t.id}:{t.album}"
                    if self.art_renderer.has_cached_mode(
                        mode=self._visual_mode,
                        track_id=t.id,
                        image_url=t.image_url,
                        fallback_seed=seed,
                        width=aw,
                        height_rows=ah,
                    ):
                        frame_text = self.art_renderer.render_mode_frame(
                            mode=self._visual_mode,
                            track_id=t.id,
                            image_url=t.image_url,
                            fallback_seed=seed,
                            frame_idx=self._visual_frame_idx,
                            is_playing=self._playback.is_playing,
                            width=aw,
                            height_rows=ah,
                        )
                        self.query_one("#album-art", Static).update(frame_text)
                    elif not self._visual_warm_task or self._visual_warm_task.done():
                        self._visual_warm_task = asyncio.create_task(
                            self._warm_visual_mode(t, self._visual_mode)
                        )
            except NoMatches:
                return
            if self._current_lyrics and self._current_lyrics.has_synced:
                self._render_lyrics()

        flow_st, transitioned = self.flow.tick()
        if flow_st.enabled or transitioned:
            self._refresh_flow_view()
            if transitioned:
                self._refresh_stats_view()
                self._set_status(flow_st.last_action)

        # Update live cooldown countdown only when nothing else is active
        cooldown = self._is_rate_limited("player")
        if cooldown > 0 and not self._web_speaker_controls_available():
            mins = max(1, int(round(cooldown)))
            label = f"{mins // 3600}h {(mins % 3600) // 60:02d}m" if mins >= 3600 else f"{mins}s"
            self._set_status(
                f"Player API cooldown ({label}) — Playlists, Search, Liked & Web Speaker SDK still work"
            )

        # React locally when Web Speaker pushes state/queue from the browser (0 Web API calls!)
        if self._active_provider == "spotify" and self.web_player.is_running:
            wp_st = self.web_player.status()
            if wp_st.last_heartbeat > self._last_wp_heartbeat:
                self._last_wp_heartbeat = wp_st.last_heartbeat
                if wp_st.ready and wp_st.device_id:
                    if not any(d.id == wp_st.device_id for d in self._devices):
                        self._devices = [
                            Device(
                                id=wp_st.device_id,
                                name=wp_st.device_name,
                                type="Computer",
                                is_active=True,
                                volume_percent=wp_st.volume_percent,
                            ),
                            *self._devices,
                        ]
                        self._render_devices()
                if wp_st.playback is not None:
                    self._apply_local_playback(wp_st.playback)
                else:
                    self._queue = self._resolve_effective_queue(self._api_queue, self._playback)
                    self._render_queue()
                self._refresh_speaker_view()
        elif isinstance(self.client, (AudiusClient, DirectAudioClientBase)):
            wp_aud = self.web_player.audio_status() if self.web_player.is_running else None
            if (
                (wp_aud and (wp_aud.last_heartbeat > self._last_audio_wp_heartbeat or wp_aud.ended))
                or self.client.audio_backend == "mpv"
            ):
                if wp_aud:
                    self._last_audio_wp_heartbeat = wp_aud.last_heartbeat
                    if wp_aud.error:
                        self._set_status(f"Audio: {wp_aud.error}")
                st_local = self.client.get_playback()
                if st_local is not None:
                    self._apply_local_playback(st_local, self.client.get_queue())
        elif isinstance(self.client, YouTubeClient):
            wp_yt = self.web_player.youtube_status() if self.web_player.is_running else None
            if wp_yt and (wp_yt.last_heartbeat > self._last_yt_wp_heartbeat or wp_yt.ended):
                self._last_yt_wp_heartbeat = wp_yt.last_heartbeat
                if wp_yt.error:
                    self._set_status(f"YouTube: {wp_yt.error}")
                yt_state = self.client.get_playback()
                if yt_state is not None:
                    self._apply_local_playback(yt_state, self.client.get_queue())

    async def _warm_visual_mode(self, track: Track, mode: str) -> None:
        aw, ah = self._art_size
        if aw <= 0 or ah <= 0:
            return
        frame = await asyncio.to_thread(
            self.art_renderer.render_mode_frame,
            mode=mode,
            track_id=track.id,
            image_url=track.image_url,
            fallback_seed=f"{track.id}:{track.album}",
            frame_idx=0,
            is_playing=bool(self._playback and self._playback.is_playing),
            width=aw,
            height_rows=ah,
        )
        if self._visual_mode == mode and self._last_track_id == track.id:
            self.query_one("#album-art", Static).update(frame)

    def _render_playback(self) -> None:
        state = self._playback
        cap = get_provider_capabilities(self._active_provider)
        if not state or not state.track:
            self.query_one("#track-title", Static).update("Nothing playing right now")
            self.query_one("#track-artist", Static).update(cap.empty_playback_hint)
            self.query_one("#track-album", Static).update("")
            return

        t = state.track
        play_icon = "▶" if state.is_playing else "⏸"
        vol = state.device.volume_percent if (state.device and state.device.volume_percent is not None) else "?"
        badges: list[str] = [f"Vol {vol}%"]
        if cap.is_live_stream:
            badges.append("LIVE")
        if state.shuffle_state and cap.supports_shuffle:
            badges.append("SHUF")
        if state.repeat_state == "context" and cap.supports_repeat:
            badges.append("REP:ALL")
        elif state.repeat_state == "track" and cap.supports_repeat:
            badges.append("REP:1")
        self.query_one("#track-title", Static).update(f"{play_icon}  {t.name}")
        self.query_one("#track-artist", Static).update(t.artist_display)
        self.query_one("#track-album", Static).update(f"{t.album} · {' · '.join(badges)}")

        pos = state.estimated_progress_ms
        if cap.is_live_stream:
            self.query_one("#progress-bar", ProgressBar).update(total=100, progress=100)
            self.query_one("#time-label", Static).update(f"[bold {cap.accent_color}]● LIVE[/]")
        else:
            dur = max(1, t.duration_ms)
            self.query_one("#progress-bar", ProgressBar).update(total=dur, progress=min(pos, dur))
            self.query_one("#time-label", Static).update(f"{_fmt_ms(pos)} / {_fmt_ms(dur)}")
        self.query_one("#visualizer-strip", Static).update(
            _render_visualizer(t.id, pos, state.is_playing)
        )

    def _render_devices(self) -> None:
        select = self.query_one("#device-select", Select)
        if not self._devices:
            options = [("No Spotify devices open", "__none__")]
            active_val = "__none__"
        else:
            options = [
                (f"{'● ' if d.is_active else '○ '}{d.name} ({d.type})", d.id)
                for d in self._devices
            ]
            active = next((d.id for d in self._devices if d.is_active), self._devices[0].id)
            active_val = active

        signature = (tuple(options), active_val)
        if signature == self._last_device_signature:
            return
        self._last_device_signature = signature

        with select.prevent(Select.Changed):
            select.set_options(options)
            select.value = active_val

    def _render_queue(self) -> None:
        widget = self.query_one("#queue-content", Static)
        if not self._queue:
            widget.update("[dim]Queue is empty. Search tracks in tab 2 to add songs![/]")
            return
        text = Text()
        for idx, track in enumerate(self._queue[:20], start=1):
            if idx > 1:
                text.append("\n")
            text.append(f"{idx}. ", style="bold #1DB954")
            text.append(track.name)
            text.append(
                f" — {track.artist_display} ({_fmt_ms(track.duration_ms)})",
                style="dim",
            )
        widget.update(text)

    def _render_lyrics(self, *, force: bool = False) -> None:
        widget = self.query_one("#lyrics-content", Static)
        lyr = self._current_lyrics
        if lyr is None:
            key = ("", -2, "none")
            if force or key != self._last_rendered_lyric_key:
                self._last_rendered_lyric_key = key
                widget.update("[dim]No track loaded.[/]")
            return
        if lyr.instrumental:
            key = (lyr.track_id, -2, "inst")
            if force or key != self._last_rendered_lyric_key:
                self._last_rendered_lyric_key = key
                widget.update("[italic #1DB954]♪ Instrumental track ♪[/]")
            return
        if lyr.has_synced:
            pos = self._playback.estimated_progress_ms if self._playback else 0
            active = lyr.active_index(pos)
            key = (lyr.track_id, active, "synced")
            if not force and key == self._last_rendered_lyric_key:
                return
            self._last_rendered_lyric_key = key
            text = Text()
            start = max(0, active - 4)
            end = min(len(lyr.synced), start + 14)
            for idx in range(start, end):
                line = lyr.synced[idx]
                content = line.text or "♪"
                if idx == active:
                    text.append(f"▸ {content}\n", style="bold #1DB954")
                elif idx < active:
                    text.append(f"  {content}\n", style="dim #6e7681")
                else:
                    text.append(f"  {content}\n", style="#c9d1d9")
            widget.update(text)
            return
        if lyr.plain:
            key = (lyr.track_id, -2, "plain")
            if force or key != self._last_rendered_lyric_key:
                self._last_rendered_lyric_key = key
                widget.update(lyr.plain)
            return
        key = (lyr.track_id, -2, "missing")
        if force or key != self._last_rendered_lyric_key:
            self._last_rendered_lyric_key = key
            widget.update("[dim]No lyrics found on LRCLIB for this track.[/]")

    async def _load_playlists(self) -> None:
        try:
            self._playlists = await asyncio.to_thread(self.client.get_user_playlists, 50)
        except Exception as exc:
            self._set_status(f"Failed loading playlists: {exc}")
            return
        table = self.query_one("#playlists-table", DataTable)
        table.clear()
        for pl in self._playlists:
            table.add_row(pl.name, pl.owner, str(pl.total_tracks), key=pl.id)

    async def _run_search(self) -> None:
        query = self.query_one("#search-input", Input).value.strip()
        if not query:
            return
        try:
            self._search_tracks = await asyncio.to_thread(self.client.search_tracks, query, 10)
        except Exception as exc:
            self._set_status(f"Search error: {exc}")
            return
        table = self.query_one("#search-results", DataTable)
        table.clear()
        for t in self._search_tracks:
            table.add_row(t.name, t.artist_display, t.album, _fmt_ms(t.duration_ms), key=t.id)
        self._set_status(f"Found {len(self._search_tracks)} tracks for '{query}'")

    def _refresh_stats_view(self) -> None:
        prov_filter = None if self._stats_provider == "all" else self._stats_provider
        stats = self.db.get_stats(days=self._stats_days, provider=prov_filter)
        window = f"Last {self._stats_days} days" if self._stats_days else "All Time"
        scope_label = (
            f"{window} · {get_provider_capabilities(prov_filter).label}"
            if prov_filter
            else f"{window} · All Services"
        )
        summary = (
            f"[bold #1DB954]{scope_label}[/]  ·  "
            f"Plays: [bold]{stats.total_plays}[/] ({stats.completed_plays} full, {stats.skipped_plays} skipped / {stats.skip_rate_pct}%)  ·  "
            f"Listened: [bold]{stats.total_minutes} min[/]  ·  "
            f"Unique: [bold]{stats.unique_tracks}[/] tracks / [bold]{stats.unique_artists}[/] artists  ·  "
            f"Streak: [bold]{stats.current_streak_days}d[/] (best {stats.longest_streak_days}d)  ·  "
            f"Flow Focus: [bold]{stats.flow_focus_sessions}[/] ({stats.flow_focus_minutes}m)"
        )
        self.query_one("#stats-summary", Static).update(summary)
        if stats.provider_breakdown:
            parts = []
            for p_id, p_plays, p_mins in stats.provider_breakdown:
                pcap = get_provider_capabilities(p_id)
                parts.append(f"[bold {pcap.accent_color}]{pcap.label}[/] {p_plays} ({p_mins:.1f}m)")
            self.query_one("#stats-services", Static).update("Services: " + "  ·  ".join(parts))
        else:
            self.query_one("#stats-services", Static).update("")
        self.query_one("#stats-heatmap", Static).update(
            _render_hourly_heatmap(stats.hourly_counts)
        )

        tt = self.query_one("#top-tracks-table", DataTable)
        tt.clear()
        for name, artist, plays, mins in stats.top_tracks:
            tt.add_row(name, artist, str(plays), f"{mins:.1f}")

        ta = self.query_one("#top-artists-table", DataTable)
        ta.clear()
        for artist, plays, mins in stats.top_artists:
            ta.add_row(artist, str(plays), f"{mins:.1f}")

        rp = self.query_one("#recent-plays-table", DataTable)
        rp.clear()
        for row in stats.recent_plays:
            when = datetime.fromtimestamp(float(row["started_at"])).strftime("%m-%d %H:%M")
            status = "Skipped" if row["skipped"] else "Played"
            prov = get_provider_capabilities(str(row.get("provider") or "spotify")).label
            rp.add_row(
                when,
                prov,
                str(row["track_name"]),
                str(row["artist_name"]),
                _fmt_ms(int(row["played_ms"])),
                status,
                str(row["device_name"] or "—"),
            )

    def _refresh_flow_view(self) -> None:
        st = self.flow.status()
        phase_label = st.phase.value.replace("_", " ").upper()
        badge = "[bold #1DB954]● ON[/]" if st.enabled else "[dim]○ OFF[/]"
        self.query_one("#flow-timer-display", Static).update(
            f"{badge}  ·  {phase_label}  ·  {st.formatted_remaining}  ·  Completed Focus Cycles: {st.completed_focus_cycles}"
        )
        self.query_one("#flow-action-log", Static).update(f"Status: {st.last_action}")

    def _set_audio_mode(self, mode: str) -> None:
        if mode == self._audio_mode and (
            mode != "web_speaker" or self.web_player.is_running
        ):
            return

        if mode == "web_speaker":
            self._audio_mode = "web_speaker"
            _, msg = self.web_player.start(open_browser=self._open_web_speaker_browser)
            self._set_status(f"Web Speaker: {msg}")
        else:
            self._audio_mode = "remote"
            self._web_speaker_was_ready = False
            if self.web_player.is_running:
                self.web_player.stop()
            self._set_status("Remote Control mode (pick any open Spotify device)")

        select = self.query_one("#audio-mode-select", Select)
        with select.prevent(Select.Changed):
            select.value = self._audio_mode
        self._refresh_speaker_view()

    def _refresh_speaker_view(self) -> None:
        wp = self.web_player.status()
        diag = self.librespot.diagnose()
        mode_label = (
            "[bold #1DB954]Web Speaker (Official DRM)[/]"
            if self._audio_mode == "web_speaker"
            else "[bold cyan]Remote Control (Windows/Web/Phone Spotify App)[/]"
        )
        wp_state = (
            f"[bold #1DB954]READY[/] ({wp.url} · device {wp.device_id[:8]}…)"
            if wp.ready and wp.device_id
            else (f"[yellow]LISTENING[/] ({wp.url} — click 'Activate Audio' in browser)" if wp.running else "Stopped")
        )
        ls_state = (
            f"Running ({self.config.librespot.device_name})"
            if diag.running
            else ("Installed (note: some accounts get Spotify DRM code 1)" if diag.binary_path else "Not installed")
        )
        ready_labels = [
            f"[bold {get_provider_capabilities(p).accent_color}]{get_provider_capabilities(p).label}[/]"
            for p in SUPPORTED_PROVIDERS
            if p in self._clients
        ]
        cap = get_provider_capabilities(self._active_provider)
        lines = [
            f"Active Service: [bold {cap.accent_color}]{cap.label}[/]  ·  Audio Mode: {mode_label}",
            f"Connected Services ({len(ready_labels)}): {' · '.join(ready_labels)}",
            f"Web Speaker (Spotify DRM + Direct Audio + YouTube IFrame): {wp_state}",
            f"Advanced go-librespot: {ls_state}",
        ]
        self.query_one("#speaker-diag", Static).update("\n".join(lines))

    # --- Actions & Event Handlers ---

    def _input_is_focused(self) -> bool:
        return isinstance(self.focused, Input)

    async def action_toggle_play(self) -> None:
        if self._input_is_focused():
            return
        if self._web_speaker_controls_available():
            if self._playback is not None:
                cmd = "pause" if self._playback.is_playing else "resume"
            else:
                cmd = "toggle_play"
            if self.web_player.enqueue_command(cmd):
                if self._playback is not None:
                    self._playback.progress_ms = self._playback.estimated_progress_ms
                    self._playback.is_playing = cmd != "pause"
                    self._playback.fetched_at = time.time()
                    self._render_playback()
                label = "Paused" if cmd == "pause" else ("Resumed" if cmd == "resume" else "Toggled playback")
                self._set_status(f"{label} (Web Speaker SDK · 0 API quota)")
                return
        try:
            if self._playback and self._playback.is_playing:
                await asyncio.to_thread(self.client.pause)
                self._playback.progress_ms = self._playback.estimated_progress_ms
                self._playback.is_playing = False
                self._playback.fetched_at = time.time()
                self._render_playback()
            else:
                await self._play_with_device_fallback()
                if self._playback is not None:
                    self._playback.is_playing = True
                    self._playback.fetched_at = time.time()
                    self._render_playback()
            await self._post_action_sync(force_queue=False)
        except Exception as exc:
            self._set_status(f"Playback toggle failed: {exc}")

    async def _post_action_sync(self, *, force_queue: bool = False) -> None:
        """Avoid double-polling Spotify Web API after user playback actions."""
        if self.demo_mode or self._active_provider != "spotify":
            await self._poll_spotify(force_queue=force_queue)
        elif self.web_player.is_running and self.web_player.status().ready:
            if force_queue:
                self._schedule_queue_refresh(0.8)
        else:
            self._schedule_delayed_refresh(0.6)

    async def action_next_track(self) -> None:
        if self._input_is_focused():
            return
        if self._web_speaker_controls_available():
            if self.web_player.enqueue_command("next"):
                self._set_status("Next track (Web Speaker SDK · 0 API quota)")
                return
        try:
            await asyncio.to_thread(self.client.next_track)
            await self._post_action_sync(force_queue=True)
        except Exception as exc:
            self._set_status(f"Next track failed: {exc}")

    async def action_prev_track(self) -> None:
        if self._input_is_focused():
            return
        if self._web_speaker_controls_available():
            if self.web_player.enqueue_command("previous"):
                self._set_status("Previous track (Web Speaker SDK · 0 API quota)")
                return
        try:
            await asyncio.to_thread(self.client.previous_track)
            await self._post_action_sync(force_queue=True)
        except Exception as exc:
            self._set_status(f"Previous track failed: {exc}")

    async def action_vol_up(self) -> None:
        if self._input_is_focused():
            return
        cur = (
            self._playback.device.volume_percent
            if (self._playback and self._playback.device and self._playback.device.volume_percent is not None)
            else 50
        )
        nxt = min(100, cur + 5)
        if self._web_speaker_controls_available():
            if self.web_player.enqueue_command("volume", nxt):
                if self._playback and self._playback.device:
                    self._playback.device.volume_percent = nxt
                    self._render_playback()
                self._set_status(f"Volume {nxt}% (Web Speaker SDK)")
                return
        try:
            await asyncio.to_thread(self.client.set_volume, nxt)
            await self._poll_spotify()
        except Exception as exc:
            self._set_status(f"Volume change failed: {exc}")

    async def action_vol_down(self) -> None:
        if self._input_is_focused():
            return
        cur = (
            self._playback.device.volume_percent
            if (self._playback and self._playback.device and self._playback.device.volume_percent is not None)
            else 50
        )
        nxt = max(0, cur - 5)
        if self._web_speaker_controls_available():
            if self.web_player.enqueue_command("volume", nxt):
                if self._playback and self._playback.device:
                    self._playback.device.volume_percent = nxt
                    self._render_playback()
                self._set_status(f"Volume {nxt}% (Web Speaker SDK)")
                return
        try:
            await asyncio.to_thread(self.client.set_volume, nxt)
            await self._poll_spotify()
        except Exception as exc:
            self._set_status(f"Volume change failed: {exc}")

    async def action_toggle_flow(self) -> None:
        if self._input_is_focused():
            return
        st = await asyncio.to_thread(self.flow.toggle)
        self._refresh_flow_view()
        self._set_status(st.last_action)
        await self._poll_spotify()

    def _apply_theme(self, theme_name: str, persist: bool = True) -> None:
        if theme_name not in self.available_themes:
            return
        self.theme = theme_name
        self.config.theme = theme_name
        if persist and not self.demo_mode:
            try:
                save_config(self.config)
            except OSError:
                pass
        try:
            select = self.query_one("#theme-select", Select)
            with select.prevent(Select.Changed):
                select.value = theme_name
        except Exception:
            pass
        self._set_status(f"Theme: {theme_name}")

    def action_cycle_theme(self) -> None:
        if self._input_is_focused():
            return
        ordered = ["spotdeck"] + sorted(
            k for k in self.available_themes if k != "spotdeck"
        )
        cur = self.theme if self.theme in ordered else "spotdeck"
        nxt = ordered[(ordered.index(cur) + 1) % len(ordered)]
        self._apply_theme(nxt, persist=True)

    def _apply_visual_mode(self, mode: str, persist: bool = True) -> None:
        if mode not in VISUAL_MODES:
            return
        self._visual_mode = mode
        self._visual_frame_idx = 0
        self.config.visual_mode = mode
        if persist and not self.demo_mode:
            try:
                save_config(self.config)
            except OSError:
                pass
        try:
            select = self.query_one("#visual-mode-select", Select)
            with select.prevent(Select.Changed):
                select.value = mode
        except Exception:
            pass
        if self._playback and self._playback.track and self._art_size != (0, 0):
            aw, ah = self._art_size
            t = self._playback.track
            seed = f"{t.id}:{t.album}"
            if self.art_renderer.has_cached_mode(
                mode=self._visual_mode,
                track_id=t.id,
                image_url=t.image_url,
                fallback_seed=seed,
                width=aw,
                height_rows=ah,
            ):
                frame = self.art_renderer.render_mode_frame(
                    mode=self._visual_mode,
                    track_id=t.id,
                    image_url=t.image_url,
                    fallback_seed=seed,
                    frame_idx=0,
                    is_playing=self._playback.is_playing,
                    width=aw,
                    height_rows=ah,
                )
                self.query_one("#album-art", Static).update(frame)
            else:
                if self._visual_warm_task and not self._visual_warm_task.done():
                    self._visual_warm_task.cancel()
                self._visual_warm_task = asyncio.create_task(
                    self._warm_visual_mode(t, self._visual_mode)
                )
        self._set_status(f"Visual Mode: {VISUAL_MODE_LABELS.get(mode, mode)}")

    def action_cycle_visual_mode(self) -> None:
        if self._input_is_focused():
            return
        idx = VISUAL_MODES.index(self._visual_mode) if self._visual_mode in VISUAL_MODES else 0
        nxt = VISUAL_MODES[(idx + 1) % len(VISUAL_MODES)]
        self._apply_visual_mode(nxt, persist=True)

    async def action_go_to_radio(self) -> None:
        if self._input_is_focused():
            return
        active_tab = self.query_one("#main-tabs", TabbedContent).active
        if active_tab == "tab-search" and self._search_tracks:
            await self._start_radio_for_selected_search()
            return
        if not self._playback or not self._playback.track:
            self._set_status("Play a track first to start Radio")
            return
        await self._run_radio(track=self._playback.track)

    async def _run_radio(
        self, *, track: Track | None = None, playlist: Playlist | None = None
    ) -> None:
        label = track.name if track else (playlist.name if playlist else "Radio")
        self._set_status(f"Starting Radio for '{label}'...")
        target_device = await self._resolve_target_device_id()
        try:
            res = await asyncio.to_thread(
                start_radio,
                self.client,
                track=track,
                playlist=playlist,
                count=8,
                device_id=target_device,
                use_external=not self.demo_mode,
                vibe_cfg=self.config.vibe,
            )
            if res.mode == "spotify-station":
                self._set_status(f"Spotify Radio started for {res.seed_label}")
            else:
                self._set_status(
                    f"Radio ({res.mode}): queued {res.queued_count} tracks from {res.seed_label}"
                )
            await self._poll_spotify()
            self._schedule_delayed_refresh(0.8)
        except Exception as exc:
            self._set_status(f"Radio failed: {exc}")

    async def action_toggle_like(self) -> None:
        if self._input_is_focused():
            return
        active_tab = self.query_one("#main-tabs", TabbedContent).active
        if active_tab == "tab-search" and self._search_tracks:
            table = self.query_one("#search-results", DataTable)
            if table.cursor_row is not None and 0 <= table.cursor_row < len(self._search_tracks):
                await self._toggle_like_track(self._search_tracks[table.cursor_row], is_current=False)
                return
        if not self._playback or not self._playback.track:
            return
        await self._toggle_like_track(self._playback.track, is_current=True)

    async def _toggle_like_track(self, track: Track, *, is_current: bool) -> None:
        if not track.id:
            self._set_status("Local or unavailable track cannot be saved to Liked Songs")
            return
        try:
            if is_current:
                currently_liked = self._current_track_liked
            else:
                saved = await asyncio.to_thread(self.client.check_saved_tracks, [track.id])
                currently_liked = bool(saved and saved[0])

            if currently_liked:
                await asyncio.to_thread(self.client.remove_saved_tracks, [track.id])
                new_state = False
                self._set_status(f"Removed '{track.name}' from Liked Songs")
            else:
                await asyncio.to_thread(self.client.save_tracks, [track.id])
                new_state = True
                self._set_status(f"Saved ♥ '{track.name}' to Liked Songs")

            if self._playback and self._playback.track and self._playback.track.id == track.id:
                self._current_track_liked = new_state
                self._render_like_button()
        except SpotifyAPIError as exc:
            if exc.status_code == 403 and "scope" in exc.message.lower():
                self._set_status("Re-run `spotdeck auth` once to grant Like/Unlike permission")
            elif exc.status_code == 403:
                self._set_status(
                    f"Like forbidden ({exc.message}) — re-run `spotdeck auth` if scope is missing"
                )
            else:
                self._set_status(f"Like failed: {exc}")
        except Exception as exc:
            self._set_status(f"Like failed: {exc}")

    async def action_go_to_album(self) -> None:
        if self._input_is_focused():
            return
        track = self._playback.track if self._playback else None
        if not track:
            self._set_status("No active track to open album")
            return
        if not track.album_id:
            self._set_status(f"Album '{track.album}' ID unavailable")
            return
        try:
            tracks = await asyncio.to_thread(self.client.get_album_tracks, track.album_id)
            self._search_tracks = tracks
            table = self.query_one("#search-results", DataTable)
            table.clear()
            for t in tracks:
                table.add_row(t.name, t.artist_display, t.album, _fmt_ms(t.duration_ms), key=t.id)
            self.query_one("#main-tabs", TabbedContent).active = "tab-search"
            self._set_status(f"Album: '{track.album}' ({len(tracks)} tracks)")
        except Exception as exc:
            self._set_status(f"Go to Album failed: {exc}")

    def action_copy_track_link(self) -> None:
        if self._input_is_focused():
            return
        track = self._playback.track if self._playback else None
        if not track or not track.share_url:
            self._set_status("No Spotify link to copy")
            return
        copied = copy_to_clipboard(track.share_url)
        prefix = "Copied to clipboard:" if copied else "Share URL:"
        self._set_status(f"{prefix} {track.share_url}")

    async def _load_liked_songs(self) -> None:
        try:
            tracks = await asyncio.to_thread(self.client.get_saved_tracks, 30)
        except Exception as exc:
            self._set_status(f"Could not load Liked Songs: {exc}")
            return
        self._search_tracks = tracks
        table = self.query_one("#search-results", DataTable)
        table.clear()
        for t in tracks:
            table.add_row(t.name, t.artist_display, t.album, _fmt_ms(t.duration_ms), key=t.id)
        self._set_status(f"Loaded {len(tracks)} Liked Songs")

    async def _start_radio_for_selected_search(self) -> None:
        table = self.query_one("#search-results", DataTable)
        if not self._search_tracks or table.cursor_row is None:
            return
        idx = table.cursor_row
        if 0 <= idx < len(self._search_tracks):
            await self._run_radio(track=self._search_tracks[idx])

    async def _start_radio_for_selected_playlist(self) -> None:
        table = self.query_one("#playlists-table", DataTable)
        if not self._playlists or table.cursor_row is None:
            return
        idx = table.cursor_row
        if 0 <= idx < len(self._playlists):
            await self._run_radio(playlist=self._playlists[idx])

    async def _add_track_to_selected_playlist(self) -> None:
        pl_table = self.query_one("#playlists-table", DataTable)
        if not self._playlists or pl_table.cursor_row is None:
            self._set_status("Select a destination playlist first")
            return
        pl_idx = pl_table.cursor_row
        if not (0 <= pl_idx < len(self._playlists)):
            return
        target_pl = self._playlists[pl_idx]

        sr_table = self.query_one("#search-results", DataTable)
        track: Track | None = None
        if self._search_tracks and sr_table.cursor_row is not None and 0 <= sr_table.cursor_row < len(self._search_tracks):
            track = self._search_tracks[sr_table.cursor_row]
        elif self._playback and self._playback.track:
            track = self._playback.track

        if track is None or not track.uri:
            self._set_status("Select or play a track to add to playlist")
            return
        try:
            await asyncio.to_thread(self.client.add_items_to_playlist, target_pl.id, [track.uri])
            await self._load_playlists()
            self._set_status(f"Added '{track.name}' → '{target_pl.name}'")
        except Exception as exc:
            self._set_status(f"Add to playlist failed: {exc}")

    def action_toggle_web_speaker(self) -> None:
        if self._input_is_focused():
            return
        next_mode = "remote" if self._audio_mode == "web_speaker" else "web_speaker"
        self._set_audio_mode(next_mode)

    async def action_seek_back(self) -> None:
        if self._input_is_focused() or not self._playback or not self._playback.track:
            return
        if not get_provider_capabilities(self._active_provider).supports_seek:
            self._set_status("Seek is not available on live radio streams")
            return
        target = max(0, self._playback.estimated_progress_ms - 10_000)
        if self._web_speaker_controls_available():
            if self.web_player.enqueue_command("seek", target):
                self._playback.progress_ms = target
                self._playback.fetched_at = time.time()
                return
        try:
            await asyncio.to_thread(self.client.seek, target)
            await self._poll_spotify()
        except Exception as exc:
            self._set_status(f"Seek failed: {exc}")

    async def action_seek_forward(self) -> None:
        if self._input_is_focused() or not self._playback or not self._playback.track:
            return
        if not get_provider_capabilities(self._active_provider).supports_seek:
            self._set_status("Seek is not available on live radio streams")
            return
        dur = self._playback.track.duration_ms
        target = min(dur, self._playback.estimated_progress_ms + 10_000)
        if self._web_speaker_controls_available():
            if self.web_player.enqueue_command("seek", target):
                self._playback.progress_ms = target
                self._playback.fetched_at = time.time()
                return
        try:
            await asyncio.to_thread(self.client.seek, target)
            await self._poll_spotify()
        except Exception as exc:
            self._set_status(f"Seek failed: {exc}")

    async def action_toggle_shuffle(self) -> None:
        if self._input_is_focused():
            return
        if not get_provider_capabilities(self._active_provider).supports_shuffle:
            self._set_status("Shuffle is not available on live radio streams")
            return
        new_state = not (self._playback.shuffle_state if self._playback else False)
        try:
            await asyncio.to_thread(self.client.set_shuffle, new_state)
            await self._poll_spotify(force_queue=True)
            self._set_status(f"Shuffle {'ON' if new_state else 'OFF'}")
        except Exception as exc:
            self._set_status(f"Shuffle failed: {exc}")

    async def action_cycle_repeat(self) -> None:
        if self._input_is_focused():
            return
        if not get_provider_capabilities(self._active_provider).supports_repeat:
            self._set_status("Repeat is not available on live radio streams")
            return
        order = ["off", "context", "track"]
        cur = self._playback.repeat_state if self._playback else "off"
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "context"
        try:
            await asyncio.to_thread(self.client.set_repeat, nxt)
            await self._poll_spotify(force_queue=True)
            self._set_status(f"Repeat: {nxt.upper()}")
        except Exception as exc:
            self._set_status(f"Repeat failed: {exc}")

    def action_toggle_karaoke(self) -> None:
        if self._input_is_focused():
            return
        self.query_one("#main-tabs", TabbedContent).active = "tab-cockpit"
        self._karaoke_fullscreen = not self._karaoke_fullscreen
        self.query_one("#left-col", VerticalScroll).display = not self._karaoke_fullscreen
        self.query_one("#queue-panel", Vertical).display = not self._karaoke_fullscreen
        self._set_status(
            "Karaoke Fullscreen ON (press 'k' to exit)"
            if self._karaoke_fullscreen
            else "Karaoke Fullscreen OFF"
        )

    def action_bookmark_lyric(self) -> None:
        if self._input_is_focused() or not self._playback or not self._playback.track:
            return
        pos = self._playback.estimated_progress_ms
        line_text = ""
        if self._current_lyrics and self._current_lyrics.has_synced:
            idx = self._current_lyrics.active_index(pos)
            if 0 <= idx < len(self._current_lyrics.synced):
                line_text = self._current_lyrics.synced[idx].text
        out_path = bookmark_lyric_quote(
            self.config.quotes_path, self._playback.track, pos, line_text
        )
        self._set_status(f"Saved quote to {out_path.name}")

    async def action_queue_highlighted(self) -> None:
        if self._input_is_focused():
            return
        if self.query_one("#main-tabs", TabbedContent).active == "tab-search":
            await self._play_selected_search(queue_only=True)

    def action_focus_search(self) -> None:
        if self._input_is_focused():
            return
        self.query_one("#main-tabs", TabbedContent).active = "tab-search"
        self.query_one("#search-input", Input).focus()

    def action_tab_cockpit(self) -> None:
        if not self._input_is_focused():
            self.query_one("#main-tabs", TabbedContent).active = "tab-cockpit"

    def action_tab_search(self) -> None:
        if not self._input_is_focused():
            self.query_one("#main-tabs", TabbedContent).active = "tab-search"

    def action_tab_stats(self) -> None:
        if not self._input_is_focused():
            self.query_one("#main-tabs", TabbedContent).active = "tab-stats"
            self._refresh_stats_view()

    def action_tab_flow(self) -> None:
        if not self._input_is_focused():
            self.query_one("#main-tabs", TabbedContent).active = "tab-flow"
            self._refresh_flow_view()
            self._refresh_speaker_view()

    async def action_refresh_all(self) -> None:
        if self._input_is_focused():
            return
        await self._poll_spotify(force_devices=True, force_queue=True)
        self._refresh_stats_view()

    def action_blur_input(self) -> None:
        self.set_focus(None)

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "search-input":
            await self._run_search()
        elif event.input.id == "vibe-input":
            await self._run_vibe_dj()

    async def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "search-results":
            await self._play_selected_search(queue_only=False)
        elif event.data_table.id == "playlists-table":
            await self._play_selected_playlist()

    async def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "provider-select":
            await self._switch_provider(str(event.value))
            return
        if event.select.id == "stats-provider-select":
            self._stats_provider = str(event.value)
            self._refresh_stats_view()
            return
        if event.select.id == "theme-select":
            self._apply_theme(str(event.value), persist=True)
            return
        if event.select.id == "visual-mode-select":
            self._apply_visual_mode(str(event.value), persist=True)
            return
        if event.select.id == "audio-mode-select":
            self._set_audio_mode(str(event.value))
            return
        if event.select.id != "device-select":
            return
        val = str(event.value)
        if val and val != "__none__":
            try:
                if val.endswith("_web_speaker") or val.endswith("_mpv"):
                    new_backend = "mpv" if val.endswith("_mpv") else "web_speaker"
                    if new_backend == "web_speaker" and not self.web_player.is_running:
                        self._set_audio_mode("web_speaker")
                    sub_cfg = getattr(self.config, self._active_provider, None)
                    if sub_cfg is not None and hasattr(sub_cfg, "audio_backend"):
                        sub_cfg.audio_backend = new_backend
                        if not self.demo_mode:
                            try:
                                save_config(self.config)
                            except OSError:
                                pass
                await asyncio.to_thread(self.client.transfer_playback, val, True)
                await self._poll_spotify()
                if self._active_provider == "spotify":
                    self._schedule_delayed_refresh(0.7)
                self._refresh_speaker_view()
            except Exception as exc:
                self._set_status(f"Transfer failed: {exc}")

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn-play":
            await self.action_toggle_play()
        elif bid == "btn-next":
            await self.action_next_track()
        elif bid == "btn-prev":
            await self.action_prev_track()
        elif bid == "btn-vup":
            await self.action_vol_up()
        elif bid == "btn-vdown":
            await self.action_vol_down()
        elif bid == "btn-like":
            await self.action_toggle_like()
        elif bid == "btn-radio":
            await self.action_go_to_radio()
        elif bid == "btn-album":
            await self.action_go_to_album()
        elif bid == "btn-visual":
            self.action_cycle_visual_mode()
        elif bid == "btn-copy":
            self.action_copy_track_link()
        elif bid == "btn-search":
            await self._run_search()
        elif bid == "btn-load-liked":
            await self._load_liked_songs()
        elif bid == "btn-radio-search":
            await self._start_radio_for_selected_search()
        elif bid == "btn-add-to-playlist":
            await self._add_track_to_selected_playlist()
        elif bid == "btn-vibe-queue":
            await self._run_vibe_dj()
        elif bid == "btn-play-search":
            await self._play_selected_search(queue_only=False)
        elif bid == "btn-queue-search":
            await self._play_selected_search(queue_only=True)
        elif bid == "btn-play-playlist":
            await self._play_selected_playlist()
        elif bid == "btn-radio-playlist":
            await self._start_radio_for_selected_playlist()
        elif bid == "btn-reload-playlists":
            await self._load_playlists()
        elif bid == "btn-stats-7":
            self._stats_days = 7
            self._refresh_stats_view()
        elif bid == "btn-stats-30":
            self._stats_days = 30
            self._refresh_stats_view()
        elif bid == "btn-stats-all":
            self._stats_days = None
            self._refresh_stats_view()
        elif bid == "btn-stats-refresh":
            self._refresh_stats_view()
        elif bid == "btn-stats-export":
            out = self.config.db_path.parent / "wrapped.html"
            prov_filter = None if self._stats_provider == "all" else self._stats_provider
            export_wrapped_html(self.db.get_stats(days=self._stats_days, provider=prov_filter), out)
            self._set_status(f"Exported Wrapped HTML -> {out}")
        elif bid == "btn-flow-toggle":
            st = await asyncio.to_thread(self.flow.toggle)
            self._refresh_flow_view()
            self._set_status(st.last_action)
            await self._poll_spotify()
        elif bid == "btn-flow-focus":
            st = await asyncio.to_thread(self.flow.start_focus)
            self._refresh_flow_view()
            self._set_status(st.last_action)
            await self._poll_spotify()
        elif bid == "btn-flow-break":
            st = await asyncio.to_thread(self.flow.start_break, False)
            self._refresh_flow_view()
            self._set_status(st.last_action)
            await self._poll_spotify()
        elif bid == "btn-flow-stop":
            st = self.flow.stop()
            self._refresh_flow_view()
            self._set_status(st.last_action)
        elif bid == "btn-save-flow":
            self.config.flow.focus_playlist = self.query_one("#input-focus-pl", Input).value.strip()
            self.config.flow.break_playlist = self.query_one("#input-break-pl", Input).value.strip()
            saved = save_config(self.config)
            self._set_status(f"Saved Flow presets to {saved}")
        elif bid == "btn-archive-now":
            await self._run_archive_now()
        elif bid == "btn-pl-dedupe":
            await self._run_playlist_tool("dedupe")
        elif bid == "btn-pl-sort-date":
            await self._run_playlist_tool("sort_date")
        elif bid == "btn-pl-sort-artist":
            await self._run_playlist_tool("sort_artist")
        elif bid == "btn-next-theme":
            self.action_cycle_theme()
        elif bid == "btn-cycle-visual":
            self.action_cycle_visual_mode()
        elif bid == "btn-mode-remote":
            self._set_audio_mode("remote")
        elif bid == "btn-web-start":
            self._set_audio_mode("web_speaker")
        elif bid == "btn-web-stop":
            self._set_audio_mode("remote")
        elif bid == "btn-speaker-start":
            ok, msg = self.librespot.start(enable_oauth=False)
            self._refresh_speaker_view()
            self._set_status(msg if ok else f"Speaker: {msg}")
        elif bid == "btn-speaker-stop":
            msg = self.librespot.stop()
            self._refresh_speaker_view()
            self._set_status(msg)
        self.set_focus(None)

    async def _play_selected_search(self, queue_only: bool) -> None:
        table = self.query_one("#search-results", DataTable)
        if not self._search_tracks or table.cursor_row is None:
            return
        idx = table.cursor_row
        if 0 <= idx < len(self._search_tracks):
            track = self._search_tracks[idx]
            try:
                if queue_only:
                    await asyncio.to_thread(self.client.add_to_queue, track.uri)
                    self._set_status(f"Queued '{track.name}'")
                else:
                    await self._play_with_device_fallback(uris=[track.uri])
                    self._set_status(f"Playing '{track.name}'")
                await self._post_action_sync(force_queue=True)
            except Exception as exc:
                self._set_status(f"Playback action failed: {exc}")

    async def _play_selected_playlist(self) -> None:
        table = self.query_one("#playlists-table", DataTable)
        if not self._playlists or table.cursor_row is None:
            return
        idx = table.cursor_row
        if 0 <= idx < len(self._playlists):
            pl = self._playlists[idx]
            try:
                await self._play_with_device_fallback(context_uri=pl.uri)
                self._set_status(f"Playing playlist '{pl.name}'")
                await self._post_action_sync(force_queue=True)
            except Exception as exc:
                self._set_status(f"Playlist playback failed: {exc}")

    async def _run_archive_now(self) -> None:
        src = self.query_one("#input-arch-src", Input).value.strip()
        dst = self.query_one("#input-arch-dst", Input).value.strip()
        status_widget = self.query_one("#archive-status", Static)
        try:
            res = await asyncio.to_thread(archive_playlist, self.client, src, dst, self.db)
            status_widget.update(
                f"[bold #1DB954]Archived![/] Added {res.added_count} new tracks "
                f"({res.skipped_duplicates} duplicates skipped) from '{res.source_name}' -> '{res.archive_name}'."
            )
            await self._load_playlists()
        except Exception as exc:
            status_widget.update(f"[bold red]Archive failed:[/] {exc}")

    async def _run_vibe_dj(self) -> None:
        prompt = self.query_one("#vibe-input", Input).value.strip()
        if not prompt:
            return
        self._set_status(f"Vibe DJ building queue for '{prompt}'...")
        seed = self._playback.track if self._playback else None
        try:
            res = await asyncio.to_thread(
                generate_vibe_tracks,
                self.client,
                prompt,
                count=5,
                queue_tracks=True,
                use_external=not self.demo_mode,
                lastfm_api_key=self.config.vibe.lastfm_api_key,
                ollama_url=self.config.vibe.ollama_url,
                ollama_model=self.config.vibe.ollama_model,
                seed_track=seed,
            )
            self._search_tracks = res.tracks
            table = self.query_one("#search-results", DataTable)
            table.clear()
            for t in res.tracks:
                table.add_row(t.name, t.artist_display, t.album, _fmt_ms(t.duration_ms), key=t.id)
            self._set_status(
                f"Vibe DJ ({res.engine}): queued {res.queued_count} tracks for '{prompt}'"
            )
            await self._post_action_sync(force_queue=True)
        except Exception as exc:
            self._set_status(f"Vibe DJ failed: {exc}")

    async def _run_playlist_tool(self, action: str) -> None:
        src = self.query_one("#input-arch-src", Input).value.strip()
        status_widget = self.query_one("#archive-status", Static)
        try:
            if action == "dedupe":
                res = await asyncio.to_thread(deduplicate_playlist, self.client, src)
                status_widget.update(
                    f"[bold #1DB954]Deduplicated '{res.playlist_name}':[/] "
                    f"removed {res.removed_count} duplicate(s) ({res.unique_count} unique tracks)."
                )
            elif action == "sort_date":
                sres = await asyncio.to_thread(sort_playlist, self.client, src, by="release_date")
                status_widget.update(
                    f"[bold #1DB954]Sorted '{sres.playlist_name}'[/] by release date ({sres.track_count} tracks)."
                )
            elif action == "sort_artist":
                sres = await asyncio.to_thread(sort_playlist, self.client, src, by="artist")
                status_widget.update(
                    f"[bold #1DB954]Sorted '{sres.playlist_name}'[/] by artist ({sres.track_count} tracks)."
                )
            await self._load_playlists()
        except Exception as exc:
            status_widget.update(f"[bold red]Playlist tool failed:[/] {exc}")
