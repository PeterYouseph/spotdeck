# SpotDeck

[![CI](https://github.com/PeterYouseph/spotdeck/actions/workflows/ci.yml/badge.svg)](https://github.com/PeterYouseph/spotdeck/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-1DB954.svg)](LICENSE)

Zero-infrastructure **Terminal Music Cockpit** for **Linux, WSL2, macOS, and Windows** — supporting **8 music services** (**Spotify**, **Audius**, **Radio Browser**, **Local Music**, **Internet Archive**, **YouTube**, **Subsonic/Navidrome**, and **Jellyfin**) with adaptive per-service UX and unified multi-provider SQLite Wrapped analytics.

<p align="center">
  <img src="docs/screenshots/spotdeck-demo.gif" alt="SpotDeck Terminal UI Demo" width="900" />
</p>

## Supported Platforms

SpotDeck is written in pure Python (`>=3.11`) with zero OS-locked dependencies. It works natively across Linux distributions as well as WSL2, macOS, and Windows:

| Platform | TUI, Lyrics, Vibe DJ & SQLite Wrapped | Web Speaker (Spotify DRM + Audius MP3) & Local `mpv` | Background Auto-Start & Cron |
| --- | :---: | :---: | --- |
| **Linux** (Ubuntu, Debian, Fedora, Arch, openSUSE, NixOS, etc.) | Full | Full (Chrome / Firefox / Brave / Edge + optional `mpv`) | `systemd --user` (`--install-service`) & `cron` |
| **Windows WSL2** (Ubuntu & other WSL distros) | Full | Full (automatic WSL2 loopback & Windows browser bridge) | `systemd --user` (when enabled in `/etc/wsl.conf`) & `cron` |
| **macOS** | Full | Full | Run `spotdeck daemon` via `launchd` / `tmux` & `cron` |
| **Windows (Native)** | Full (Windows Terminal recommended) | Full | Run `spotdeck daemon` in a terminal / Task Scheduler |

> **Linux Tip:** On native Linux distros (Ubuntu, Fedora, Arch, etc.), `127.0.0.1` OAuth callbacks, browser opening, `systemd --user`, and `cron` work directly out of the box with zero extra configuration. For **Spotify Official-DRM Web Speaker**, make sure DRM/Widevine playback is enabled in your browser settings (enabled by default in Chrome/Edge; toggle *"Play DRM-controlled content"* in Firefox if needed).

## Screenshots

| 1 · Cockpit (Album Art, Synced Lyrics & Music Service) | 2 · Search & Playlists |
| :---: | :---: |
| ![Cockpit](docs/screenshots/01-cockpit.png) | ![Search and Playlists](docs/screenshots/02-search.png) |
| **3 · Own Your Wrapped (Local SQLite Stats)** | **4 · Flow State Pomodoro & Web Speaker** |
| ![Own Your Wrapped](docs/screenshots/03-wrapped.png) | ![Flow State and Tools](docs/screenshots/04-flow-and-tools.png) |

## Features
- **8 Music Services & Live Adaptive UX (`m` or Music Service dropdown)**:
  - **Free / Zero-Login (ready out of the box):** **Audius** (indie/electronic/remixes), **Radio Browser** (40,000+ live internet radio stations worldwide), **Local Music Folder** (`~/Music` MP3/FLAC/OGG/M4A/WAV), and **Internet Archive** (`archive.org` live concerts, DJ sets & netlabels).
  - **Connected / Self-Hosted:** **Spotify Premium** (2026 Web API + Official-DRM Web Speaker), **YouTube** (Data API v3 + Official IFrame Player in Web Speaker), **Subsonic / OpenSubsonic / Navidrome**, and **Jellyfin**.
  - **Adaptive Per-Service UI:** Status badge colors, search placeholders, playlists titles, action labels (*Album / Artist / Tag / Channel / Tracks*), and live-stream controls (`● LIVE` indicator, disabled Seek/Shuffle/Repeat/Lyrics on live radio) automatically adjust to the active service.
- **Rich Cockpit Visuals & Controls**: Truecolor album art with **4 animated visual modes (`v`)** (*Album Art*, *Animated Vinyl*, *Full Visualizer*, and *Animated GIF Canvas* from `~/.local/share/spotdeck/canvases/`), playback controls, seek (`[`/`]`), shuffle (`s`), repeat (`l`), fullscreen karaoke (`k`), synced lyrics via free [LRCLIB](https://lrclib.net), and a scrollable Up Next queue (up to 20 tracks).
- **Go to Radio & Track Actions**: Start Song/Playlist Radio (`g` / `spotdeck radio`, with automatic DIY Seed Radio fallback), Like/Unlike (`h` / `♥`), browse Liked Songs, Go to Album/Artist (`o`), Add to Playlist, Copy Share Link (`c`), and bookmark lyric quotes (`b`).
- **DIY Mood/Vibe Auto-Queue DJ (`spotdeck vibe`)**: Zero-cost replacement for Spotify's removed `/recommendations` using MusicBrainz tags, optional Last.fm or local Ollama, and built-in mood seeds.
- **24/7 Multi-Provider Listening Tracker ("Own Your Wrapped")**: Logs every play & skip across all services into local SQLite (`~/.local/share/spotdeck/history.db`) with canonical cross-service track linking, per-service Wrapped filtering (`spotdeck stats --provider <service>` & Tab 3 dropdown), service breakdown, and shareable **HTML Wrapped export**.
- **Toggleable Flow State Auto-DJ**: Optional Pomodoro timer (`f`) that auto-switches your playlist/volume between Focus and Break phases, plus CLI/Git hooks (`spotdeck hook build-pass`, `spotdeck hook install-git`).
- **Playlist Archiver & Power-Tools**: Deduplicated weekly snapshots (`spotdeck archive`) plus in-place `dedupe`, `sort`, and `merge` (`spotdeck playlist`).
- **Flexible Audio Outputs & Themes**: Switch between **Remote Control**, the embedded **Web Speaker** (`w`, supporting both Spotify DRM and Audius MP3 with instant SSE push), and optional local **`mpv`** (for Audius), plus 22+ color themes (`t`, persisted in `config.toml`).

## Installation

Requires **Python 3.11+**. Works immediately with **Audius** (no account required) or **--demo**, and supports **Spotify Premium** via zero-infra PKCE OAuth.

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

### 1. Try Immediately (Offline Demo or Free Zero-Login Services)
```bash
spotdeck --demo                  # Offline demo with all 8 services (press 'm' to cycle!)
spotdeck --provider audius       # Stream free indie/electronic from Audius
spotdeck --provider radio        # Tune into 40,000+ live Radio Browser stations
spotdeck --provider local        # Play MP3/FLAC/OGG/WAV files from ~/Music
spotdeck --provider archive      # Stream concerts & netlabels from archive.org
```
Optional service setup commands:
```bash
spotdeck auth                    # Spotify Premium (PKCE OAuth)
spotdeck auth audius             # Optional Audius public @handle / free API key
spotdeck auth local              # Configure custom local music folder(s)
spotdeck auth youtube            # Free YouTube Data API v3 key (Official IFrame audio)
spotdeck auth subsonic           # Connect Subsonic / OpenSubsonic / Navidrome server
spotdeck auth jellyfin           # Connect Jellyfin media server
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

> **Privacy & Security:** Your credentials (`~/.config/spotdeck/config.toml`), OAuth tokens (`~/.local/share/spotdeck/token.json`, `0600`), local Audius library (`audius_library.json`), and SQLite history (`history.db`) are stored strictly outside this repository and excluded via `.gitignore`.

### 3. Audio Output Modes (Selectable Right Inside the TUI!)
In **Tab 1 (Cockpit)** or **Tab 4 (Flow & Tools)** — or by pressing `w` — you can switch between:
- **Remote Control Mode (Spotify):** Control official Spotify on Windows Desktop, `open.spotify.com`, or your phone.
- **Web Speaker (Spotify DRM + Audius MP3):** Starts an embedded local server (`http://127.0.0.1:8890/`) with instant Server-Sent Events (SSE) command delivery (stays responsive even when minimized/paused). Click *Activate Audio* once in the browser tab and minimize it while controlling everything from your terminal. (Or launch directly with `spotdeck --web-speaker` or standalone `spotdeck webplayer`.)
- **Local `mpv` (Audius):** Select **Audius Local (mpv)** in the Playback Device dropdown for pure terminal audio without a browser tab (requires `mpv` installed).
- **Advanced `go-librespot` (Spotify):** Still available via `spotdeck speaker login` for accounts not restricted by Spotify's `code 1` DRM check.

## Useful CLI Commands
```bash
spotdeck                                       # Launch Terminal Music Cockpit TUI
spotdeck --provider audius                     # Launch directly on Audius (free open API)
spotdeck --web-speaker                         # Launch TUI + Web Speaker
spotdeck webplayer                             # Run standalone Web Speaker
spotdeck --demo                                # Try full TUI with demo playback & lyrics
spotdeck auth                                  # Connect Spotify Premium (PKCE OAuth)
spotdeck auth audius --handle @yourhandle      # Optional Audius public handle / API key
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
| `m` | Switch Music Service (`Spotify` ↔ `Audius`) |
| `k` | Toggle Fullscreen Synced Karaoke Lyrics |
| `v` | Cycle Visual Mode (*Album Art* / *Animated Vinyl* / *Full Visualizer* / *GIF Canvas*) |
| `g` | Go to Radio (Song / Playlist Radio with DIY Seed fallback) |
| `h` | Like / Unlike (`♥`) track |
| `o` / `c` | Go to Album/Artist / Copy Track Share Link |
| `b` | Bookmark active lyric quote + timestamp to `quotes.md` |
| `/` | Jump to Search (`Enter` plays row, `a` adds to queue) |
| `f` | Toggle Flow State Pomodoro |
| `w` | Toggle Web Speaker |
| `t` | Cycle Color Theme (auto-saved; full picker in Tab 4 or `--theme`) |
| `1` `2` `3` `4` | Switch tabs (Cockpit / Search / Stats / Flow & Tools) |
| `r` / `Esc` | Refresh / Unfocus input |
| `q` | Quit |

## Contributing & Versioning

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).
SpotDeck follows [Semantic Versioning](https://semver.org/) and [Conventional Commits](https://www.conventionalcommits.org/).

## License

Released under the [MIT License](LICENSE).
