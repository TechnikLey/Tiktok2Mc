# TikTok2Mc

Connect your TikTok Live stream to a Minecraft server. When viewers send gifts, follow you, or hit like milestones, things happen in your Minecraft world automatically. Configure everything through the Web Dashboard or via simple text files — **for basic use no programming is required**.

## Features

- **Gift reactions** — every gift triggers Minecraft commands: spawn mobs, give items, run effects, show overlays
- **Follow, share & join actions** — react to viewers following, sharing, or joining your stream
- **Like milestones** — trigger commands at like thresholds (every 100, 100k likes by default)
- **Chat commands** — viewers type commands like `#say` or `#give` in TikTok chat
- **TikTok chatbot** — optional bot that thanks viewers and replies to keywords in your live chat (beta)
- **Built-in actions** — `$random` picks a random action from your trigger list; configured on the **Built-ins** page (no plugin needed)
- **Stream overlays** — OBS browser-source overlays for text alerts and named overlay slots
- **Web Dashboard** — manage actions, configuration, plugins, and your server at `http://127.0.0.1:29185`
- **Plugin & hook system** — extend TikTok2Mc with optional Python plugins (separate processes) and hooks (in-process)
- **Sessions & analytics** — automatic stream summaries, leaderboards, top viewers/gifts, and gift revenue tracking
- **Remote Connect** — control another TikTok2Mc instance over LAN/internet from the desktop launcher
- **Diagnostics** — live health checks, event trace, metrics, and crash history
- **Outbound channels** — forward live events to external HTTP endpoints (e.g. Discord webhooks)
- **Server Manager & Minecraft Console** — manage PaperMC instances and send console commands from the dashboard
- **Auto-updates** — checks for, verifies, and installs new versions automatically; active after a restart

## Requirements

| Component | Requirement |
|-----------|-------------|
| **OS** | Windows 10+ or Linux |
| **RAM** | 4 GB minimum, 8 GB recommended (Minecraft server: up to 4 GB, adjustable) |
| **Free space** | ~1 GB for the tool, ~500 MB per additional Minecraft version |
| **Internet** | needed on first start to auto-download the Minecraft server (`server.jar`, default PaperMC 26.4) and to install Java if no runtime is found |
| **TikTok** | An active TikTok account - the live connection requires you to be streaming |
| **Minecraft** | Java Edition (the tool downloads a PaperMC server automatically, or use your own) |

> [!NOTE]
> The installer does **not** bundle `server.jar` or Java. On first start the tool downloads the configured Minecraft server version (default `26.4`) automatically. If no suitable Java runtime is found, use the **Install Java** button in the Server Manager. Both only need an internet connection and happen once.

## Installation

