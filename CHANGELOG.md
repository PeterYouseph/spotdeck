# Changelog

All notable changes to **SpotDeck** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Multi-Service Architecture & 7 Additional Music Sources** (rebranded to **Terminal Music Cockpit**):
  - **Free / Zero-Login Sources:** **Audius** (`api.audius.co/v1`), **Radio Browser** (40k+ live stations worldwide), **Local Music Folder** (`~/Music` MP3/FLAC/OGG/M4A/WAV with HTTP `Range` streaming), and **Internet Archive** (`archive.org` live concerts, DJ sets & netlabels).
  - **Connected / Self-Hosted Sources:** **YouTube** (Data API v3 + Official IFrame Player in Web Speaker), **Subsonic / OpenSubsonic / Navidrome**, and **Jellyfin**, plus interactive `spotdeck auth <service>` setup commands.
  - **Adaptive Per-Service UX/UI (`ProviderCapabilities`)**: Dynamic accent badges, service-aware search placeholders, playlists headers, context buttons (*Album / Artist / Tag / Channel / Tracks*), live-stream mode for Radio Browser (`● LIVE`, guarded Seek/Shuffle/Repeat/Lyrics), and shared `DirectAudioClientBase` supporting Web Speaker + optional local `mpv`.
- **Multi-Provider SQLite Wrapped (`history.db`)**:
  - Automatic idempotent `provider` column migration & backfill from `track_uri`, canonical cross-service track linking by normalized `(track_name, artist_name)`, per-service Wrapped filtering (`#stats-provider-select` & `spotdeck stats --provider`), `Service` column in Recently Logged Plays, and **Music Services Breakdown** in TUI, CLI, and HTML Wrapped exports.

### Fixed
- **Spotify 2026 Like / Unlike (`403 Forbidden`)**: Migrated `check_saved_tracks`, `save_tracks`, and `remove_saved_tracks` from deprecated `/me/tracks` endpoints to the 2026 unified `/me/library` and `/me/library/contains` endpoints (with `404` fallback and accurate non-scope `403` error reporting).
- **Up Next Queue Truncated to 1 Track**: Separated cached `/me/player/queue` lookahead (`_api_queue`) from Web Playback SDK's 1–2 track `next_tracks` buffer, added debounced queue refreshes on Web Speaker track changes & queue actions, wrapped `#queue-content` in `VerticalScroll` with single-line ellipsis truncation, and expanded display up to 20 tracks.
- **Web Speaker Volume Snapping Back to `80%`**: Tracked actual Web Speaker volume across heartbeats via `player.getVolume()` and server-side command updates instead of hardcoding `volume_percent=80`.
- **Slow Unpause After Pausing in Web Speaker**: Replaced `350ms` `setInterval` command polling (which Chrome/Edge aggressively throttles in paused background tabs) with instant Server-Sent Events (`GET /api/events`) push, added stale SDK session recovery (`transferHere()` when `getCurrentState()` is null), and added optimistic play/pause UI updates.

## [0.3.4] - 2026-12-20

### Improved
- **Responsive TUI Across Terminal Sizes (`60×20` → `180×50+`)**:
  - Added live `on_resize` breakpoints (`-narrow` `< 102` cols, `-ultra-narrow` `< 76` cols, `-short` `< 34` rows) so SpotDeck adapts cleanly from compact split panes (`60×30`, `80×24`) to laptops (`100×30`) and wide desktops (`124×42+`).
  - Added dynamic album-art / visual-mode scaling (`26×10` desktop → `20×8` medium → `14×5` compact → auto-hidden below 21 rows), 1-row borderless buttons on short terminals, fluid `1fr` playback/action controls, and vertically stacked Cockpit & Wrapped tables on narrow terminals.
  - Wrapped the Cockpit left column, Library tab, and Wrapped tab in `VerticalScroll` containers and tightened `TabbedContent` / `TabPane` sizing to eliminate outer screen scrollbars and keep every control reachable on small windows.
  - Added multi-size + `ansi-dark` / `ansi-light` responsive regression tests (`test_tui_responsive_breakpoints_resize_and_ansi_small_terminals`).

## [0.3.3] - 2026-12-20

### Fixed
- **Per-Bucket 429 Cooldown Isolation**: Spotify applies Dev Mode `QUOTA_EXCEEDED` limits per endpoint group (`player` vs `playlists` vs `library` vs `search`). Split `SpotifyClient`'s cooldown tracker into independent endpoint buckets so a `/me/player` cooldown no longer blocks Playlists, Liked Songs, Search, or Album browsing.
- **Zero-Quota Local Web Speaker Playback Controls**: Added a local nonce-protected command bridge (`GET /api/commands`) between the TUI and Spotify's browser Web Playback SDK. When Web Speaker is active, Play/Pause, Next, Previous, Seek, and Volume execute directly in the SDK with **0 `/me/player` Web API calls**, periodic `/me/player` polling is skipped completely, and `SpotDeck Web Speaker` is populated into the device dropdown locally.
- **Safe Live Poll Floor**: Enforced a minimum `8.0s` live polling interval (default `12.0s`) so older `config.toml` files (`3.0s`) cannot silently exhaust daily `/me/player` quotas.

