"""Command-line interface for SpotDeck."""

from __future__ import annotations

import argparse
import signal
import sys
import time
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from spotdeck import __version__
from spotdeck.archiver import archive_playlist, format_cron_line
from spotdeck.audius import AudiusClient, DemoAudiusClient
from spotdeck.auth import AuthError, SpotifyAuthManager
from spotdeck.config import SUPPORTED_PROVIDERS, AppConfig, load_config, save_config
from spotdeck.daemon_service import install_daemon_service, uninstall_daemon_service
from spotdeck.db import HistoryDB
from spotdeck.flow import (
    FlowStateEngine,
    install_git_post_commit_hook,
    trigger_cli_hook,
)
from spotdeck.librespot import LibrespotManager
from spotdeck.playlists import deduplicate_playlist, merge_playlists, sort_playlist
from spotdeck.providers import (
    DemoInternetArchiveClient,
    DemoJellyfinClient,
    DemoLocalMusicClient,
    DemoRadioBrowserClient,
    DemoSubsonicClient,
    DemoYouTubeClient,
    InternetArchiveClient,
    JellyfinClient,
    LocalMusicClient,
    RadioBrowserClient,
    SubsonicClient,
    YouTubeClient,
    authenticate_jellyfin,
    get_provider_capabilities,
)
from spotdeck.radio import start_radio
from spotdeck.spotify import DemoSpotifyClient, SpotifyClient, SpotifyClientProtocol
from spotdeck.tracker import ListeningTracker
from spotdeck.vibe import generate_vibe_tracks
from spotdeck.webplayer import WebPlayerServer
from spotdeck.wrapped_export import export_wrapped_html

console = Console()


def _resolve_provider(args: argparse.Namespace, cfg: AppConfig) -> str:
    raw = str(getattr(args, "provider", "") or "").strip().lower()
    if raw in SUPPORTED_PROVIDERS:
        return raw
    return cfg.active_provider if cfg.active_provider in SUPPORTED_PROVIDERS else "spotify"


def _build_client(
    cfg: AppConfig, demo: bool, provider: str = ""
) -> SpotifyClientProtocol:
    chosen = (provider or cfg.active_provider or "spotify").strip().lower()
    if chosen == "audius":
        if demo:
            return DemoAudiusClient()
        return AudiusClient(
            app_name=cfg.audius.app_name,
            api_key=cfg.audius.api_key,
            handle=cfg.audius.handle,
            library_path=cfg.audius_library_path,
            audio_backend=cfg.audius.audio_backend,
            mpv_binary=cfg.audius.mpv_binary,
        )
    if chosen == "radio":
        if demo:
            return DemoRadioBrowserClient()
        return RadioBrowserClient(
            library_path=cfg.provider_library_path("radio"),
            audio_backend=cfg.radio.audio_backend,
            mpv_binary=cfg.radio.mpv_binary,
        )
    if chosen == "local":
        if demo:
            return DemoLocalMusicClient()
        return LocalMusicClient(
            music_dirs=cfg.local.music_dirs,
            library_path=cfg.provider_library_path("local"),
            audio_backend=cfg.local.audio_backend,
            mpv_binary=cfg.local.mpv_binary,
        )
    if chosen == "archive":
        if demo:
            return DemoInternetArchiveClient()
        return InternetArchiveClient(
            library_path=cfg.provider_library_path("archive"),
            audio_backend=cfg.archive.audio_backend,
            mpv_binary=cfg.archive.mpv_binary,
        )
    if chosen == "youtube":
        if demo:
            return DemoYouTubeClient()
        if not cfg.youtube.api_key:
            raise AuthError(
                "YouTube is not configured yet.\n"
                "• Run `spotdeck auth youtube` with a free YouTube Data API v3 key\n"
                "• Or run `spotdeck --demo --provider youtube` offline!"
            )
        return YouTubeClient(
            api_key=cfg.youtube.api_key,
            channel_id=cfg.youtube.channel_id,
            playlist_ids=cfg.youtube.playlist_ids,
            library_path=cfg.provider_library_path("youtube"),
        )
    if chosen == "subsonic":
        if demo:
            return DemoSubsonicClient()
        if not cfg.subsonic.server_url or not cfg.subsonic.username:
            raise AuthError(
                "Subsonic / Navidrome is not configured yet.\n"
                "• Run `spotdeck auth subsonic` with your server URL, username & password"
            )
        return SubsonicClient(
            server_url=cfg.subsonic.server_url,
            username=cfg.subsonic.username,
            password=cfg.subsonic.password,
            library_path=cfg.provider_library_path("subsonic"),
            audio_backend=cfg.subsonic.audio_backend,
            mpv_binary=cfg.subsonic.mpv_binary,
        )
    if chosen == "jellyfin":
        if demo:
            return DemoJellyfinClient()
        if not cfg.jellyfin.server_url or not cfg.jellyfin.api_key:
            raise AuthError(
                "Jellyfin is not configured yet.\n"
                "• Run `spotdeck auth jellyfin` with your server URL & API key/login"
            )
        return JellyfinClient(
            server_url=cfg.jellyfin.server_url,
            api_key=cfg.jellyfin.api_key,
            user_id=cfg.jellyfin.user_id,
            library_path=cfg.provider_library_path("jellyfin"),
            audio_backend=cfg.jellyfin.audio_backend,
            mpv_binary=cfg.jellyfin.mpv_binary,
        )

    if demo:
        return DemoSpotifyClient()
    auth = SpotifyAuthManager(cfg.client_id, cfg.redirect_uri, cfg.token_path)
    if not cfg.client_id or not auth.has_token:
        raise AuthError(
            "Spotify is not connected yet.\n"
            "• Run `spotdeck auth` to connect your Spotify Premium account (2 mins, $0)\n"
            "• Or run `spotdeck --provider audius|radio|local|archive` right now (zero login needed!)\n"
            "• Or run `spotdeck --demo` to explore all 8 services offline!"
        )
    return SpotifyClient(auth)


