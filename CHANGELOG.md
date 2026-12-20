# Changelog

All notable changes to **SpotDeck** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
