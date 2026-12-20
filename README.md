# SpotDeck

[![CI](https://github.com/PeterYouseph/spotdeck/actions/workflows/ci.yml/badge.svg)](https://github.com/PeterYouseph/spotdeck/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-1DB954.svg)](LICENSE)

Zero-infrastructure **Terminal Spotify Cockpit** for **Linux, WSL2, macOS, and Windows** — built for Spotify Premium (2026 Web API compliant).

<p align="center">
  <img src="docs/screenshots/spotdeck-demo.gif" alt="SpotDeck Terminal UI Demo" width="900" />
</p>

## Supported Platforms

SpotDeck is written in pure Python (`>=3.11`) with zero OS-locked dependencies. It works natively across Linux distributions as well as WSL2, macOS, and Windows:

| Platform | TUI, Lyrics, Vibe DJ & SQLite Wrapped | Official-DRM Web Speaker & Remote Control | Background Auto-Start & Cron |
| --- | :---: | :---: | --- |
| **Linux** (Ubuntu, Debian, Fedora, Arch, openSUSE, NixOS, etc.) | Full | Full (Chrome / Firefox / Brave / Edge) | `systemd --user` (`--install-service`) & `cron` |
| **Windows WSL2** (Ubuntu & other WSL distros) | Full | Full (automatic WSL2 loopback & Windows browser bridge) | `systemd --user` (when enabled in `/etc/wsl.conf`) & `cron` |
| **macOS** | Full | Full | Run `spotdeck daemon` via `launchd` / `tmux` & `cron` |
| **Windows (Native)** | Full (Windows Terminal recommended) | Full | Run `spotdeck daemon` in a terminal / Task Scheduler |

> **Linux Tip:** On native Linux distros (Ubuntu, Fedora, Arch, etc.), `127.0.0.1` OAuth callbacks, browser opening, `systemd --user`, and `cron` work directly out of the box with zero extra configuration. For **Official-DRM Web Speaker**, make sure DRM/Widevine playback is enabled in your browser settings (enabled by default in Chrome/Edge; toggle *"Play DRM-controlled content"* in Firefox if needed).

## Screenshots

| 1 · Cockpit (Album Art, Synced Lyrics & Audio Mode) | 2 · Search & Playlists |
| :---: | :---: |
| ![Cockpit](docs/screenshots/01-cockpit.png) | ![Search and Playlists](docs/screenshots/02-search.png) |
| **3 · Own Your Wrapped (Local SQLite Stats)** | **4 · Flow State Pomodoro & Official Web Speaker** |
| ![Own Your Wrapped](docs/screenshots/03-wrapped.png) | ![Flow State and Tools](docs/screenshots/04-flow-and-tools.png) |

## Features
- **Terminal Cockpit TUI (`spotdeck`)**: Truecolor album art with **4 animated visual modes (`v`)** (*Album Art*, *Animated Vinyl*, *Full Visualizer*, and *Animated GIF Canvas* from `~/.local/share/spotdeck/canvases/`), playback controls, seek (`[`/`]`), shuffle (`s`), repeat (`l`), fullscreen karaoke (`k`), synced lyrics via free [LRCLIB](https://lrclib.net), and Up Next queue.
- **Go to Radio & Track Actions**: Start Song/Playlist Radio (`g` / `spotdeck radio`, with automatic DIY Seed Radio fallback), Like/Unlike (`h` / `♥`), browse Liked Songs, Go to Album (`o`), Add to Playlist, Copy Share Link (`c`), and bookmark lyric quotes (`b`).
- **DIY Mood/Vibe Auto-Queue DJ (`spotdeck vibe`)**: Zero-cost replacement for Spotify's removed `/recommendations` using MusicBrainz tags, optional Last.fm or local Ollama, and built-in mood seeds.
- **24/7 Local Listening Tracker ("Own Your Wrapped")**: Logs every play & skip into local SQLite (`~/.local/share/spotdeck/history.db`) from the TUI or a `systemd --user` background daemon (`spotdeck daemon --install-service`), with terminal stats and shareable **HTML Wrapped export** (`spotdeck stats --export wrapped.html`).
- **Toggleable Flow State Auto-DJ**: Optional Pomodoro timer (`f`) that auto-switches your Spotify playlist/volume between Focus and Break phases, plus CLI/Git hooks (`spotdeck hook build-pass`, `spotdeck hook install-git`).
- **Playlist Archiver & Power-Tools**: Deduplicated weekly snapshots (`spotdeck archive`) plus in-place `dedupe`, `sort`, and `merge` (`spotdeck playlist`).
- **Dual Audio Modes & Themes**: Switch between **Remote Control** and the embedded **Official-DRM Web Speaker** (`w`), and cycle 22+ themes (`t`, persisted in `config.toml`).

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
spotdeck                                       # Launch Terminal Cockpit TUI
spotdeck --web-speaker                         # Launch TUI + Official-DRM Web Speaker
spotdeck webplayer                             # Run standalone Official-DRM Web Speaker
spotdeck --demo                                # Try full TUI with demo playback & lyrics
spotdeck radio                                 # Start Radio from the currently playing track
spotdeck like                                  # Save currently playing track to Liked Songs
spotdeck vibe "lofi coding" --queue            # Auto-queue tracks matching a mood/vibe
spotdeck daemon                                # Background SQLite listening tracker
spotdeck daemon --install-service              # Auto-start tracker via systemd --user
spotdeck stats --days 30 --export wrapped.html # Terminal stats + shareable Wrapped HTML
spotdeck flow focus                            # Switch to focus playlist
spotdeck hook build-pass                       # Trigger configured hook track/playlist
spotdeck hook install-git .                    # Auto-trigger hook on git commit
spotdeck playlist dedupe "Discover Weekly"     # Remove duplicate tracks from a playlist
spotdeck playlist sort "My Mix" --by artist    # Sort a playlist by release_date/artist/name
spotdeck archive                               # Snapshot Discover Weekly -> Archive
spotdeck archive --cron                        # Print Monday 9am cron job
```

## Keybindings (Inside TUI)
| Key | Action |
| --- | --- |
| `Space` | Play / Pause |
| `n` / `p` | Next / Previous track |
| `[` / `]` | Seek -10s / +10s |
| `s` / `l` | Toggle Shuffle / Cycle Repeat (`off` → `all` → `track`) |
| `+` / `-` | Volume up / down |
| `k` | Toggle Fullscreen Synced Karaoke Lyrics |
| `v` | Cycle Visual Mode (*Album Art* / *Animated Vinyl* / *Full Visualizer* / *GIF Canvas*) |
| `g` | Go to Radio (Song / Playlist Radio with DIY Seed fallback) |
| `h` | Like / Unlike (`♥`) track |
| `o` / `c` | Go to Album / Copy Spotify Share Link |
| `b` | Bookmark active lyric quote + timestamp to `quotes.md` |
| `/` | Jump to Search (`Enter` plays row, `a` adds to queue) |
| `f` | Toggle Flow State Pomodoro |
| `w` | Toggle Official-DRM Web Speaker |
| `t` | Cycle Color Theme (auto-saved; full picker in Tab 4 or `--theme`) |
| `1` `2` `3` `4` | Switch tabs (Cockpit / Search / Stats / Flow & Tools) |
| `r` / `Esc` | Refresh / Unfocus input |
| `q` | Quit |

## Contributing & Versioning

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).
SpotDeck follows [Semantic Versioning](https://semver.org/) and [Conventional Commits](https://www.conventionalcommits.org/).

## License

Released under the [MIT License](LICENSE).