def _build_available_clients(
    cfg: AppConfig, demo: bool
) -> dict[str, SpotifyClientProtocol]:
    if demo:
        return {
            "spotify": DemoSpotifyClient(),
            "audius": DemoAudiusClient(),
            "radio": DemoRadioBrowserClient(),
            "local": DemoLocalMusicClient(),
            "youtube": DemoYouTubeClient(),
            "archive": DemoInternetArchiveClient(),
            "subsonic": DemoSubsonicClient(),
            "jellyfin": DemoJellyfinClient(),
        }
    clients: dict[str, SpotifyClientProtocol] = {}
    sp_auth = SpotifyAuthManager(cfg.client_id, cfg.redirect_uri, cfg.token_path)
    if cfg.client_id and sp_auth.has_token:
        clients["spotify"] = SpotifyClient(sp_auth)

    # Zero-setup open/local providers are ALWAYS ready out of the box!
    clients["audius"] = AudiusClient(
        app_name=cfg.audius.app_name,
        api_key=cfg.audius.api_key,
        handle=cfg.audius.handle,
        library_path=cfg.audius_library_path,
        audio_backend=cfg.audius.audio_backend,
        mpv_binary=cfg.audius.mpv_binary,
    )
    clients["radio"] = RadioBrowserClient(
        library_path=cfg.provider_library_path("radio"),
        audio_backend=cfg.radio.audio_backend,
        mpv_binary=cfg.radio.mpv_binary,
    )
    clients["local"] = LocalMusicClient(
        music_dirs=cfg.local.music_dirs,
        library_path=cfg.provider_library_path("local"),
        audio_backend=cfg.local.audio_backend,
        mpv_binary=cfg.local.mpv_binary,
    )
    clients["archive"] = InternetArchiveClient(
        library_path=cfg.provider_library_path("archive"),
        audio_backend=cfg.archive.audio_backend,
        mpv_binary=cfg.archive.mpv_binary,
    )

    # Optional credentialed providers when configured
    if cfg.youtube.api_key:
        clients["youtube"] = YouTubeClient(
            api_key=cfg.youtube.api_key,
            channel_id=cfg.youtube.channel_id,
            playlist_ids=cfg.youtube.playlist_ids,
            library_path=cfg.provider_library_path("youtube"),
        )
    if cfg.subsonic.server_url and cfg.subsonic.username:
        clients["subsonic"] = SubsonicClient(
            server_url=cfg.subsonic.server_url,
            username=cfg.subsonic.username,
            password=cfg.subsonic.password,
            library_path=cfg.provider_library_path("subsonic"),
            audio_backend=cfg.subsonic.audio_backend,
            mpv_binary=cfg.subsonic.mpv_binary,
        )
    if cfg.jellyfin.server_url and cfg.jellyfin.api_key:
        clients["jellyfin"] = JellyfinClient(
            server_url=cfg.jellyfin.server_url,
            api_key=cfg.jellyfin.api_key,
            user_id=cfg.jellyfin.user_id,
            library_path=cfg.provider_library_path("jellyfin"),
            audio_backend=cfg.jellyfin.audio_backend,
            mpv_binary=cfg.jellyfin.mpv_binary,
        )
    return clients


def _cmd_auth_audius(args: argparse.Namespace, cfg: AppConfig) -> int:
    console.print(
        Panel.fit(
            "[bold #CC0FE0]SpotDeck · Audius Open API Setup (Optional)[/]\n\n"
            "Audius works immediately with [bold]zero login or API key[/]!\n"
            "Optionally set your public Audius [bold]@handle[/] (to load your public playlists\n"
            "& favorites) and/or a free Audius API key from [bold]https://api.audius.co/[/].",
            border_style="#CC0FE0",
        )
    )
    handle = (getattr(args, "handle", "") or "").strip().lstrip("@")
    if not handle and not getattr(args, "api_key", ""):
        existing_h = f" [{cfg.audius.handle}]" if cfg.audius.handle else " [leave blank to skip]"
        entered_h = console.input(f"Audius public @handle{existing_h}: ").strip().lstrip("@")
        handle = entered_h or cfg.audius.handle

    api_key = (getattr(args, "api_key", "") or "").strip()
    if not api_key and not getattr(args, "handle", ""):
        existing_k = " [saved]" if cfg.audius.api_key else " [optional, Enter to skip]"
        entered_k = console.input(
            f"Optional Audius API Key{existing_k}: ", password=True
        ).strip()
        api_key = entered_k or cfg.audius.api_key

    cfg.audius.handle = handle
    cfg.audius.api_key = api_key
    saved_path = save_config(cfg)
    console.print(
        f"[bold #CC0FE0]Audius Ready![/] Settings saved to {saved_path}.\n"
        "Run [bold]spotdeck --provider audius[/] (or press [bold]m[/] inside SpotDeck)!"
    )
    return 0


def _cmd_auth_local(args: argparse.Namespace, cfg: AppConfig) -> int:
    music_dir = (getattr(args, "music_dir", "") or "").strip()
    if not music_dir:
        current = ", ".join(cfg.local.music_dirs)
        entered = console.input(f"Local music folder path [{current}]: ").strip()
        music_dir = entered or (cfg.local.music_dirs[0] if cfg.local.music_dirs else "~/Music")
    cfg.local.music_dirs = [d.strip() for d in music_dir.split(":") if d.strip()]
    saved_path = save_config(cfg)
    console.print(
        f"[bold #F59E0B]Local Music configured![/] Scanning {cfg.local.music_dirs} (saved to {saved_path}).\n"
        "Run [bold]spotdeck --provider local[/]!"
    )
    return 0


