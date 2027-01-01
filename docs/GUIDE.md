# TikTok2Mc — User Guide

This guide explains how to use TikTok2Mc. No programming knowledge is required.

If you want to develop plugins or work on the tool itself, the documentation lives in the source code: see [AGENTS.md](../AGENTS.md) for the workflow and the docstrings in `src/core/` for the details.

The recommended way to configure and control TikTok2Mc is the **Dashboard** (GUI) at `http://127.0.0.1:29185/` (or the desktop application). Everything can be done there — no file editing needed:

> [!NOTE]
> The Dashboard also provides additional help and validation, which reduces the chance of misconfiguration.
> The configuration files are still available for advanced users who prefer to edit them directly.
> Keep in mind that a mistake in these files can break the tool.

- **Dashboard (GUI)** — The web interface is the primary way to configure and control the tool. It is the only place to enable plugins and to run the setup wizard.
- **Configuration Files** — `config.yaml` and other files can also be edited directly with any text editor. This is optional and only needed for advanced tweaks.
- **Mixed** — Use both. Changes from the GUI and files are synchronized automatically.

You cannot open the setup wizard from the Dashboard later; it only appears on first launch (or while the TikTok username **or** RCON password are still set to defaults). If you miss it, the same settings are available in **Settings → Connection**.

---

## Table of Contents