## [0.3.2] - 2026-12-20

### Fixed
- **Spotify HTTP `429 Too Many Requests` Prevention & Cooldown Circuit Breaker**:
  - `SpotifyClient` now honors the full `Retry-After` duration via a global cooldown timer (`_rate_limited_until`) instead of retrying short-sleeps that re-armed Spotify's 429 penalty window. All requests during cooldown are blocked locally with a live status countdown.
  - Streamed full live playback state (`current_track`, play/pause, progress, shuffle, repeat, and `next_tracks`, debounced 200ms) locally from the **Official-DRM Web Speaker** SDK — cutting Web Speaker Spotify Web API traffic by >90% and stopping `player_state_changed` heartbeat bursts from triggering polls.
  - Raised default poll interval to `8.0s`, added adaptive idle slowdown (`16s` when paused/idle), staggered startup playlist loading, and eliminated double-polling after playback actions.

## [0.3.1] - 2026-12-20

### Fixed
- **First-Time Playlist / Track Playback (`404 No active device`)**: Added automatic device resolution (`_resolve_target_device_id` + `_play_with_device_fallback`) so clicking Play on a playlist, track, or Radio works immediately even when no Spotify device is actively playing yet (automatically targeting an idle Web Speaker or available Spotify Connect device).

### Performance
- **~70% Lower Spotify API Load & Zero Overlapping Poll Storms**: Added strict in-flight poll coalescing (`_poll_in_flight` / `_poll_pending`), reduced steady-state polling (`get_devices` every ~20s, `get_queue` on track changes / actions / ~16s instead of every 3s), and raised default poll interval from `3.0s` to `4.0s` to prevent Spotify `429` throttling.
- **Non-Blocking Startup & Track Transitions**: Startup now fetches playback and playlists concurrently (`asyncio.gather`), and track extras (album art download, liked check, LRCLIB lyrics) run concurrently in a detached background task so slow LRCLIB requests never freeze the UI or keypresses.
- **Zero Main-Thread Redraw Waste**: Added dirty-checking on `#lyrics-content` and `#time-label`, skipped Cockpit animations when viewing other tabs, moved `vinyl`/`canvas` first-frame generation off the main UI thread, and enabled persistent `httpx.Client` connection pooling in `LyricsProvider`, `AlbumArtRenderer`, and `SpotifyClient`.

## [0.3.0] - 2026-12-20

### Added
- **Go to Radio (`g` / `spotdeck radio` / Tab 2 Playlist & Track Radio)**: Launches Spotify Song/Playlist Radio via `spotify:station:` URIs and automatically falls back to **DIY Seed Radio** (MusicBrainz / Last.fm / Ollama + Spotify Search) when station URIs aren't accepted on an account or device.
- **Spotify Track & Library Actions**:
  - **Like / Unlike (`h` / `♥` button / `spotdeck like`)**: Live saved-track indicator with `user-library-modify` scope and a **Liked Songs** button in Tab 2 (`GET /me/tracks`).
  - **Go to Album (`o` / `Album` button)**: Inspect and play all tracks from the current track's album (`GET /albums/{id}`).
  - **Add to Playlist (`+ Playlist`)**: Add the active or highlighted track directly into any selected playlist in Tab 2.
  - **Copy Share Link (`c` / `Copy` button)**: Copies `https://open.spotify.com/track/{id}` across WSL (`clip.exe`), Linux (`wl-copy`/`xclip`/`xsel`), macOS (`pbcopy`), and Windows.
- **Animated Terminal Visual Modes (`v` / Tab 4 Appearance picker)**:
  - Cycle between **Album Art**, **Animated Vinyl** (spinning record + rotating specular sheen + album-palette glow), **Full-Panel Truecolor Spectrum Visualizer**, and **Animated Canvas (GIF)** (renders real looping `.gif` canvases from `~/.local/share/spotdeck/canvases/<track_id>.gif` or falls back to a procedural album-palette plasma animation).

## [0.2.2] - 2026-12-20

### Fixed
- **Web Speaker Infinite Tab Loop (`spotdeck --web-speaker`)**: Replaced non-atomic `_updating_*` boolean guards on `Select` widgets with Textual's `with select.prevent(Select.Changed):`, initialized `#audio-mode-select` to match `--web-speaker`, and made `WebPlayerServer.start()` strictly idempotent so it never opens duplicate browser tabs.
- **Up Next Queue Sync on Web Speaker & Track Changes**:
  - Eliminated phantom `transfer_playback` calls previously triggered on device list refreshes by skipping unchanged device updates under `prevent(Select.Changed)`.
  - Streamed live `state.track_window.next_tracks` directly from Spotify's Web Playback SDK to SpotDeck via `/api/status` so the Up Next queue updates immediately when tracks change on the Web Speaker.
  - Added delayed post-action queue re-polls (`0.7s`) after skips/plays, filtered stale current-track entries, and rendered queue rows with `rich.text.Text` so titles containing `[Live]` / `[Remix]` display literally.