def _cmd_auth_youtube(args: argparse.Namespace, cfg: AppConfig) -> int:
    console.print(
        Panel.fit(
            "[bold #FF4444]SpotDeck · Official YouTube Data API v3 + IFrame Setup[/]\n\n"
            "1. Create a free API key with [bold]YouTube Data API v3[/] enabled in Google Cloud Console\n"
            "2. Audio plays via the official YouTube IFrame Player inside SpotDeck's Web Speaker tab.",
            border_style="#FF4444",
        )
    )
    api_key = (getattr(args, "api_key", "") or "").strip()
    if not api_key:
        existing = " [saved]" if cfg.youtube.api_key else ""
        entered = console.input(f"YouTube Data API v3 Key{existing}: ", password=True).strip()
        api_key = entered or cfg.youtube.api_key
    if not api_key:
        console.print("[red]YouTube API key is required. Aborting.[/]")
        return 1
    cfg.youtube.api_key = api_key
    saved_path = save_config(cfg)
    console.print(
        f"[bold #FF4444]YouTube Ready![/] Saved to {saved_path} (chmod 600).\n"
        "Run [bold]spotdeck --provider youtube[/]!"
    )
    return 0


def _cmd_auth_subsonic(args: argparse.Namespace, cfg: AppConfig) -> int:
    console.print(
        Panel.fit(
            "[bold #6366F1]SpotDeck · Subsonic / OpenSubsonic / Navidrome Setup[/]\n\n"
            "Enter your server URL (e.g. [bold cyan]http://127.0.0.1:4533[/]), username, and password.",
            border_style="#6366F1",
        )
    )
    url = (getattr(args, "server_url", "") or "").strip().rstrip("/")
    if not url:
        existing = f" [{cfg.subsonic.server_url}]" if cfg.subsonic.server_url else ""
        url = console.input(f"Server URL{existing}: ").strip().rstrip("/") or cfg.subsonic.server_url
    user = (getattr(args, "username", "") or "").strip()
    if not user:
        existing_u = f" [{cfg.subsonic.username}]" if cfg.subsonic.username else ""
        user = console.input(f"Username{existing_u}: ").strip() or cfg.subsonic.username
    pw = (getattr(args, "password", "") or "").strip()
    if not pw:
        existing_p = " [saved]" if cfg.subsonic.password else ""
        pw = console.input(f"Password{existing_p}: ", password=True).strip() or cfg.subsonic.password
    if not url or not user or not pw:
        console.print("[red]Server URL, username, and password are all required.[/]")
        return 1
    cfg.subsonic.server_url = url
    cfg.subsonic.username = user
    cfg.subsonic.password = pw
    saved_path = save_config(cfg)
    console.print(
        f"[bold #6366F1]Subsonic / Navidrome Ready![/] Saved to {saved_path} (chmod 600).\n"
        "Run [bold]spotdeck --provider subsonic[/]!"
    )
    return 0


def _cmd_auth_jellyfin(args: argparse.Namespace, cfg: AppConfig) -> int:
    console.print(
        Panel.fit(
            "[bold #A855F7]SpotDeck · Jellyfin Music Server Setup[/]\n\n"
            "Enter your Jellyfin server URL (e.g. [bold cyan]http://127.0.0.1:8096[/]) and either an API key\n"
            "or your Jellyfin username + password.",
            border_style="#A855F7",
        )
    )
    url = (getattr(args, "server_url", "") or "").strip().rstrip("/")
    if not url:
        existing = f" [{cfg.jellyfin.server_url}]" if cfg.jellyfin.server_url else ""
        url = console.input(f"Jellyfin Server URL{existing}: ").strip().rstrip("/") or cfg.jellyfin.server_url
    api_key = (getattr(args, "api_key", "") or "").strip()
    user_id = (getattr(args, "user_id", "") or "").strip()
    username = (getattr(args, "username", "") or "").strip()
    password = (getattr(args, "password", "") or "").strip()

    if not api_key and not username:
        api_key = console.input("Jellyfin API Key [leave blank to sign in with username/password]: ", password=True).strip()
    if not api_key:
        if not username:
            username = console.input("Jellyfin Username: ").strip()
        if not password:
            password = console.input("Jellyfin Password: ", password=True).strip()
        try:
            api_key, user_id = authenticate_jellyfin(url, username, password)
        except Exception as exc:
            console.print(f"[bold red]Jellyfin login failed:[/] {exc}")
            return 1

    if not url or not api_key:
        console.print("[red]Jellyfin Server URL and API Key/token are required.[/]")
        return 1
    cfg.jellyfin.server_url = url
    cfg.jellyfin.api_key = api_key
    if user_id:
        cfg.jellyfin.user_id = user_id
    saved_path = save_config(cfg)
    console.print(
        f"[bold #A855F7]Jellyfin Ready![/] Saved to {saved_path} (chmod 600).\n"
        "Run [bold]spotdeck --provider jellyfin[/]!"
    )
    return 0