- [Installation](#installation)
- [Configuration](#configuration)
- [Setup Wizard](#setup-wizard)
- [Actions and Triggers](#actions-and-triggers)
- [Event-Command Mapper](#event-command-mapper)
- [Comment Commands](#comment-commands)
- [TikTok Chatbot](#tiktok-chatbot)
- [Outbound Channels](#outbound-channels)
- [Plugins](#plugins)
- [Overlays](#overlays)
- [The Dashboard](#the-dashboard)
- [Sessions, Leaderboards & Revenue](#sessions-leaderboards--revenue)
- [Remote Connect](#remote-connect)
- [Server Manager](#server-manager)
- [Updating the Tool](#updating-the-tool)
- [Troubleshooting](#troubleshooting)
- [FAQ](#faq)

---

## Installation

### Windows

Download `TikTok2MC-<version>-Windows-Setup.exe` from the [Releases page](https://github.com/TechnikLey/Tiktok2Mc/releases) and run it. The installer guides you through setup:

- **Basic** — quick install with default settings
- **Advanced** — choose which components to install (Minecraft Server, Documentation), set GUI mode, Java path, and port

The installer is per-user: it places the tool in `%LOCALAPPDATA%\Programs\TikTok2MC` (no administrator/UAC prompt) and creates desktop and Start Menu shortcuts. Use Windows Add/Remove Programs to uninstall.

> [!IMPORTANT]
> Installers are the only supported distribution format. If you used an older portable ZIP or the previous Program Files installer, install this version once manually; future updates are handled by the built-in updater. To keep your settings, actions and Minecraft worlds, copy the old `config`, `data` and `server` folders into `%LOCALAPPDATA%\Programs\TikTok2MC` before starting the new version for the first time.

> [!NOTE]
> **Development builds** (from `python build.py installer`) produce `TikTok2MC-Setup.exe` (unversioned). **Release assets** from GitHub Releases are versioned: `TikTok2MC-v2.0.0-Windows-Setup.exe`. Use the versioned name when downloading from Releases.

#### Java and the Minecraft server

The installer does **not** bundle the Minecraft server `server.jar` or a Java runtime. Both are obtained on demand:

- **Minecraft server** — if no `server.jar` is found in `server/default/` (or any other server instance) when a server is started, the tool downloads the configured PaperMC version (default `26.4`) from the PaperMC servers and places it into the instance folder automatically. No manual copying is needed.
- **Java** — if no suitable Java runtime is found, the Server Manager shows an **Install Java** button that downloads and installs Java on demand (or follow the on-screen hints for a manual install). Java is **not** downloaded automatically when you first start a server.

Both downloads need an **internet connection**. On very first launch the tool may therefore appear busy for a moment while it fetches `server.jar` — this is normal and only happens once per version.

> [!TIP]
> You can pre-install Java yourself to avoid the download — see the FAQ entry on Java below.

#### Windows Defender / antivirus may flag the tool (false positive)

The pre-built binaries are packaged with **PyInstaller**, and Windows Defender (and some other antivirus engines) sometimes flags unsigned PyInstaller executables with a **heuristic false positive** (for example `Behavior:Win32/DefenseEvasion.A!ml`). The tool does **not** contain malware. If Windows Defender blocks, quarantines, or warns about the installer, `start.exe`, `update.exe`, or any of the other executables, do the following:

> [!IMPORTANT]
> Only download the tool from the official [Releases page](https://github.com/TechnikLey/Tiktok2Mc/releases) and verify the **SHA256 checksums** published there. If the file you have triggers a warning, check the checksum first before allowing it.

**1. Unblock a downloaded file (Mark of the Web / SmartScreen)**
   Right-click the downloaded file → **Properties** → check **Unblock** → **OK**. If SmartScreen shows "Windows protected your PC", click **More info** → **Run anyway**.

**2. Restore a quarantined file**
   Open **Windows Security** → **Virus & threat protection** → **Protection history** → find the entry → **Actions** → **Allow on device** (or *Restore*).

**3. Add an exclusion for the tool folder** (recommended for updates)
   The auto-updater replaces executables when switching to a new version, so Defender can repeatedly flag newly built binaries. Add the tool's installation folder to the exclusions:

   - *GUI:* **Windows Security** → **Virus & threat protection** → **Manage settings** (under "Virus & threat protection settings") → **Exclusions** → **Add or remove exclusions** → **Add a folder** → select the TikTok2Mc installation folder (`%LOCALAPPDATA%\Programs\TikTok2Mc`).
   - *PowerShell (as Administrator):*
     ```powershell
     Add-MpPreference -ExclusionPath "<your-TikTok2Mc-folder>"
     ```
   - Also exclude the folder where the updater runs (the same install folder) so `update.exe` is not blocked mid-flight.

**4. If the update is skipped**
   If the auto-updater reports that it was skipped or could not be launched, check whether `update.exe` exists next to `start.exe` and is not quarantined — restore it (step 2) and add the exclusion (step 3). The tool continues to start normally without an update.

**5. Report the false positive**
   Submit the file to [Microsoft Security Intelligence](https://www.microsoft.com/en-us/wdsi/filesubmission) and select *Should not be detected (false positive)*. Include the file hash. Each build has a new hash, so you may need to re-submit after updates.

### Linux

Download `TikTok2Mc-<version>-Linux-Setup.sh` from the Releases page. Open a terminal, navigate to the download folder, and run:

```bash
chmod +x TikTok2Mc-<version>-Linux-Setup.sh
./TikTok2Mc-<version>-Linux-Setup.sh
```

The installer places the tool in `~/.local/share/TikTok2Mc` (no root required for the installation itself) and creates a `tiktok2mc` command and a desktop entry. Note that **running** the tool on Linux requires root privileges (`sudo`) — this is a separate step from the installation. If `~/.local/bin` is not on your `PATH`, the installer shows you how to add it.

> [!NOTE]
> **Development builds** (from `python build.py installer`) produce `TikTok2Mc-Linux-Setup.sh` (unversioned). **Release assets** from GitHub Releases are versioned: `TikTok2Mc-v2.0.0-Linux-Setup.sh`. Use the versioned name when downloading from Releases.

### Updating

The tool updates itself from the official Release installers. Open the dashboard and use the update notice, or restart the tool — it checks for updates automatically. Existing installations from older portable ZIPs or the previous Program Files installer need one manual installation of this version; after that, updates are automatic.

---

## Configuration

All main settings are in `config/config.yaml`. Open this file with any text editor.

**Every setting has a comment above it explaining what it does.** Read the comments — they tell you exactly what each option controls.

### Minimum required changes

1. **Your TikTok username** — under `tiktok.user`. Enter your username without the `@` symbol.
> [!IMPORTANT]
> Do not enter your display name here — TikTok can only identify you by your username.
2. **Your RCON password** — under `rcon.password`. Change this from the default to something secure. This password connects the tool to your Minecraft server. The tool will ask you to set one on first start if left empty.
3. **Which features are enabled** — each section has `enabled: true` or `enabled: false`. **Core services** (RCON, GUI, Overlay, Update, Shutdown) are enabled by default in `config.yaml`; the built-in Minecraft Server API (`minecraft_server_api`, no `enabled` switch) is always active, and **plugins and comment commands** start disabled. The master switch for chat commands (`comment_commands.enabled: false`) lives in `data/comment_commands.yaml`. Turn on only what you need.

### Useful optional settings

All options are documented inline in `config/config.yaml`; the most commonly adjusted ones are:

| Setting | What it does |
|---------|--------------|
| `tiktok.like_rate_limit` | Off by default. When enabled (`max_per_user_per_minute`), extra likes from one viewer above the limit are ignored for like reactions. |
| `tiktok.follow_tracking.mode` | `all_time` or `per_stream` — how already-followed viewers are remembered (prevents follow-trigger farming). |
| `tiktok.diamond_value_usd` | Value per diamond (default `0.004`) used by gift revenue calculations; USD is converted to EUR using the current exchange rate. |
| `tiktok.reconnect_delay_seconds`, `tiktok.max_connect_fails` | Automatic reconnection behavior for the TikTok live connection (delay between attempts and consecutive failures before pausing). |
| `gifts.auto_sync`, `gifts.source` | Automatically refresh the gift catalog at startup (`auto`, `official`, or `fallback`); can also be triggered with **Sync gifts** in the Actions editor. |
| `analytics.enabled` | Stream history stored in `data/analytics.sqlite3` (enabled by default). |
| `rcon.http_command_api` | `false` by default. Required for the dashboard **Console** tab to send commands; direct commands bypass the bridge's RCON queue and throttling. |
| `shell_actions` | `timeout_seconds` and `max_concurrent` limits for `&` shell actions. |
| `port_policy` | Auto-resolve port conflicts (`auto_resolve`, `session_only`, `max_offset`). |
| `server_host` | Bind address of the API **and** target host for the bridge's RCON connection (default `127.0.0.1`). |
| `outbound` | Forward live events to external HTTP endpoints such as Discord webhooks. |

Changes to `config.yaml` and `data/actions.mca` made in a text editor are picked up automatically while the tool is running (hot reload); broken files keep the last working version active and show a warning in the dashboard.

---

## Setup Wizard

The first time you start the tool (or if your TikTok username and RCON password are still set to defaults), a **Setup Wizard** opens automatically in the Dashboard. It walks you through three steps:

1. **TikTok Username** — enter your username (without the `@` symbol)
2. **RCON Password** — create a secure password (the wizard shows a strength meter)
3. **Review & Save** — check your settings and save

Saving immediately applies the settings (a reload and server restart happen behind the scenes). The wizard closes after saving and only appears again while the TikTok username or RCON password are still set to defaults — it cannot be reopened manually. If you skipped it, set the same values later in **Settings → Connection**. There is no "restart now or later" prompt and no separate way to relaunch the wizard.

---

## Actions and Triggers
You can edit actions through the GUI or directly in the `actions.mca` file.

![Actions Editor](../images/Actions_Editor.png)

The file `data/actions.mca` controls what happens in Minecraft when TikTok events occur.

> [!NOTE]
> The `actions.mca` file is read at startup and can be reloaded at runtime without a restart. Use the **Actions** page in the Dashboard to edit and save — changes are applied immediately via a hot reload. You can also trigger a reload manually via `POST /api/v1/reload` with `{"actions": true}`. It is also recommended to install the language server, as it provides IntelliSense and marks errors.

### How it works

Each line has two parts, separated by a colon:

```
Trigger:Command
```

**Trigger** — what causes the action. This can be:
- A gift ID (like `5655`)
- A gift name in quotes (like `'Tom the Tomato'`)
- `follow` — someone follows your account
- `join` — someone joins your stream
- `comment` — someone writes a comment
- `share` — someone shares your stream
- `likes` — like milestone reached (default: every 100 likes)
- `like_2` — second like milestone reached (default: 100,000 likes)

**Command** — what happens in Minecraft. The first character tells the tool what kind of command it is:

| Symbol | What it means | Example |
|--------|--------------|---------|
| `/` | Normal Minecraft command | `/give @a minecraft:diamond` |
| `!` | Server plugin command | `!tnt 5 0.5 2` |
| `$` | Built-in action (`$random`) or hook action | `$random` |
| `>>` | Show text on your stream overlay | `>>New Follower!\|{user}\|5` |
| `&` | Shell / system command | `&notepad.exe` (Windows) / `&notify-send "Done!"` (Linux) |

**`!rc` suffix (vanilla via RCON):** Append `!rc` to a `/` command to send it through RCON instead of the datapack queue. This is useful when you need placeholders like `{user}` in a vanilla command.

```
7654:/say Welcome {user}! !rc
```

### Simple examples

```
# When someone follows, give everyone a golden apple
follow:/give @a minecraft:golden_apple 7

# When gift 5655 is received, spawn an Evoker
5655:/execute at @a run summon minecraft:evoker ~ ~ ~

# When someone follows, show a message on stream
follow:>>New Follower!|{user} is now following you!|5

# When gift 16071 is received, pick a random action
16071:$random
```

### Chaining commands

Use `;` to run multiple commands from one trigger:

```
follow:/give @a minecraft:golden_apple 7; >>New Follower!|{user}!|5
```

### Repeating commands

Add `xN` to run a command multiple times:

```
8913:/execute at @a run summon minecraft:evoker ~ ~ ~ x3
```

This spawns 3 Evokers instead of 1.

### Overlay text

The `>>` command shows text on your stream. Format:

```
>>Title|Subtitle|Duration
```

- **Title** — main text (large)
- **Subtitle** — smaller text below
- **Duration** — how many seconds it stays visible

**Named overlays:** Use `@name>>` to send text to a specific overlay slot:

```
follow:@alerts>>New Follower!|{user}!|5
```

Define overlay names in `config.yaml` under `overlay.overlays` (at least `default` is required).

**Placeholders:**
- `{user}` — replaced with the viewer's TikTok username
- `{comment}` — replaced with the comment text (only for `comment` trigger)

Example:

```
comment:>>{user} wrote:|{comment}|3
follow:>>New Follower!|{user} is now following you!|5
```

### The `$random` action

`$random` picks a random action from your list and runs it. Good for variety.

```
16071:$random
```

`$random` is a **built-in** action (not a plugin/hook). Configure it in the Dashboard under **Built-ins**, or in `config/config.yaml` under `builtins.random`. Set `mode: deny-all` to exclude the listed triggers from the random pool, or `mode: allow-all` to only allow the listed triggers.

To prevent infinite loops, chained triggers are limited to a depth of 3 — if a chain gets deeper (e.g. `$random` keeps picking a trigger that maps back to `$random`), the offending trigger is permanently banned for the session.

### Commenting out lines

Lines starting with `#` are treated as comments and are ignored.

```text
# This is a comment
```

Lines starting with `##` are also ignored, but are specifically used to **deactivate an action**:

```text
##follow:/say Thanks for the follow!
```

From the parser's perspective, there is technically no difference between `#` and `##` — both are ignored. The distinction exists for the GUI.

The GUI cannot reliably determine whether a commented-out line was originally a trigger or simply a regular comment. Therefore, `##` provides an explicit way to mark a disabled action.

* `#` → regular comment
* `##` → disabled action/trigger, identifiable by the GUI

This allows the GUI to distinguish between ordinary comments and intentionally deactivated triggers or actions without changing how the parser handles comments.

If you are not using the GUI, you can use `#` or `##` for either purpose, since both are treated the same by the parser. However, keeping regular comments and disabled actions separate is cleaner and allows the GUI to identify them correctly.
Additionally, some plugins or hooks may rely on this distinction, treating `#` as a regular comment and `##` as a disabled trigger. Using them incorrectly could therefore cause unexpected behavior or compatibility issues.

### Gift IDs

The gift database (`core/gifts.json`) is kept up to date automatically:

- **At startup** the tool fetches the current gift list from TikTok's official gift endpoint. If that fails, it falls back to the [antiops/tiktok-trending-data](https://github.com/antiops/tiktok-trending-data) mirror.
- **Manually** with the **Sync gifts** button in the Actions editor's gift picker.
- **Automatically disabled?** Set `gifts.auto_sync: false` in `config/config.yaml`. With `gifts.source` you can pin one source: `auto` (default), `official`, or `fallback`.

The fetched list replaces the runtime catalog completely, so gifts TikTok no longer returns (for example regional or seasonal ones) disappear from the picker. The catalog shipped with the tool (`defaults/gifts.json`) is never modified and stays as a fallback, and a backup of the previous catalog is created before each sync.

The Dashboard also includes a gift picker with search.

![Gift Selector](../images/Gift_Picker.png)

---

## Event-Command Mapper

The file `data/event_commands.yaml` connects events from your Minecraft world or the tool itself (like a player dying or the server starting) to commands offered by installed plugins.

This is useful for automating reactions — for example running a plugin command when a player dies, or reacting to server lifecycle events.

### How it works

Each entry has an **event type** and a list of **actions** to run:

```yaml
event_commands:
  minecraft.player_death:
    - target: my-plugin
      command: on_death
  server.started:
    - target: my-plugin
      command: reset
```

- **`target`** — the plugin name (from the plugin's `plugin.json` `name`).
- **`command`** — a command the target plugin registers.
- **`args`** — optional key/value arguments passed to the command.

**Common event types** (plugins can also publish their own):
- `minecraft.player_death` — a player dies
- `minecraft.player_respawn` — a player respawns
- `server.started`, `server.stopping`, `server.restarting` — server lifecycle events

> [!NOTE]
> Available targets and commands depend on the plugins you have installed. Check the plugin's own README/manifest for the commands it supports.

The Event-Command Mapper can also be edited visually in the Dashboard.

---

## Comment Commands

Let viewers send commands via TikTok chat. Each command group has its own prefix character.

You can edit comment command groups in the **Commands** page of the Dashboard, or directly in `data/comment_commands.yaml`.

**Example:** A moderator types `#say Hello` and the tool sends `say Hello` to the Minecraft server.

### How it works

Commands are organized into **groups**. Each group has:
- A **prefix** (like `#` or `$`) that triggers it
- **Allowed roles** (who can use it)
- A **mode** (`deny-all` or `allow-all`)
- A **commands list**
- Individual **cooldowns** and other settings

### Default groups

Chat commands are configured in `data/comment_commands.yaml` (or via the **Commands** page in the Dashboard). Commands are **disabled by default** via `comment_commands.enabled: false` in that file — set it to `true` to activate your groups. The default file includes one group:

1. **`#` group** — Minecraft commands via RCON (`say`, `give`). Only moderators and superfans can use it, in `deny-all` mode.

The default file also contains a commented plugin-command example (handler `plugin`) you can adapt for an installed plugin.

### Security

RCON commands send raw commands to your Minecraft server. If you allow `all` roles, use `deny-all` mode and only list safe commands.

### Cooldowns

Each group can have cooldowns to prevent spam:
- `cooldown` — seconds between any command in this group
- `user_cooldown` — seconds the same viewer must wait before their next command

Global cooldowns also exist at the top of the `comment_commands` section in `data/comment_commands.yaml` and apply across all groups.

### Per-command overrides

You can override settings for individual commands using `commands_config`:

```yaml
commands_config:
  give:
    cooldown: 30
  say:
    roles:
      - moderator
```

### Trigger comment event

Each group has a `trigger_comment_event` setting (default: `true`). When set to `false`, commands in that group won't fire the `comment` trigger in `actions.mca`.

> For full details, read the inline comments in `data/comment_commands.yaml`.

---

## TikTok Chatbot

The Chatbot is an **optional** bot that posts automatic messages in your TikTok live chat: it thanks viewers for gifts and follows and can reply to keywords in comments. You set it up entirely in the **Chatbot tab** of the dashboard.

> [!WARNING]
> **The chatbot is a beta feature.** Automated messages are a grey area in TikTok's terms of service — your account can be banned. Use a dedicated bot account, never your main account.

Implementation details, security notes and open beta items live in `docs/plans/CHATBOT.md`.

### Setup

1. Open the **Chatbot** tab and confirm the beta warning (shown once).
2. Flip the **Enable Bot** switch at the top.
3. Sign in with the account that should post:
   - Click **Sign in with TikTok** and log in inside the opening window (easiest), or
   - Paste the `sessionid` cookie manually — click *How do I get the session ID?* for step-by-step instructions.
4. Configure your automatic replies (see below) and click **Save Changes**.

Changes apply immediately — no restart needed.

### Automatic replies

You configure what the bot posts as a list of rules. Each rule has a situation, an optional match and a message:

- **On gift** / **On follow** / **On stream join** — reacts to that event
- **On keyword** — reacts when a comment matches or starts with the given word

The **first matching rule wins**: an event only triggers one reply. Use the `{user}`, `{gift}` and `{comment}` placeholders in your messages (e.g. `Thanks {user} for {gift}!`).

### Spam protection

TikTok limits chat messages strictly. The built-in protection keeps a minimum pause between messages, a per-minute rate limit and drops duplicate messages automatically. Keep these limits conservative to protect your account.

---

## Outbound Channels

Outbound channels forward live events (gifts, follows, comments, …) to external HTTP endpoints — for example a **Discord webhook**, so your mods can see stream activity in a Discord channel. Channels are configured in `config/config.yaml` under `outbound:`.

```yaml
outbound:
  enabled: true
  max_fails: 3      # pause a channel after this many failed deliveries ...
  cooldown: 10      # ... for this many seconds (circuit breaker)
  retries: 1        # extra delivery attempts per message
  timeout: 5        # HTTP timeout in seconds
  channels:
    - name: "discord-events"
      url: "https://discord.com/api/webhooks/..."   # your webhook URL
      events: ["tiktok.*"]   # event patterns to subscribe to
      format: "discord"
      template: "**{user}** triggered *{type}*"
      enabled: false
```

- **`events`** — patterns like `tiktok.gift`, `tiktok.comment` or `tiktok.*` (all TikTok events). Matching works the same way as plugin event subscriptions.
- **`format: discord`** — builds a Discord webhook payload from *template*. Placeholders: `{user}`, `{type}` and any event data key (`{comment}`, `{gift_name}`, …). Missing placeholders become empty.
- **`format: raw`** — sends the plain JSON envelope `{"type", "data", "timestamp"}`, useful for bots and automations.

Each channel has its own circuit breaker: after repeated failed deliveries it pauses for the cooldown period instead of spamming errors. Channel changes take effect on config reload or restart.

---

## Plugins

Plugins are optional add-ons you can turn on or off. They are **not bundled with the release** — the **Plugins** page shows the plugins found in your installation's `plugins/` folder. To use a plugin, place its folder into your installation's `plugins/` directory (the repository contains only developer example templates under `src/plugins/`). Built-in functions (like `$random`) are managed on the **Built-ins** page instead.

### How to enable a plugin

1. Open the **Plugins** page in the Dashboard.
2. Find the plugin you want and toggle it on.
3. Some plugins have additional setup (check the plugin's own README/config).

> [!NOTE]
> Core services (RCON, GUI, Overlay, Update, Shutdown) are enabled by default in `config.yaml`, and the Minecraft Server API is always active. Plugins and comment commands start disabled (`comment_commands.enabled: false` in `data/comment_commands.yaml`). Turn on only what you need.

---

## Overlays

Overlays are web pages you can add as a **Browser Source** in OBS Studio (or any streaming software).

### Overlay types

There are two types of overlays:

1. **Plugin overlays** — provided by installed plugins. Each plugin exposes its own URL (only available while that plugin is installed and enabled).
2. **Core overlay** — displays text messages triggered by `>>` commands in `actions.mca`. Served at `http://127.0.0.1:29185/api/v1/overlay?overlay=default`.

### How to add an overlay to OBS

1. In OBS, click the **+** under Sources and select **Browser Source**.
2. Enter a name (for example "TikTok2Mc Overlay").
3. Paste the overlay URL. For the core overlay use the URL shown below; for plugin overlays copy the URL shown on the plugin's page in the Dashboard (Plugins / Overlays).
4. Set the width and height to match your stream resolution (1920x1080 for 1080p, 1280x720 for 720p).
5. Click **OK**.

The overlay will update automatically when events occur.

### Core overlay (text messages)

The core overlay at `/api/v1/overlay` shows text messages triggered by `>>` commands. You can create multiple named overlays:

- `http://127.0.0.1:29185/api/v1/overlay?overlay=default`
- `http://127.0.0.1:29185/api/v1/overlay?overlay=alerts`

Define overlay names in `config.yaml` under `overlay.overlays`, then target them with `@name>>` in `actions.mca`.

### Display modes

The core overlay supports two display modes (set in `config.yaml` under `overlay.display_mode`):

- **overwrite** — new messages replace the current one immediately
- **queue** — messages line up and display one after another

### Chroma key

For chroma key (green screen) support, add `&chroma=true` to the overlay URL:
`http://127.0.0.1:29185/api/v1/overlay?overlay=default&chroma=true`

---

## The Dashboard

The Dashboard is a web interface available at `http://127.0.0.1:29185/` that lets you manage everything visually. No file editing required.
It is also available as a desktop app.

### What you can do in the Dashboard

- **Edit Actions** — visual table of event triggers with inline command editing. Add events by type (follow, join, comment, likes, share) or use the gift picker with search (including **Sync gifts** and automatic gift catalog updates). Changes save with validation.
- **Event Reactions** — a step-by-step wizard to set up what happens when viewers follow, like, gift, share, join, or comment — no file editing needed.
- **Edit Configuration** — form-based editor with section navigation (Connection, Minecraft, Chat & Commands, System). Search filters across all settings. Validation prevents invalid values. Overlay theme colors can be previewed live before saving.
- **Built-ins** — configure built-in actions such as `$random` without installing a plugin.
- **Plugin & Hook Configuration** — each plugin or hook has its own settings page with form fields, category sidebar, and search.
- **Comment Commands** — edit chat command groups visually (see [Comment Commands](#comment-commands)).
- **Event Commands** — visually edit the Event-Command Mapper.
- **Event Tester** — simulate viewer events (follow, gift, etc.) to test your actions without going live.
- **Server Manager** — create and manage Minecraft server instances (see below).
- **Live Theme Editor** — adjust overlay colors and preview changes in real time without saving.
- **GUI Settings** — customize the dashboard theme and language.
- **Sessions & Revenue** — view automatic session summaries, leaderboards, top viewers/gifts after each stream, and browse your streaming income.
- **Diagnostics** — health checks, add-on checks, recent crashes, event trace (why a reaction did/didn't run), error codes, and a live metrics overview.
- **Backups** — browse, compare, verify and restore the automatic backups of your configuration files.
- **Console & Live Log** — send commands to the Minecraft server console (with autocomplete and history; requires `rcon.http_command_api: true`) and watch the live log with level filters.
- **Check for Updates** — click "Check for Updates" in the Updates card.
- **API Documentation** — visit `http://127.0.0.1:29185/docs` for interactive API reference.

---

## Sessions, Leaderboards & Revenue

After each stream, TikTok2Mc saves a session summary on your computer (`data/analytics.sqlite3`). Open **Sessions** in the Dashboard to browse past sessions, session details and viewer lists (paged 50 at a time), plus **leaderboards** and top viewers/gifts (gifts, diamonds, unique gifters). The **Revenue** view shows your gift income and converts USD to EUR using the current exchange rate; set the value per diamond in Settings (`tiktok.diamond_value_usd`, default `0.004`).

Analytics are enabled by default (`analytics.enabled: true`). For privacy, you can disable specific stored details under `analytics.store`: `viewer_details`, `gift_details`, `top_lists`, `lifetime_aggregates`, `comment_text` (off by default), and `raw_events` (off by default). Setting `analytics.enabled: false` stops all analytics database writes.

---

## Remote Connect

The desktop launcher lets you connect to another TikTok2Mc instance — for example the one running on your streaming PC — from another computer on your network or over the internet:

1. Open **Remote Connect** in the launcher.
2. Enter the host (with `http://` or `https://`; use `https://` when connecting over the internet). The port defaults to the API port configured on your computer; change it only if the remote instance uses a different port.
3. If the remote instance has an `api_key` configured (recommended for non-loopback access), enter it in the API key field.
4. Click **Connect**. The host and key are remembered only after a successful connection.

The launcher validates the target address and blocks unexpected redirects so your API key cannot be sent to another server. If an API key is configured on the remote instance, the **Shutdown** button in the launcher can shut down that remote instance as well; browser dashboard sessions still cannot shut down the backend directly.

---

## Server Manager

The Server Manager (in the Dashboard) lets you create and manage multiple Minecraft server instances from one place.

### Server instances

Each server instance has its own:
- **Name** — a label to identify it
- **Version** — which PaperMC version it runs
- **Status** — shown with a color-coded indicator (running, stopped, etc.)
- **Port** — the server port
- **Save folder** — worlds, configs, and mods

A **default** instance is always present. You can create additional instances for different game modes, maps, or testing.

### What you can do

- **Start, stop, or restart** any instance with one click
- **Switch versions** — change the PaperMC version per instance
- **Create new instances** — set a name, port, and version
- **Delete instances** — non-default instances can be removed
- **Open folder** — access the server files directly

### Console access

A drop-down selector lets you switch between instances to view each server's console output in real time.

---

## Updating the Tool

The tool checks for updates automatically on startup (enabled by default). If a new version is available, it is downloaded and staged in the background; the new version becomes active on the next restart.

### How updates work

- **Verified downloads** — every update package is checked against a signed manifest and per-file checksums before anything is installed. Incomplete, tampered, or unsigned packages are rejected and the update is skipped.
- **The running installation is never overwritten in place** — the new version is unpacked into its own versioned folder (`app-<version>/`). Only after everything has been staged and verified does the tool switch the active version and clean up old ones.
- **Your files stay where they are** — `config/`, `data/`, your Minecraft worlds, and plugins/hooks you installed yourself are never touched by an update. The updater always leaves your `config.yaml` exactly as it is; on the first start of the new version, missing configuration options are merged in if `auto_update_config` is enabled (default: true).
- **Restart to activate** — after an update has been installed, the launcher shows *"Update X is ready — active after the next restart."* Restart the tool to use the new version.

**Plugin/hook updates** via the dashboard replace the plugin's or hook's directory with the new version. Your `config.yaml` inside that directory is preserved automatically; all other files in the directory come from the new package. Persistent data is safe either way — plugins store it under `data/` (`plugin_data`), outside the updated directory.

The dashboard's **Check for updates** action covers the tool as well as plugins and hooks: anything that declares an `update_url` in its manifest is checked and can be updated in one go.

**Before updating, back up these files** (updates do not modify them, but a backup is always a good idea):
- `config/config.yaml` — your settings
- `data/actions.mca` — your action rules
- `data/event_commands.yaml` — your event mappings
- `server/default/` — your Minecraft world

Copy them to a safe location outside the tool folder.

### Configuration migration

When you start a newly updated version, new configuration options are automatically merged into your existing `config.yaml` if `auto_update_config` is enabled (default: true). Your user-defined values are preserved.

**To disable auto-updates:**
Set `update.enabled: false` in `config.yaml`.

> [!WARNING]
> Disabling this can cause the tool to malfunction or crash.
> Only set this to `false` if you want to rename or add your own settings, or if you expect the tool to crash.

**To check for updates manually:**
Open the Dashboard (`http://127.0.0.1:29185/`) and click "Check for Updates" in the Updates card, or visit `http://127.0.0.1:29185/api/v1/updates/check` directly.

#### If an update fails or is skipped

Updates never break a working installation. If anything goes wrong during the update check, download, verification, or installation (offline, download error, checksum/signature mismatch, missing updater binary, a blocked updater, or a failed install), the tool **simply keeps running the version you already have**. You can retry later with **Check for Updates** in the Dashboard.

If the update was skipped because **`update.exe` (Windows) or `update.bin` (Linux) is missing** from the installation folder (for example quarantined by antivirus), a message appears in the logs. Restore the file (see *Windows Defender / antivirus* above) and the next start will check for updates again.

---

## Troubleshooting

### Error codes in logs

If you see a code like `[HOOK-0005]` or `[API-0001]` in the console output, it is an **error code** that helps identify the problem. You can look up all error codes at `http://127.0.0.1:29185/api/v1/diagnostics/error-codes` when the tool is running, or check the generated error-code reference in the developer docs (`docs/reference/error-codes.md`, generated from the code with `python build.py docs`).

### Health and diagnostics

The **Diagnostics** page in the Dashboard shows health checks, add-on checks, recent crashes, a live metrics overview, and the event trace (which events arrived and why a reaction did or did not run). For full reports, visit:

- `http://127.0.0.1:29185/api/v1/health` — basic health check
- `http://127.0.0.1:29185/api/v1/health/extended` — detailed health info
- `http://127.0.0.1:29185/api/v1/diagnostics` — full diagnostics report (threads, crash history, component states)
- `http://127.0.0.1:29185/api/v1/diagnostics/metrics` — live metrics overview
- `http://127.0.0.1:29185/api/v1/diagnostics/crash-history` — recent crashes
- `http://127.0.0.1:29185/api/v1/diagnostics/error-codes` — error code catalog
- `http://127.0.0.1:29185/api/v1/events/trace` — recent event/trigger trace

Real-time streams for dashboards and OBS browser sources: `/api/v1/events/stream`, `/api/v1/logs/stream`, `/api/v1/overlay/stream`, `/api/v1/plugins/{name}/stream`, and WebSocket `/api/v1/ws`.

### Configuration or actions file is broken

If `config.yaml` or `data/actions.mca` has a syntax error or is missing, the dashboard shows a clear problem message and keeps the last working version active instead of starting in a broken state. Fix the file and the change is applied automatically.

---

## FAQ

**Q: Do I need to be live on TikTok for the tool to work?**

A: No. The tool also works without TikTok — you can trigger actions manually or with automation scripts. It is up to you.

**Q: Can I test actions without going live?**

A: Yes. Use the **Event Tester** page in the Dashboard, or the included test tool:

- **Release / Installed**: `test/test_trigger.exe` (Windows) or `test/test_trigger.bin` (Linux)
- **Development**: `python src/python/send_trigger.py` (e.g., `python src/python/send_trigger.py follow --user TestUser`)

Run it with a trigger name (like `follow` or a gift ID) to simulate that event.

**Q: How do I know if the tool is working?**

A: The console window shows live output. If you see "Connected to TikTok" and the Minecraft server starts without errors, everything is running.
You can also use test triggers (see above) or check the Live Logs tab in the GUI — if you see no errors, the tool should run properly.

**Q: How often is the tool updated?**

A: There is no fixed schedule. Updates come out when new features or fixes are ready.

**Q: Can I use a different Minecraft version?**

A: Yes. Use the Server Manager in the Dashboard to switch the version, or replace the `.jar` file in `server/default/`. The new server must support RCON and datapacks (most do). The default version is 26.4 (PaperMC).

> [!NOTE]
> If an instance has no `server.jar` when you start it, the tool **downloads the configured version automatically** and places it in the instance's folder — you never have to copy jars around manually. After downloading a version in the Server Manager, it is also copied into every instance that uses it and is missing the file.

**Q: Is Java included?**

A: Not in the installer. Java is **detected automatically**: if no suitable runtime is found, use the **Install Java** button in the Server Manager (Windows) or the on-screen hints to install it manually. The first server start automatically downloads the missing `server.jar`, but **does not** download Java — use the **Install Java** button (an internet connection is needed for both).

**Q: Can I use modded servers (Forge, Fabric, Paper)?**

A: Yes. Replace the server `.jar` as described above. Make sure the modded server supports RCON and datapacks.

**Q: Does the tool work with Minecraft Bedrock Edition?**

A: No. Only Java Edition supports the features this tool needs.

**Q: Can I run the Minecraft server on a different computer?**

A: Yes. Set `server_host` (the address the bridge connects to for RCON — it is also the API's bind address, so use a specific IP rather than `0.0.0.0` if only Minecraft is remote) and `rcon.port` in `config.yaml` to match your remote server, and make sure RCON is enabled there. The tool itself must still run on your streaming PC.

**Q: Can I use the overlays without OBS?**

A: Yes. The overlays are web pages. You can open them in any browser or add them to any streaming software that supports Browser Sources.

**Q: How do I find gift IDs?**

A: The Dashboard includes a **gift picker** that searches gifts by name or ID with image URLs and coin cost. You can also open `core/gifts.json` directly.

**Q: Can I use the tool with Twitch or YouTube?**

A: The tool is designed for TikTok Live. The license restricts commercial use on other platforms.

**Q: My server is lagging. What can I do?**

A: Increase the RAM allocation in `config.yaml` under `java.xms` and `java.xmx`. Also avoid using `comment` or `join` triggers with complex commands on busy streams.

**Q: Can viewers spam commands?**

A: Use cooldowns in `data/comment_commands.yaml` to limit how often commands can be used. You can set per-group and per-user cooldowns.

**Q: Why can't I send commands from the dashboard Console tab?**

A: The Console tab uses `POST /api/v1/rcon/command`, which is disabled by default (`rcon.http_command_api: false`) because it bypasses the bridge's RCON queue and throttling. Set it to `true` in `config/config.yaml` to enable the Console; trigger actions in `actions.mca` work via the queue either way.

**Q: How do I use chroma key / green screen for overlays?**

A: Add `&chroma=true` to any core overlay URL. For plugin overlays, check the plugin's overlay page for chroma key support.

---

## Additional Resources

- **README:** [README.md](../README.md) — quick start and overview
- **Changelog:** [CHANGELOG.md](./CHANGELOG.md) — release history
- **GitHub:** [https://github.com/TechnikLey/Tiktok2Mc](https://github.com/TechnikLey/Tiktok2Mc)
- **Report Issues:** [GitHub Issues](https://github.com/TechnikLey/Tiktok2Mc/issues)
- **API Docs:** `http://127.0.0.1:29185/docs` — interactive API reference (when the tool is running)