# SpotDeck

[![CI](https://github.com/PeterYouseph/spotdeck/actions/workflows/ci.yml/badge.svg)](https://github.com/PeterYouseph/spotdeck/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-1DB954.svg)](LICENSE)

Zero-infrastructure **WSL2 Terminal Spotify Cockpit** built for Spotify Premium (2026 Web API compliant).

<p align="center">
  <img src="docs/screenshots/spotdeck-demo.gif" alt="SpotDeck Terminal UI Demo" width="900" />
</p>

## Screenshots

| 1 · Cockpit (Album Art, Synced Lyrics & Audio Mode) | 2 · Search & Playlists |
| :---: | :---: |
| ![Cockpit](docs/screenshots/01-cockpit.png) | ![Search and Playlists](docs/screenshots/02-search.png) |
| **3 · Own Your Wrapped (Local SQLite Stats)** | **4 · Flow State Pomodoro & Official Web Speaker** |
| ![Own Your Wrapped](docs/screenshots/03-wrapped.png) | ![Flow State and Tools](docs/screenshots/04-flow-and-tools.png) |

## Features
- **Terminal Cockpit TUI (`spotdeck`)**: Truecolor Unicode album art, playback controls, device switcher, live synced karaoke lyrics via free [LRCLIB](https://lrclib.net), Up Next queue, and keyboard search/playlist browsing.
- **24/7 Local Listening Tracker ("Own Your Wrapped")**: Logs every track play & skip into a local SQLite database (`~/.local/share/spotdeck/history.db`) from either the TUI or a headless daemon (`spotdeck daemon`). Includes skip rate, streaks, 24h activity heatmap, and top tracks/artists (`spotdeck stats`).
- **Toggleable Flow State Auto-DJ**: Optional Pomodoro timer (press `f` in the TUI) that auto-switches your Spotify playlist/volume between Focus and Break phases, plus CLI/Git hooks (`spotdeck hook build-pass`, `spotdeck hook install-git`).
- **Weekly Playlist Archiver**: Deduplicated playlist snapshots (e.g., `Discover Weekly` → `Discover Weekly Archive`) via `spotdeck archive` or cron (`spotdeck archive --cron`).
- **Remote-Control First + Optional WSL Native Audio**: Works out of the box controlling Spotify on Windows/phone, with built-in diagnostics & launcher for `librespot` on WSLg (`spotdeck speaker`).

## Installation

Requires **Python 3.11+** and a **Spotify Premium** account (zero paid servers or databases).

```bash
git clone https://github.com/PeterYouseph/spotdeck.git
cd spotdeck

# Using uv (recommended)
uv sync
uv run spotdeck --demo

# Or using standard pip / venv
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
spotdeck --demo
```

## Quick Start

### 1. Try Immediately (Offline Demo Mode)
```bash
spotdeck --demo
```

### 2. Connect Your Real Spotify Premium Account ($0, ~2 mins)
1. Go to https://developer.spotify.com/dashboard and click **Create app**.
2. Add Redirect URI: `http://127.0.0.1:8888/callback`
3. Check **Web API** and **Web Playback SDK**, save, and copy your **Client ID** (PKCE needs no Client Secret).
4. Run:
   ```bash
   spotdeck auth
   spotdeck
   ```

> **Privacy & Security:** Your Client ID (`~/.config/spotdeck/config.toml`), OAuth token (`~/.local/share/spotdeck/token.json`, `0600`), and SQLite history (`~/.local/share/spotdeck/history.db`) are stored strictly outside this repository and excluded via `.gitignore`.

### 3. Audio Output Modes (Selectable Right Inside the TUI!)
In **Tab 1 (Cockpit)** or **Tab 4 (Flow & Tools)** — or by pressing `w` — you can switch between:
- **Remote Control Mode:** Control official Spotify on Windows Desktop, `open.spotify.com`, or your phone.
- **Web Speaker (Official DRM):** Starts an embedded local server (`http://127.0.0.1:8890/`) using Spotify's official **Web Playback SDK** — click *Activate Audio* once in the browser tab and minimize it while controlling everything from WSL. (Or launch directly with `spotdeck --web-speaker` or standalone `spotdeck webplayer`.)
- **Advanced `go-librespot`:** Still available via `spotdeck speaker login` for accounts not restricted by Spotify's `code 1` DRM check.

## Useful CLI Commands
```bash
spotdeck                              # Launch Terminal Cockpit TUI
spotdeck --web-speaker                # Launch TUI + Official-DRM Web Speaker
spotdeck webplayer                    # Run standalone Official-DRM Web Speaker
spotdeck --demo                       # Try full TUI with demo playback & lyrics
spotdeck daemon                       # Background SQLite listening tracker
spotdeck stats --days 30              # Terminal 'Own Your Wrapped' report
spotdeck flow focus                   # Switch to focus playlist
spotdeck hook build-pass              # Trigger configured hook track/playlist
spotdeck hook install-git .           # Auto-trigger hook on git commit
spotdeck archive                      # Snapshot Discover Weekly -> Archive
spotdeck archive --cron               # Print Monday 9am cron job
```

## Keybindings (Inside TUI)
| Key | Action |
| --- | --- |
| `Space` | Play / Pause |
| `n` / `p` | Next / Previous track |
| `+` / `-` | Volume up / down |
| `/` | Jump to Search |
| `f` | Toggle Flow State Pomodoro |
| `1` `2` `3` `4` | Switch tabs (Cockpit / Search / Stats / Flow & Tools) |
| `r` | Refresh |
| `w` | Toggle Official-DRM Web Speaker |
| `q` | Quit |

## Contributing & Versioning

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).
SpotDeck follows [Semantic Versioning](https://semver.org/) and [Conventional Commits](https://www.conventionalcommits.org/).

## License

Released under the [MIT License](LICENSE).