def cmd_auth(args: argparse.Namespace, cfg: AppConfig) -> int:
    provider = str(getattr(args, "service", "spotify") or "spotify").strip().lower()
    if provider == "audius":
        return _cmd_auth_audius(args, cfg)
    if provider == "local":
        return _cmd_auth_local(args, cfg)
    if provider == "youtube":
        return _cmd_auth_youtube(args, cfg)
    if provider == "subsonic":
        return _cmd_auth_subsonic(args, cfg)
    if provider == "jellyfin":
        return _cmd_auth_jellyfin(args, cfg)

    console.print(
        Panel.fit(
            "[bold #1DB954]SpotDeck · Zero-Infra Spotify PKCE Setup[/]\n\n"
            "1. Open [bold]https://developer.spotify.com/dashboard[/]\n"
            "2. Click [bold]Create app[/] (requires Spotify Premium)\n"
            f"3. Set Redirect URI to: [bold cyan]{cfg.redirect_uri}[/]\n"
            "4. Check [bold]Web API[/] and copy your [bold]Client ID[/] (no secret needed!)",
            border_style="#1DB954",
        )
    )

    client_id = (args.client_id or "").strip()
    if not client_id:
        existing = f" [{cfg.client_id}]" if cfg.client_id else ""
        entered = console.input(f"Paste your Spotify Client ID{existing}: ").strip()
        client_id = entered or cfg.client_id

    if not client_id:
        console.print("[red]No Client ID provided. Aborting.[/]")
        return 1

    cfg.client_id = client_id
    saved_path = save_config(cfg)
    console.print(f"[dim]Saved config to {saved_path}[/]")

    auth = SpotifyAuthManager(cfg.client_id, cfg.redirect_uri, cfg.token_path)
    try:
        auth.login_interactive(
            open_browser=not args.no_browser,
            on_url=lambda url: console.print(
                f"\nOpening browser for Spotify approval...\n[dim]If it doesn't open, paste this URL:\n{url}[/]\n"
            ),
        )
    except AuthError as exc:
        console.print(f"[bold red]Auth failed:[/] {exc}")
        return 1

    console.print(
        f"[bold #1DB954]Connected![/] Token cached securely at {cfg.token_path}.\n"
        "Run [bold]spotdeck[/] to launch the Terminal Cockpit!"
    )
    return 0


def cmd_ui(args: argparse.Namespace, cfg: AppConfig) -> int:
    from spotdeck.tui import SpotDeckApp

    db = HistoryDB(cfg.db_path)
    requested = str(getattr(args, "provider", "") or "").strip().lower()
    clients = _build_available_clients(cfg, demo=args.demo)

    if not clients:
        try:
            _build_client(cfg, demo=args.demo, provider=requested or cfg.active_provider)
        except AuthError as exc:
            console.print(Panel(str(exc), title="SpotDeck Setup Required", border_style="yellow"))
            return 1

    if requested and requested not in clients:
        try:
            _build_client(cfg, demo=args.demo, provider=requested)
        except AuthError as exc:
            console.print(Panel(str(exc), title="SpotDeck Setup Required", border_style="yellow"))
            return 1

    active_provider = (
        requested
        if requested in clients
        else (
            cfg.active_provider
            if cfg.active_provider in clients
            else next(iter(clients))
        )
    )
    client = clients[active_provider]

    if getattr(args, "theme", ""):
        cfg.theme = str(args.theme).strip()

    sp_client = clients.get("spotify")
    token_getter = sp_client.auth.get_access_token if isinstance(sp_client, SpotifyClient) else None
    app = SpotDeckApp(
        client=client,
        config=cfg,
        db=db,
        demo_mode=args.demo,
        start_flow=args.flow,
        start_speaker=getattr(args, "speaker", False),
        start_web_speaker=getattr(args, "web_speaker", False),
        token_getter=token_getter,
        clients=clients,
        active_provider=active_provider,
    )
    app.run()
    return 0


def cmd_daemon(args: argparse.Namespace, cfg: AppConfig) -> int:
    if args.install_service:
        interval = float(args.interval or cfg.daemon_poll_seconds)
        res = install_daemon_service(interval_seconds=interval)
        console.print(f"[bold #1DB954]{res.message}[/]" if res.enabled else f"[yellow]{res.message}[/]")
        return 0
    if args.uninstall_service:
        console.print(uninstall_daemon_service())
        return 0

    db = HistoryDB(cfg.db_path)
    try:
        client = _build_client(cfg, demo=args.demo, provider=_resolve_provider(args, cfg))
    except AuthError as exc:
        console.print(f"[red]{exc}[/]")
        return 1

    interval = float(args.interval or cfg.daemon_poll_seconds)
    tracker = ListeningTracker(
        db,
        skip_threshold_seconds=cfg.skip_threshold_seconds,
        skip_threshold_ratio=cfg.skip_threshold_ratio,
    )
    running = True

    def _stop(_signum: int, _frame: object) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    console.print(
        f"[bold #1DB954]SpotDeck tracker daemon running[/] "
        f"(poll={interval}s, db={cfg.db_path}). Press Ctrl+C to stop."
    )
    polls = 0
    while running:
        try:
            state = client.get_playback()
            committed = tracker.process_state(state)
            if committed:
                tag = "SKIP" if committed.skipped else "PLAY"
                console.print(
                    f"[{tag}] {committed.track_name} — {committed.artist_name} "
                    f"({committed.played_ms // 1000}s)"
                )
        except Exception as exc:
            console.print(f"[yellow]Poll warning:[/] {exc}")

        polls += 1
        if args.max_polls and polls >= args.max_polls:
            break
        for _ in range(int(max(1, interval * 2))):
            if not running:
                break
            time.sleep(0.5)

    flushed = tracker.flush()
    if flushed:
        console.print(f"[FLUSH] Saved final play: {flushed.track_name}")
    console.print("[dim]SpotDeck daemon stopped cleanly.[/]")
    return 0