## [0.2.1] - 2026-12-20

### Fixed
- **ANSI Theme Crash (`ValueError: range() arg 3 must not be zero`)**: Fixed compact playback button sizing under Textual's `ansi-dark` and `ansi-light` themes (where extra button borders previously reduced content width to `0`), and migrated TUI CSS to Textual theme variables (`$background`, `$surface`, `$panel`, `$primary`, `$text`, `$text-muted`) with a registered signature `spotdeck` default theme.

### Added
- **Easy Theme Switching & Persistence**: Press `t` anywhere in the TUI to cycle themes, pick any theme from the **Appearance & Color Theme** dropdown in Tab 4, or launch with `spotdeck --theme <name>`. Your chosen theme is saved automatically to `~/.config/spotdeck/config.toml`.
- **Cross-Platform Docs & CI**: Added Supported Platforms matrix (Linux distros, WSL2, macOS, Windows) to `README.md` and expanded CI to test on both Linux (`ubuntu-latest`) and macOS (`macos-latest`).

## [0.2.0] - 2026-12-20

### Added
- **Cockpit Power Controls**: Keyboard seek (`[`/`]` ±10s), Shuffle (`s`), Repeat cycle (`l`), Fullscreen Karaoke mode (`k`), playback-reactive Unicode audio visualizer strip, and Markdown lyric quote bookmarking (`b` → `~/.local/share/spotdeck/quotes.md`).
- **Search & Playlist Keyboard Flow**: Press `Enter` on any search result or playlist row to play immediately, or `a` to queue highlighted tracks.
- **Auto-Select Official Web Speaker**: Automatically detects Web Playback SDK `ready` heartbeats and transfers playback smoothly.
- **DIY Mood/Vibe Auto-Queue DJ** (`spotdeck vibe` & Tab 2): Free replacement for Spotify's removed `/recommendations` supporting MusicBrainz tags, optional Last.fm similar tracks, optional local Ollama LLMs, and built-in vibe expansions.
- **Shareable "Own Your Wrapped" HTML Export** (`spotdeck stats --export wrapped.html` & Tab 3 button): XSS-safe, self-contained dark-mode Wrapped dashboard with 24h bar chart and skip-rate badge.
- **Playlist Power-Tools** (`spotdeck playlist dedupe|sort|merge` & Tab 4 buttons): Deduplicate, sort by release date/artist/name/duration, or merge playlists using 2026 `/playlists/{id}/items` endpoints.
- **WSL `systemd --user` Daemon Installer**: `spotdeck daemon --install-service` / `--uninstall-service` for auto-starting the local SQLite tracker on boot.
- **Spotify API Resilience**: Automatic HTTP `429 Too Many Requests` `Retry-After` backoff with bounded retries.
- **Open-Source Tooling**: Ruff linting + Mypy type-checking in CI, tag-triggered GitHub Release build workflow, issue/PR templates, and `scripts/capture_screenshots.py`.

## [0.1.0] - 2026-12-20

### Added
- **Terminal Music Cockpit TUI** (`spotdeck`): Truecolor Unicode half-block album art, playback controls, progress bar, Up Next queue, device switcher, and keyboard-driven search & playlist browsing.
- **Synced Karaoke Lyrics**: Live LRC-timed lyrics via free [LRCLIB](https://lrclib.net) API with local JSON disk caching.
- **Dual Audio Output Modes (UI-selectable)**:
  - *Remote Control Mode*: Control Spotify on Windows, Web, or mobile devices.
  - *Official-DRM Web Speaker* (`spotdeck webplayer` / `spotdeck --web-speaker` / `w` key): Local Spotify Web Playback SDK bridge protected by per-session CSRF nonce and local IP allowlist.
  - *Advanced `go-librespot` helper* (`spotdeck speaker`).
- **24/7 Local Listening Tracker ("Own Your Wrapped")**: SQLite play & skip tracking (`spotdeck daemon` and TUI), streaks, 24-hour activity heatmap, and top tracks/artists (`spotdeck stats`).
- **Toggleable Flow State Auto-DJ & Dev Hooks**: Pomodoro focus/break playlist switcher (`f` key, `spotdeck flow`) and CLI/Git hooks (`spotdeck hook`, `spotdeck hook install-git`).
- **Weekly Playlist Archiver**: Deduplicated playlist snapshots (`spotdeck archive`, `spotdeck archive --cron`).
- **Zero-Infra PKCE OAuth**: Loopback authentication (`http://127.0.0.1:8888/callback`) with WSL2 browser launch and paste-URL fallback (`spotdeck auth`).
- **Offline Demo Mode**: Full TUI & CLI preview via `--demo` without Spotify credentials.
- **Automated Test Suite & CI**: 11 unit/integration/Textual Pilot tests plus GitHub Actions CI.
