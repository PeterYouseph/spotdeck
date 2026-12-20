"""SpotDeck Textual TUI: Terminal Spotify Cockpit, Synced Lyrics, Tracker & Flow State."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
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
from spotdeck.art import AlbumArtRenderer
from spotdeck.config import AppConfig, save_config
from spotdeck.db import HistoryDB
from spotdeck.flow import FlowPhase, FlowStateEngine
from spotdeck.librespot import LibrespotManager
from spotdeck.lyrics import LyricsProvider, LyricsResult
from spotdeck.spotify import Device, PlaybackState, Playlist, SpotifyClientProtocol, Track
from spotdeck.tracker import ListeningTracker
from spotdeck.webplayer import WebPlayerServer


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


class SpotDeckApp(App[None]):
    """WSL Terminal Spotify Cockpit built with Textual."""

    TITLE = "SpotDeck"
    SUB_TITLE = "WSL Spotify Cockpit"

    CSS = """
    Screen {
        background: #0e1116;
        color: #e6edf3;
    }

    Header {
        background: #161b22;
        color: #1DB954;
    }

    Footer {
        background: #161b22;
    }

    #status-strip {
        height: 1;
        background: #161b22;
        color: #8b949e;
        padding: 0 2;
    }

    .panel {
        border: round #2b323b;
        background: #13171e;
        padding: 1 2;
        margin: 0 1 1 0;
    }

    .panel-title {
        color: #1DB954;
        text-style: bold;
        margin-bottom: 1;
    }

    #cockpit-grid {
        height: 1fr;
    }

    #left-col {
        width: 46;
        min-width: 38;
    }

    #right-col {
        width: 1fr;
    }

    #album-art {
        height: 12;
        content-align: center middle;
        margin-bottom: 1;
    }

    #track-title {
        text-style: bold;
        color: #ffffff;
    }

    #track-artist {
        color: #1DB954;
    }

    #track-album {
        color: #8b949e;
        margin-bottom: 1;
    }

    #progress-row {
        height: 1;
        margin-bottom: 1;
    }

    #progress-bar {
        width: 1fr;
    }

    #time-label {
        width: 15;
        text-align: right;
        color: #8b949e;
    }

    #controls-row {
        height: auto;
        margin-bottom: 1;
    }

    #controls-row Button {
        min-width: 5;
        padding: 0 1;
        margin-right: 1;
    }

    #device-select {
        margin-top: 1;
    }

    #lyrics-panel {
        height: 2fr;
    }

    #lyrics-scroll {
        height: 1fr;
    }

    #queue-panel {
        height: 1fr;
    }

    #search-bar {
        height: auto;
        margin-bottom: 1;
    }

    #search-input {
        width: 1fr;
        margin-right: 1;
    }

    #search-results {
        height: 8;
        margin-bottom: 1;
    }

    #playlists-table {
        height: 1fr;
        min-height: 6;
    }

    #tab-flow .panel {
        height: auto;
    }

    #stats-controls {
        height: auto;
        margin-bottom: 1;
    }

    #stats-controls Button {
        margin-right: 1;
    }

    #stats-summary {
        margin-bottom: 1;
    }

    #stats-tables {
        height: 1fr;
    }

    #top-tracks-table, #top-artists-table {
        width: 1fr;
        height: 1fr;
        margin-right: 1;
    }

    #recent-plays-table {
        height: 10;
        margin-top: 1;
    }

    #flow-timer-display {
        text-style: bold;
        color: #1DB954;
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
        margin-right: 1;
    }
    """

    BINDINGS = [
        Binding("space", "toggle_play", "Play/Pause"),
        Binding("n", "next_track", "Next"),
        Binding("p", "prev_track", "Prev"),
        Binding("+", "vol_up", "Vol+"),
        Binding("=", "vol_up", "Vol+", show=False),
        Binding("-", "vol_down", "Vol-"),
        Binding("f", "toggle_flow", "Flow"),
        Binding("w", "toggle_web_speaker", "WebSpeaker"),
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
    ) -> None:
        super().__init__()
        self.client = client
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
        self.flow = FlowStateEngine(config.flow, client, db=db)
        self.lyrics_provider = LyricsProvider(config.cache_dir, demo_mode=demo_mode)
        self.art_renderer = AlbumArtRenderer(config.cache_dir)
        self.librespot = LibrespotManager(config.librespot)
        self.web_player = WebPlayerServer(
            token_getter=token_getter,
            demo_mode=demo_mode,
        )
        self._audio_mode: str = "remote"
        self._updating_audio_mode: bool = False

        self._playback: PlaybackState | None = None
        self._devices: list[Device] = []
        self._queue: list[Track] = []
        self._search_tracks: list[Track] = []
        self._playlists: list[Playlist] = []
        self._current_lyrics: LyricsResult | None = None
        self._last_track_id: str = ""
        self._stats_days: int | None = 30
        self._status_message: str = "DEMO MODE (no credentials needed)" if demo_mode else "LIVE Spotify"
        self._updating_devices = False

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static(self._status_message, id="status-strip")

        with TabbedContent(id="main-tabs"):
            with TabPane("1 · Cockpit", id="tab-cockpit"):
                with Horizontal(id="cockpit-grid"):
                    with Vertical(id="left-col", classes="panel"):
                        yield Static("NOW PLAYING", classes="panel-title")
                        yield Static("", id="album-art")
                        yield Static("No track playing", id="track-title")
                        yield Static("—", id="track-artist")
                        yield Static("", id="track-album")
                        with Horizontal(id="progress-row"):
                            yield ProgressBar(total=100, show_eta=False, show_percentage=False, id="progress-bar")
                            yield Static("00:00 / 00:00", id="time-label")
                        with Horizontal(id="controls-row"):
                            yield Button("|<", id="btn-prev")
                            yield Button("▶ / ||", id="btn-play", variant="success")
                            yield Button(">|", id="btn-next")
                            yield Button("-", id="btn-vdown")
                            yield Button("+", id="btn-vup")
                        yield Label("Audio Mode:")
                        yield Select[str](
                            options=[
                                ("Remote Control (Spotify App / Phone)", "remote"),
                                ("Web Speaker (Official DRM Browser Tab)", "web_speaker"),
                            ],
                            allow_blank=False,
                            value="remote",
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
                            yield Static("Queue is empty.", id="queue-content")

            with TabPane("2 · Search & Playlists", id="tab-search"):
                with Vertical(classes="panel"):
                    yield Static("SEARCH TRACKS (Dev Mode cap: 10)", classes="panel-title")
                    with Horizontal(id="search-bar"):
                        yield Input(placeholder="Search song, artist, or album...", id="search-input")
                        yield Button("Search", id="btn-search", variant="primary")
                        yield Button("Play Selected", id="btn-play-search", variant="success")
                        yield Button("+ Queue", id="btn-queue-search")
                    yield DataTable(id="search-results", cursor_type="row")
                    yield Static("YOUR PLAYLISTS", classes="panel-title")
                    with Horizontal(classes="inline-row"):
                        yield Button("Play Selected Playlist", id="btn-play-playlist", variant="success")
                        yield Button("Reload Playlists", id="btn-reload-playlists")
                    yield DataTable(id="playlists-table", cursor_type="row")

            with TabPane("3 · Own Your Wrapped", id="tab-stats"):
                with Vertical(classes="panel"):
                    with Horizontal(id="stats-controls"):
                        yield Button("7 Days", id="btn-stats-7")
                        yield Button("30 Days", id="btn-stats-30", variant="primary")
                        yield Button("All Time", id="btn-stats-all")
                        yield Button("Refresh Stats", id="btn-stats-refresh")
                    yield Static("Loading local SQLite listening stats...", id="stats-summary")
                    yield Static("", id="stats-heatmap")
                    with Horizontal(id="stats-tables"):
                        yield DataTable(id="top-tracks-table")
                        yield DataTable(id="top-artists-table")
                    yield Static("RECENTLY LOGGED PLAYS", classes="panel-title")
                    yield DataTable(id="recent-plays-table")

            with TabPane("4 · Flow State & Tools", id="tab-flow"):
                with VerticalScroll():
                    with Vertical(classes="panel"):
                        yield Static("FLOW STATE AUTO-DJ (OPTIONAL POMODORO)", classes="panel-title")
                        yield Static("IDLE · 00:00 · Cycles: 0", id="flow-timer-display")
                        yield Static("Press 'f' anywhere or click below to toggle Flow State.", id="flow-action-log")
                        with Horizontal(classes="inline-row"):
                            yield Button("Toggle Flow (f)", id="btn-flow-toggle", variant="success")
                            yield Button("Start Focus", id="btn-flow-focus")
                            yield Button("Take Break", id="btn-flow-break")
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
                            yield Button("Save Presets", id="btn-save-flow", variant="primary")

                    with Vertical(classes="panel"):
                        yield Static("WEEKLY PLAYLIST ARCHIVER", classes="panel-title")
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
                            yield Button("Archive Now", id="btn-archive-now", variant="success")
                        yield Static("Ready to deduplicate & snapshot playlists.", id="archive-status")

                    with Vertical(classes="panel"):
                        yield Static("AUDIO OUTPUT MODE (REMOTE vs OFFICIAL WEB SPEAKER)", classes="panel-title")
                        yield Static("", id="speaker-diag")
                        with Horizontal(classes="inline-row"):
                            yield Button("Remote Control Mode", id="btn-mode-remote")
                            yield Button("Start Web Speaker (DRM)", id="btn-web-start", variant="success")
                            yield Button("Stop Web Speaker", id="btn-web-stop")
                        with Horizontal(classes="inline-row"):
                            yield Button("Advanced: Start go-librespot", id="btn-speaker-start")
                            yield Button("Stop go-librespot", id="btn-speaker-stop")

        yield Footer()

    async def on_mount(self) -> None:
        self._init_tables()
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
        if self._start_web_speaker_on_mount:
            self._set_audio_mode("web_speaker")
        elif self._start_speaker_on_mount:
            ok, msg = self.librespot.start()
            self._set_status(msg if ok else f"Speaker: {msg}")

        await self._poll_spotify()
        await self._load_playlists()
        self._refresh_stats_view()
        self._refresh_flow_view()
        self._refresh_speaker_view()

        self.set_interval(self.config.poll_interval_seconds, self._poll_spotify)
        self.set_interval(0.5, self._tick_ui_clock)

    async def on_unmount(self) -> None:
        self.tracker.flush()
        if self.web_player.is_running:
            self.web_player.stop()
        if self.librespot.is_running:
            self.librespot.stop()
        if hasattr(self.client, "close"):
            try:
                self.client.close()
            except Exception:
                pass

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
        rp.add_columns("Time", "Track", "Artist", "Played", "Status", "Device")

    def _set_status(self, msg: str) -> None:
        mode_tag = "[bold cyan]DEMO[/]" if self.demo_mode else "[bold #1DB954]LIVE[/]"
        flow_st = self.flow.status()
        flow_tag = (
            f" · [bold #1DB954]FLOW:{flow_st.phase.value.upper()} {flow_st.formatted_remaining}[/]"
            if flow_st.enabled
            else ""
        )
        self._status_message = f"{mode_tag}{flow_tag} · {msg}"
        self.query_one("#status-strip", Static).update(self._status_message)

    async def _poll_spotify(self) -> None:
        try:
            state = await asyncio.to_thread(self.client.get_playback)
            devices = await asyncio.to_thread(self.client.get_devices)
            queue = await asyncio.to_thread(self.client.get_queue)
        except Exception as exc:
            self._set_status(f"API error: {exc}")
            return

        self._playback = state
        self._devices = devices
        self._queue = queue

        committed = self.tracker.process_state(state)
        if committed is not None:
            self._refresh_stats_view()

        self._render_playback()
        self._render_devices()
        self._render_queue()
        if self.web_player.is_running:
            self._refresh_speaker_view()

        if state and state.track and state.track.id != self._last_track_id:
            self._last_track_id = state.track.id
            await self._load_track_extras(state.track)

        dev_name = state.device.name if (state and state.device) else "No active device"
        self._set_status(f"Device: {dev_name}")

    async def _load_track_extras(self, track: Track) -> None:
        art_text = await asyncio.to_thread(
            self.art_renderer.render, track.image_url, f"{track.id}:{track.album}", 26, 11
        )
        self.query_one("#album-art", Static).update(art_text)

        self.query_one("#lyrics-content", Static).update("Fetching synced lyrics...")
        lyrics = await asyncio.to_thread(self.lyrics_provider.get_lyrics, track)
        self._current_lyrics = lyrics
        self._render_lyrics()

    def _tick_ui_clock(self) -> None:
        if self._playback and self._playback.track:
            pos = self._playback.estimated_progress_ms
            dur = max(1, self._playback.track.duration_ms)
            bar = self.query_one("#progress-bar", ProgressBar)
            bar.update(total=dur, progress=min(pos, dur))
            self.query_one("#time-label", Static).update(
                f"{_fmt_ms(pos)} / {_fmt_ms(dur)}"
            )
            if self._current_lyrics and self._current_lyrics.has_synced:
                self._render_lyrics()

        flow_st, transitioned = self.flow.tick()
        if flow_st.enabled or transitioned:
            self._refresh_flow_view()
            if transitioned:
                self._refresh_stats_view()
                self._set_status(flow_st.last_action)

    def _render_playback(self) -> None:
        state = self._playback
        if not state or not state.track:
            self.query_one("#track-title", Static).update("Nothing playing right now")
            self.query_one("#track-artist", Static).update("Start Spotify on Windows/phone or pick a track")
            self.query_one("#track-album", Static).update("")
            return

        t = state.track
        play_icon = "▶" if state.is_playing else "⏸"
        vol = state.device.volume_percent if (state.device and state.device.volume_percent is not None) else "?"
        self.query_one("#track-title", Static).update(f"{play_icon}  {t.name}")
        self.query_one("#track-artist", Static).update(t.artist_display)
        self.query_one("#track-album", Static).update(f"{t.album} · Vol {vol}%")

        pos = state.estimated_progress_ms
        dur = max(1, t.duration_ms)
        self.query_one("#progress-bar", ProgressBar).update(total=dur, progress=min(pos, dur))
        self.query_one("#time-label", Static).update(f"{_fmt_ms(pos)} / {_fmt_ms(dur)}")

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

        self._updating_devices = True
        try:
            select.set_options(options)
            select.value = active_val
        finally:
            self._updating_devices = False

    def _render_queue(self) -> None:
        widget = self.query_one("#queue-content", Static)
        if not self._queue:
            widget.update("[dim]Queue is empty. Search tracks in tab 2 to add songs![/]")
            return
        lines = []
        for idx, track in enumerate(self._queue[:8], start=1):
            lines.append(
                f"[bold #1DB954]{idx}.[/] {track.name} [dim]— {track.artist_display} ({_fmt_ms(track.duration_ms)})[/]"
            )
        widget.update("\n".join(lines))

    def _render_lyrics(self) -> None:
        widget = self.query_one("#lyrics-content", Static)
        lyr = self._current_lyrics
        if lyr is None:
            widget.update("[dim]No track loaded.[/]")
            return
        if lyr.instrumental:
            widget.update("[italic #1DB954]♪ Instrumental track ♪[/]")
            return
        if lyr.has_synced:
            pos = self._playback.estimated_progress_ms if self._playback else 0
            active = lyr.active_index(pos)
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
            widget.update(lyr.plain)
            return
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
        stats = self.db.get_stats(days=self._stats_days)
        window = f"Last {self._stats_days} days" if self._stats_days else "All Time"
        summary = (
            f"[bold #1DB954]{window}[/]  ·  "
            f"Plays: [bold]{stats.total_plays}[/] ({stats.completed_plays} full, {stats.skipped_plays} skipped / {stats.skip_rate_pct}%)  ·  "
            f"Listened: [bold]{stats.total_minutes} min[/]  ·  "
            f"Unique: [bold]{stats.unique_tracks}[/] tracks / [bold]{stats.unique_artists}[/] artists  ·  "
            f"Streak: [bold]{stats.current_streak_days}d[/] (best {stats.longest_streak_days}d)  ·  "
            f"Flow Focus: [bold]{stats.flow_focus_sessions}[/] ({stats.flow_focus_minutes}m)"
        )
        self.query_one("#stats-summary", Static).update(summary)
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
            rp.add_row(
                when,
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
        if mode == "web_speaker":
            self._audio_mode = "web_speaker"
            _, msg = self.web_player.start(open_browser=self._open_web_speaker_browser)
            self._set_status(f"Web Speaker: {msg}")
        else:
            self._audio_mode = "remote"
            if self.web_player.is_running:
                self.web_player.stop()
            self._set_status("Remote Control mode (pick any open Spotify device)")

        select = self.query_one("#audio-mode-select", Select)
        self._updating_audio_mode = True
        try:
            select.value = self._audio_mode
        finally:
            self._updating_audio_mode = False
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
        lines = [
            f"Active Mode: {mode_label}",
            f"Web Speaker (Official DRM): {wp_state}",
            f"Advanced go-librespot: {ls_state}",
        ]
        self.query_one("#speaker-diag", Static).update("\n".join(lines))

    # --- Actions & Event Handlers ---

    def _input_is_focused(self) -> bool:
        return isinstance(self.focused, Input)

    async def action_toggle_play(self) -> None:
        if self._input_is_focused():
            return
        try:
            if self._playback and self._playback.is_playing:
                await asyncio.to_thread(self.client.pause)
            else:
                await asyncio.to_thread(self.client.play)
            await self._poll_spotify()
        except Exception as exc:
            self._set_status(f"Playback toggle failed: {exc}")

    async def action_next_track(self) -> None:
        if self._input_is_focused():
            return
        try:
            await asyncio.to_thread(self.client.next_track)
            await self._poll_spotify()
        except Exception as exc:
            self._set_status(f"Next track failed: {exc}")

    async def action_prev_track(self) -> None:
        if self._input_is_focused():
            return
        try:
            await asyncio.to_thread(self.client.previous_track)
            await self._poll_spotify()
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
        try:
            await asyncio.to_thread(self.client.set_volume, min(100, cur + 5))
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
        try:
            await asyncio.to_thread(self.client.set_volume, max(0, cur - 5))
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

    def action_toggle_web_speaker(self) -> None:
        if self._input_is_focused():
            return
        next_mode = "remote" if self._audio_mode == "web_speaker" else "web_speaker"
        self._set_audio_mode(next_mode)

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
        await self._poll_spotify()
        self._refresh_stats_view()

    def action_blur_input(self) -> None:
        if self._input_is_focused():
            self.set_focus(None)

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "search-input":
            await self._run_search()

    async def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "audio-mode-select":
            if self._updating_audio_mode:
                return
            self._set_audio_mode(str(event.value))
            return
        if event.select.id != "device-select" or self._updating_devices:
            return
        val = str(event.value)
        if val and val != "__none__":
            try:
                await asyncio.to_thread(self.client.transfer_playback, val, True)
                await self._poll_spotify()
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
        elif bid == "btn-search":
            await self._run_search()
        elif bid == "btn-play-search":
            await self._play_selected_search(queue_only=False)
        elif bid == "btn-queue-search":
            await self._play_selected_search(queue_only=True)
        elif bid == "btn-play-playlist":
            await self._play_selected_playlist()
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
                    await asyncio.to_thread(self.client.play, None, [track.uri], None)
                    self._set_status(f"Playing '{track.name}'")
                await self._poll_spotify()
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
                await asyncio.to_thread(self.client.play, pl.uri, None, None)
                self._set_status(f"Playing playlist '{pl.name}'")
                await self._poll_spotify()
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