def cmd_stats(args: argparse.Namespace, cfg: AppConfig) -> int:
    db = HistoryDB(cfg.db_path)
    if args.demo:
        db.seed_demo_data_if_empty()

    days = None if args.all else args.days
    prov_arg = str(getattr(args, "provider", "") or "").strip().lower()
    prov_filter = None if prov_arg in ("", "all") else prov_arg
    stats = db.get_stats(days=days, top_n=args.top, provider=prov_filter)
    window = "All Time" if days is None else f"Last {days} Days"
    if prov_filter:
        window = f"{window} · {get_provider_capabilities(prov_filter).label}"

    blocks = " ▁▂▃▄▅▆▇█"
    peak = max(stats.hourly_counts) if stats.hourly_counts else 0
    heatmap = "".join(
        blocks[min(len(blocks) - 1, round((c / peak) * (len(blocks) - 1)))] if (peak and c > 0) else "·"
        for c in stats.hourly_counts
    )
    services_line = ""
    if stats.provider_breakdown:
        svc_parts = [
            f"{get_provider_capabilities(p).label}: [bold]{cnt}[/] ({mins:.1f}m)"
            for p, cnt, mins in stats.provider_breakdown
        ]
        services_line = "\nServices: " + " · ".join(svc_parts)

    console.print(
        Panel.fit(
            f"[bold #1DB954]Own Your Wrapped · {window}[/]\n"
            f"Total Plays: [bold]{stats.total_plays}[/] "
            f"({stats.completed_plays} full · {stats.skipped_plays} skipped · {stats.skip_rate_pct}% skip rate)\n"
            f"Listening Time: [bold]{stats.total_minutes} min[/] ({stats.total_minutes / 60:.1f} hrs)\n"
            f"Unique Library: [bold]{stats.unique_tracks}[/] tracks · [bold]{stats.unique_artists}[/] artists\n"
            f"Listening Streak: [bold]{stats.current_streak_days}d[/] current · [bold]{stats.longest_streak_days}d[/] longest\n"
            f"Flow State Focus: [bold]{stats.flow_focus_sessions}[/] sessions ({stats.flow_focus_minutes} min)\n"
            f"24h Activity: [bold #1DB954]{heatmap}[/]  [dim](00..23h)[/]"
            f"{services_line}",
            border_style="#1DB954",
        )
    )

    if stats.top_tracks:
        t_table = Table(title="Top Tracks")
        t_table.add_column("#", style="dim", width=3)
        t_table.add_column("Track", style="bold")
        t_table.add_column("Artist", style="#1DB954")
        t_table.add_column("Plays", justify="right")
        t_table.add_column("Mins", justify="right")
        for i, (name, artist, plays, mins) in enumerate(stats.top_tracks, start=1):
            t_table.add_row(str(i), name, artist, str(plays), f"{mins:.1f}")
        console.print(t_table)

    if stats.top_artists:
        a_table = Table(title="Top Artists")
        a_table.add_column("#", style="dim", width=3)
        a_table.add_column("Artist", style="bold")
        a_table.add_column("Plays", justify="right")
        a_table.add_column("Mins", justify="right")
        for i, (artist, plays, mins) in enumerate(stats.top_artists, start=1):
            a_table.add_row(str(i), artist, str(plays), f"{mins:.1f}")
        console.print(a_table)

    if args.export:
        out_path = export_wrapped_html(stats, Path(args.export).expanduser().resolve())
        console.print(f"[bold #1DB954]Exported shareable Wrapped HTML:[/] {out_path}")

    return 0


def cmd_radio(args: argparse.Namespace, cfg: AppConfig) -> int:
    try:
        client = _build_client(cfg, demo=args.demo, provider=_resolve_provider(args, cfg))
    except AuthError as exc:
        console.print(f"[red]{exc}[/]")
        return 1

    seed_track = None
    if not args.query:
        pb = client.get_playback()
        seed_track = pb.track if pb else None
        if seed_track is None:
            console.print("[yellow]Nothing is playing right now — pass a song/artist name, e.g. `spotdeck radio \"Daft Punk\"`.[/]")
            return 1

    try:
        res = start_radio(
            client,
            track=seed_track,
            query=args.query or "",
            count=args.count,
            use_external=not args.demo,
            vibe_cfg=cfg.vibe,
        )
    except Exception as exc:
        console.print(f"[bold red]Radio error:[/] {exc}")
        return 1

    if res.mode == "spotify-station":
        console.print(f"[bold #1DB954]Spotify Radio started for:[/] {res.seed_label}")
    else:
        console.print(
            f"[bold #1DB954]Radio ({res.mode}) started for {res.seed_label}[/] "
            f"(queued {res.queued_count} tracks)."
        )
    return 0


def cmd_like(args: argparse.Namespace, cfg: AppConfig) -> int:
    try:
        client = _build_client(cfg, demo=args.demo, provider=_resolve_provider(args, cfg))
    except AuthError as exc:
        console.print(f"[red]{exc}[/]")
        return 1

    pb = client.get_playback()
    if not pb or not pb.track:
        console.print("[yellow]No track currently playing.[/]")
        return 1
    track = pb.track
    try:
        if args.remove:
            client.remove_saved_tracks([track.id])
            console.print(f"Removed '{track.name}' from Liked Songs.")
        else:
            client.save_tracks([track.id])
            console.print(f"[bold #1DB954]Saved ♥ '{track.name}' — {track.artist_display} to Liked Songs![/]")
    except Exception as exc:
        console.print(f"[bold red]Like error:[/] {exc}")
        return 1
    return 0


def cmd_vibe(args: argparse.Namespace, cfg: AppConfig) -> int:
    try:
        client = _build_client(cfg, demo=args.demo, provider=_resolve_provider(args, cfg))
    except AuthError as exc:
        console.print(f"[red]{exc}[/]")
        return 1

    seed = None
    try:
        st = client.get_playback()
        seed = st.track if st else None
    except Exception:
        pass

    res = generate_vibe_tracks(
        client,
        args.prompt,
        count=args.count,
        queue_tracks=args.queue,
        playlist_name=args.playlist or "",
        use_external=not args.demo,
        lastfm_api_key=cfg.vibe.lastfm_api_key,
        ollama_url=cfg.vibe.ollama_url,
        ollama_model=cfg.vibe.ollama_model,
        seed_track=seed,
    )
    table = Table(title=f"Vibe DJ · '{res.prompt}' ({res.engine})")
    table.add_column("#", style="dim", width=3)
    table.add_column("Track", style="bold")
    table.add_column("Artist", style="#1DB954")
    for idx, t in enumerate(res.tracks, start=1):
        table.add_row(str(idx), t.name, t.artist_display)
    console.print(table)
    if res.queued_count:
        console.print(f"[bold #1DB954]Queued {res.queued_count} tracks to Spotify![/]")
    if res.playlist_name:
        console.print(f"[bold #1DB954]Saved playlist:[/] {res.playlist_name}")
    return 0