**Windows** — Download `TikTok2MC-<version>-Windows-Setup.exe` from [Releases](https://github.com/TechnikLey/Tiktok2Mc/releases) and run the installer. It installs per user to `%LOCALAPPDATA%\Programs\TikTok2MC`, lets you configure the tool, and creates desktop/Start Menu shortcuts. Installers are the only supported distribution format.

> [!IMPORTANT]
> **Windows Defender / SmartScreen:** the binaries are built with PyInstaller and are not code-signed, so Windows Defender may show a heuristic **false positive** (e.g. `Behavior:Win32/DefenseEvasion.A!ml`) or SmartScreen may warn about the "unknown publisher". Always verify the SHA256 checksums from the release first, then unblock the file (Properties → Unblock), restore/allow it in Protection history, and add the installation folder to the Defender exclusions (`Add-MpPreference -ExclusionPath "<folder>"`). See the [user guide](./docs/GUIDE.md) → *Windows Defender / antivirus* for step-by-step instructions.

**Linux** — Download `TikTok2Mc-<version>-Linux-Setup.sh`, make it executable (`chmod +x`), and run it. The installer itself needs no `sudo` — it installs to `~/.local/share/TikTok2Mc` with a desktop entry and a `tiktok2mc` terminal command. The `.sh` installer is the only supported Linux distribution format.

> [!NOTE]
> Running the tool on Linux requires root privileges (`sudo ./start.bin`) — otherwise it exits with an error. Launched via the desktop entry it runs but shows a warning and some features may fail (depends on your desktop environment: some assign a TTY, some don't). Set `show_sudo_warning: false` in `config.yaml` to skip the check. If `~/.local/bin` is not on your `PATH`, the installer will show you how to add it.

### Installation for advanced users
You can also clone the repository and build the tool yourself. Keep in mind that a few dependencies must be installed on your system before it can be built — see [AGENTS.md](./AGENTS.md) for the setup, commands and architecture.
Please note that building is very slow and resource-heavy: on low-end systems it can take a long time. Make sure you have enough free space, RAM, and CPU power available.

## Quick Start

1. **Launch** — Run `start.exe` (Windows) or `sudo ./start.bin` (Linux). The Dashboard opens at `http://127.0.0.1:29185`.
2. **Set up** — On first launch a setup wizard guides you through the required settings: enter your TikTok username (without `@`) and set a secure RCON password. Everything else is managed from the Dashboard.
3. **Enable features** — Turn on what you need from the Dashboard (Plugins, Comment Commands, etc.).
4. **Define actions** — Use the Actions page in the Dashboard, or edit `data/actions.mca` directly. Each line is `trigger:command`. Example: `follow:/give @a minecraft:diamond`.
5. **Connect** — Open Minecraft Java Edition → Multiplayer → Add Server → `localhost:25565`.

> You must be live on TikTok to receive live events; the tool can also be used with manual triggers. The Dashboard is at `http://127.0.0.1:29185` — most settings can also be edited by hand in `config/config.yaml` and `data/actions.mca`.

## Overlay URLs (OBS Browser Source)

All overlays are served through the central API at `http://127.0.0.1:29185`:

| Overlay | URL |
|---------|-----|
| Text overlay (default) | `http://127.0.0.1:29185/api/v1/overlay?overlay=default` |
| Text overlay (chroma key) | `http://127.0.0.1:29185/api/v1/overlay?overlay=default&chroma=true` |

**Real-time updates (SSE streams)** — for browser sources that need live updates without refresh:
- Core overlay: `http://127.0.0.1:29185/api/v1/overlay/stream`
- Plugin overlays: `http://127.0.0.1:29185/api/v1/plugins/{name}/stream`

## Getting help

- **User Guide** — [`docs/GUIDE.md`](./docs/GUIDE.md) covers installation, configuration, actions, comment commands, plugins, overlays, server management, and FAQ in detail.
- **Issues** — Open a [GitHub Issue](https://github.com/TechnikLey/Tiktok2Mc/issues) for bugs or feature requests.

## Developer Documentation

There is no separate developer manual. The documentation lives in the source code:

- **Docstrings** — public modules, classes and functions describe themselves. Start with `src/core/`, especially `paths.py`, `version.py`, `api/server.py` and `trigger_engine/`.
- **[AGENTS.md](./AGENTS.md)** — architecture, repository layout, coding rules, test layers and every build/test command.
- **Generated reference** — `docs/reference/` is produced from the source by `python build.py docs`: all error codes (`src/core/error_codes.py`), the full `config.yaml` reference (its comments), the REST API (FastAPI router) and the module/API reference (the docstrings in `src/core/`). Never edit these files by hand.
- **Browsable HTML docs** — `pip install -r requirements-dev.txt`, then `python build.py docs-html` (pdoc). It renders the same docstrings with sidebar navigation, search, signatures and source links into `docs/api-html/`; open `docs/api-html/index.html`. The output is generated and not committed.
- **Live API docs** — with the tool running, open `http://127.0.0.1:29185/docs` (Swagger UI) or `/redoc`.

## License

PolyForm Noncommercial License 1.0.0 with a special exception for TikTok content creators.

**Allowed:** Use during TikTok Lives (including monetized streams), personal and educational use, modifying the code.
**Not allowed:** Commercial use on other platforms (Twitch, YouTube, Kick) without permission, selling the software.

See [LICENSE](LICENSE) for the full legal text.