def cmd_playlist(args: argparse.Namespace, cfg: AppConfig) -> int:
    try:
        client = _build_client(cfg, demo=args.demo, provider=_resolve_provider(args, cfg))
    except AuthError as exc:
        console.print(f"[red]{exc}[/]")
        return 1

    try:
        if args.action == "dedupe":
            res = deduplicate_playlist(client, args.source)
            console.print(
                f"[bold #1DB954]Deduplicated '{res.playlist_name}':[/] "
                f"removed {res.removed_count} duplicate(s), {res.unique_count} tracks kept."
            )
        elif args.action == "sort":
            sres = sort_playlist(client, args.source, by=args.by, reverse=args.desc)
            console.print(
                f"[bold #1DB954]Sorted '{sres.playlist_name}'[/] by {sres.sort_by} ({sres.track_count} tracks)."
            )
        elif args.action == "merge":
            if not args.other or not args.target:
                console.print("[red]`merge` requires --other <playlist> and --target <name>.[/]")
                return 1
            mres = merge_playlists(client, args.source, args.other, args.target)
            console.print(
                f"[bold #1DB954]Merged '{mres.source_a}' + '{mres.source_b}' -> '{mres.target_name}'[/] "
                f"({mres.total_unique_tracks} unique tracks)."
            )
    except Exception as exc:
        console.print(f"[bold red]Playlist tool error:[/] {exc}")
        return 1
    return 0


def cmd_flow(args: argparse.Namespace, cfg: AppConfig) -> int:
    try:
        client = _build_client(cfg, demo=args.demo, provider=_resolve_provider(args, cfg))
    except AuthError as exc:
        console.print(f"[red]{exc}[/]")
        return 1

    engine = FlowStateEngine(cfg.flow, client, db=HistoryDB(cfg.db_path))
    if args.action == "focus":
        st = engine.start_focus()
    elif args.action == "break":
        st = engine.start_break(long_break=args.long)
    else:
        st = engine.stop()
    console.print(f"[bold #1DB954]Flow State ({st.phase.value}):[/] {st.last_action}")
    return 0


def cmd_hook(args: argparse.Namespace, cfg: AppConfig) -> int:
    if args.event == "install-git":
        repo = Path(args.repo or ".").resolve()
        try:
            hook_path = install_git_post_commit_hook(repo)
            console.print(f"[bold #1DB954]Installed git post-commit hook:[/] {hook_path}")
            return 0
        except FileNotFoundError as exc:
            console.print(f"[red]{exc}[/]")
            return 1

    try:
        client = _build_client(cfg, demo=args.demo, provider=_resolve_provider(args, cfg))
    except AuthError as exc:
        console.print(f"[red]{exc}[/]")
        return 1

    msg = trigger_cli_hook(
        args.event,
        client,
        cfg,
        override_target=args.target or "",
        queue_only=args.queue,
    )
    console.print(msg)
    return 0


def cmd_archive(args: argparse.Namespace, cfg: AppConfig) -> int:
    src = args.source or cfg.archiver.source_playlist
    dst = args.target or cfg.archiver.archive_playlist

    if args.cron:
        console.print("[bold]Add this line to `crontab -e` for automatic Monday 09:00 backups:[/]")
        console.print(format_cron_line(source_name=src, archive_name=dst))
        return 0

    try:
        client = _build_client(cfg, demo=args.demo, provider=_resolve_provider(args, cfg))
        res = archive_playlist(client, src, dst, db=HistoryDB(cfg.db_path))
    except Exception as exc:
        console.print(f"[bold red]Archive error:[/] {exc}")
        return 1

    console.print(
        f"[bold #1DB954]Archived '{res.source_name}' -> '{res.archive_name}'[/] "
        f"(+{res.added_count} new, {res.skipped_duplicates} duplicates skipped, "
        f"{res.total_source_tracks} total source tracks)."
    )
    return 0


def cmd_speaker(args: argparse.Namespace, cfg: AppConfig) -> int:
    mgr = LibrespotManager(cfg.librespot)
    diag = mgr.diagnose()

    if args.action == "cmd":
        env = mgr.build_env()
        prefix = f"LD_LIBRARY_PATH={env['LD_LIBRARY_PATH']} " if "LD_LIBRARY_PATH" in env else ""
        console.print(prefix + " ".join(mgr.build_command(enable_oauth=args.oauth)))
        return 0

    if args.action == "login":
        console.print(
            Panel.fit(
                f"[bold #1DB954]Starting WSL Native Spotify Speaker ('{cfg.librespot.device_name}')[/]\n\n"
                "• A Spotify login URL will open in your Windows browser (or copy it from below).\n"
                "• [bold yellow]WSL2 tip:[/] If Windows says '127.0.0.1 refused' after approving, copy the\n"
                "  redirected URL from your browser address bar (`http://127.0.0.1:8889/login?code=...`)\n"
                "  and paste it right into this terminal + press Enter!\n"
                "• Once authorized, select [bold cyan]WSL-SpotDeck[/] in Spotify and audio will play from WSL.",
                border_style="#1DB954",
            )
        )
        try:
            return mgr.run_foreground()
        except FileNotFoundError as exc:
            console.print(f"[red]{exc}[/]")
            return 1

    if args.action == "start":
        ok, msg = mgr.start(enable_oauth=args.oauth)
        console.print(f"[bold #1DB954]{msg}[/]" if ok else f"[yellow]{msg}[/]")
        return 0 if ok else 1

    console.print(
        Panel.fit(
            f"[bold #1DB954]WSL Native Speaker Diagnostics[/]\n"
            f"WSL2: {'Yes' if diag.is_wsl else 'No'}  ·  WSLg Enabled: {'Yes' if diag.wslg_gui_enabled else 'No'}\n"
            f"PulseAudio Socket: {'Ready' if diag.pulse_socket_present else 'Not visible'}\n"
            f"Audio Engine: {diag.backend_engine or '[yellow]Not installed[/]'} ({diag.binary_path or '—'})\n"
            f"Speaker Auth Cached: {'Yes' if diag.credentials_cached else '[yellow]No — run `spotdeck speaker login` once[/]'}\n\n"
            f"[bold]Next step:[/]\n"
            f"  spotdeck speaker login   [dim]# first-time OAuth + live foreground speaker[/]\n"
            f"  spotdeck --speaker       [dim]# launch TUI with WSL speaker auto-started[/]",
            border_style="#1DB954",
        )
    )
    return 0


def cmd_webplayer(args: argparse.Namespace, cfg: AppConfig) -> int:
    token_getter = None
    if not args.demo:
        auth = SpotifyAuthManager(cfg.client_id, cfg.redirect_uri, cfg.token_path)
        if not cfg.client_id or not auth.has_token:
            console.print(
                "[yellow]Spotify is not connected yet. Run `spotdeck auth` first (or pass `--demo`).[/]"
            )
            return 1
        token_getter = auth.get_access_token

    srv = WebPlayerServer(
        token_getter=token_getter,
        port=int(args.port),
        demo_mode=args.demo,
    )
    _, msg = srv.start(open_browser=not args.no_browser)
    console.print(
        Panel.fit(
            f"[bold #1DB954]SpotDeck Web Speaker (Official Spotify DRM)[/]\n\n"
            f"URL: [bold cyan]{srv.url}[/]\n"
            "1. Click [bold]Activate Audio & Connect[/] in the browser tab.\n"
            "2. Control playback, synced lyrics & stats from [bold]spotdeck[/] in your terminal.\n"
            "Press Ctrl+C to stop.",
            border_style="#1DB954",
        )
    )
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        console.print(f"\n[dim]{srv.stop()}[/]")
    return 0


def build_parser() -> argparse.ArgumentParser:
    provider_choices = list(SUPPORTED_PROVIDERS)
    parser = argparse.ArgumentParser(
        prog="spotdeck",
        description="SpotDeck — Zero-infra Terminal Music Cockpit (Spotify, Audius, Radio, Local, YouTube, Archive, Subsonic & Jellyfin).",
    )
    parser.add_argument("--version", action="version", version=f"spotdeck {__version__}")
    parser.add_argument("--provider", choices=provider_choices, default="", help="Active music service")
    parser.add_argument("--demo", action="store_true", help="Run with offline interactive demo data")
    parser.add_argument("--flow", action="store_true", help="Start Flow State Pomodoro immediately")
    parser.add_argument("--theme", default="", help="Color theme (e.g. spotdeck, dracula, nord, ansi-dark)")
    parser.add_argument("--web-speaker", action="store_true", help="Start Web Speaker automatically")
    parser.add_argument("--speaker", action="store_true", help="Auto-start legacy WSL go-librespot speaker")

    sub = parser.add_subparsers(dest="command")

    p_ui = sub.add_parser("ui", help="Launch the Textual Terminal Cockpit (default)")
    p_ui.add_argument("--provider", choices=provider_choices, default="", help="Active music service")
    p_ui.add_argument("--demo", action="store_true", help="Run in offline demo mode")
    p_ui.add_argument("--flow", action="store_true", help="Start Flow State Pomodoro immediately")
    p_ui.add_argument("--theme", default="", help="Color theme (e.g. spotdeck, dracula, nord, ansi-dark)")
    p_ui.add_argument("--web-speaker", action="store_true", help="Start Web Speaker automatically")
    p_ui.add_argument("--speaker", action="store_true", help="Auto-start legacy WSL go-librespot speaker")

    p_auth = sub.add_parser("auth", help="Connect or configure a music service")
    p_auth.add_argument(
        "service",
        nargs="?",
        default="spotify",
        choices=["spotify", "audius", "local", "youtube", "subsonic", "jellyfin"],
        help="Service to configure (default: spotify)",
    )
    p_auth.add_argument("--client-id", default="", help="Spotify Developer Client ID")
    p_auth.add_argument("--handle", default="", help="Optional Audius public @handle")
    p_auth.add_argument("--api-key", default="", help="API key (Audius / YouTube / Jellyfin)")
    p_auth.add_argument("--music-dir", default="", help="Local music folder path (colon-separated for multiple)")
    p_auth.add_argument("--server-url", default="", help="Subsonic/Navidrome or Jellyfin server URL")
    p_auth.add_argument("--username", default="", help="Server username (Subsonic / Jellyfin)")
    p_auth.add_argument("--password", default="", help="Server password (Subsonic / Jellyfin)")
    p_auth.add_argument("--user-id", default="", help="Optional Jellyfin user ID")
    p_auth.add_argument("--no-browser", action="store_true", help="Print URL instead of opening browser")

    p_daemon = sub.add_parser("daemon", help="Run headless SQLite listening tracker daemon")
    p_daemon.add_argument("--provider", choices=provider_choices, default="")
    p_daemon.add_argument("--interval", type=float, default=None, help="Poll interval in seconds")
    p_daemon.add_argument("--max-polls", type=int, default=0, help="Stop after N polls (0 = run forever)")
    p_daemon.add_argument("--install-service", action="store_true", help="Install systemd --user auto-start service")
    p_daemon.add_argument("--uninstall-service", action="store_true", help="Remove systemd --user service")
    p_daemon.add_argument("--demo", action="store_true", help="Poll demo playback")

    p_stats = sub.add_parser("stats", help="Show 'Own Your Wrapped' local SQLite analytics")
    p_stats.add_argument("--provider", choices=["all", *provider_choices], default="all", help="Filter stats by service")
    p_stats.add_argument("--days", type=int, default=30, help="Lookback window in days")
    p_stats.add_argument("--all", action="store_true", help="Show all-time stats")
    p_stats.add_argument("--top", type=int, default=8, help="Number of top tracks/artists")
    p_stats.add_argument("--export", default="", help="Export shareable HTML Wrapped report to path")
    p_stats.add_argument("--demo", action="store_true", help="Seed sample plays if DB is empty")

    p_radio = sub.add_parser("radio", help="Go to Radio (station URI + DIY Seed Radio fallback)")
    p_radio.add_argument("query", nargs="?", default="", help="Optional track/artist seed (defaults to currently playing)")
    p_radio.add_argument("--provider", choices=provider_choices, default="")
    p_radio.add_argument("--count", type=int, default=8, help="Tracks to queue if DIY fallback runs")
    p_radio.add_argument("--demo", action="store_true")

    p_like = sub.add_parser("like", help="Save/remove currently playing track in Liked Songs")
    p_like.add_argument("--provider", choices=provider_choices, default="")
    p_like.add_argument("--remove", action="store_true", help="Remove from Liked Songs instead of saving")
    p_like.add_argument("--demo", action="store_true")

    p_vibe = sub.add_parser("vibe", help="DIY Mood/Vibe Queue DJ (ListenBrainz/Last.fm/Ollama)")
    p_vibe.add_argument("prompt", help="Mood or vibe description (e.g. 'lofi coding')")
    p_vibe.add_argument("--provider", choices=provider_choices, default="")
    p_vibe.add_argument("--count", type=int, default=6, help="Number of tracks (1-20)")
    p_vibe.add_argument("--queue", action="store_true", help="Add discovered tracks to queue")
    p_vibe.add_argument("--playlist", default="", help="Save discovered tracks to a new playlist")
    p_vibe.add_argument("--demo", action="store_true")

    p_pl = sub.add_parser("playlist", help="Playlist power-tools (dedupe, sort, merge)")
    p_pl.add_argument("action", choices=["dedupe", "sort", "merge"])
    p_pl.add_argument("source", help="Source playlist name or ID")
    p_pl.add_argument("--provider", choices=provider_choices, default="")
    p_pl.add_argument("--by", default="release_date", choices=["release_date", "artist", "name", "duration"])
    p_pl.add_argument("--desc", action="store_true", help="Sort descending")
    p_pl.add_argument("--other", default="", help="Second playlist name/ID for merge")
    p_pl.add_argument("--target", default="", help="Target playlist name for merge")
    p_pl.add_argument("--demo", action="store_true")

    p_flow = sub.add_parser("flow", help="Trigger Flow State focus/break playlist switch")
    p_flow.add_argument("action", choices=["focus", "break", "stop"])
    p_flow.add_argument("--provider", choices=provider_choices, default="")
    p_flow.add_argument("--long", action="store_true", help="Use long break duration")
    p_flow.add_argument("--demo", action="store_true")

    p_hook = sub.add_parser("hook", help="Trigger dev/git hooks (build-pass, build-fail, commit, install-git)")
    p_hook.add_argument("event", help="Hook event name or 'install-git'")
    p_hook.add_argument("--provider", choices=provider_choices, default="")
    p_hook.add_argument("--target", default="", help="Override playlist/track name or URI")
    p_hook.add_argument("--queue", action="store_true", help="Add track to queue instead of interrupting")
    p_hook.add_argument("--repo", default=".", help="Git repo path for install-git")
    p_hook.add_argument("--demo", action="store_true")

    p_arch = sub.add_parser("archive", help="Archive Discover Weekly (or any playlist) without duplicates")
    p_arch.add_argument("--provider", choices=provider_choices, default="")
    p_arch.add_argument("--source", default="", help="Source playlist name or ID")
    p_arch.add_argument("--target", default="", help="Target archive playlist name or ID")
    p_arch.add_argument("--cron", action="store_true", help="Print Monday 09:00 crontab entry")
    p_arch.add_argument("--demo", action="store_true")

    p_wp = sub.add_parser("webplayer", help="Run standalone Official-DRM SpotDeck Web Speaker")
    p_wp.add_argument("--port", type=int, default=8890, help="Local port (default 8890)")
    p_wp.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    p_wp.add_argument("--demo", action="store_true", help="Preview Web Speaker page in demo mode")

    p_spk = sub.add_parser("speaker", help="Run/check legacy WSL Spotify speaker (go-librespot)")
    p_spk.add_argument("action", nargs="?", default="status", choices=["status", "login", "start", "cmd"])
    p_spk.add_argument("--oauth", action="store_true", help="Include OAuth flag (for Rust librespot)")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config()

    cmd = args.command
    if cmd is None or cmd == "ui":
        return cmd_ui(args, cfg)
    if cmd == "auth":
        return cmd_auth(args, cfg)
    if cmd == "daemon":
        return cmd_daemon(args, cfg)
    if cmd == "stats":
        return cmd_stats(args, cfg)
    if cmd == "radio":
        return cmd_radio(args, cfg)
    if cmd == "like":
        return cmd_like(args, cfg)
    if cmd == "vibe":
        return cmd_vibe(args, cfg)
    if cmd == "playlist":
        return cmd_playlist(args, cfg)
    if cmd == "flow":
        return cmd_flow(args, cfg)
    if cmd == "hook":
        return cmd_hook(args, cfg)
    if cmd == "archive":
        return cmd_archive(args, cfg)
    if cmd == "speaker":
        return cmd_speaker(args, cfg)
    if cmd == "webplayer":
        return cmd_webplayer(args, cfg)

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
