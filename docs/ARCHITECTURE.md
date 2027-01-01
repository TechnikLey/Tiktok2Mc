# TikTok2Mc — Architecture Overview

This document describes the current architecture of TikTok2Mc. It is intended as a central reference for developers and contributors. Version numbers are maintained in `src/core/version.py`; the tables below quote the values at the time of writing.

---

## High-Level Components

```
┌─────────────────────────────────────────────────────────────────────┐
│                        SUPERVISOR (start.py)                        │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌───────────┐  │
│  │ API Server  │  │   Bridge    │  │    GUI      │  │ Plugins/  │  │
│  │ (FastAPI)   │  │  (main.py)  │  │ (pywebview) │  │  Hooks    │  │
│  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘  └─────┬─────┘  │
│         │                │                │                │        │
│         └────────────────┼────────────────┼────────────────┘        │
│                          ▼                ▼                         │
│                   ┌─────────────────────────────────┐               │
│                   │         EventBus (in-process)   │               │
│                   └─────────────────────────────────┘               │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 1. Supervisor (`src/python/start.py`)

The entry point that runs the **FastAPI control plane** in-process and spawns supervised subprocesses:

| Process | Source | Purpose |
|---------|--------|---------|
| API Server | `src/core/api/server.py` | REST API, plugin/hook management, health, updater |
| Bridge | `src/python/main.py` | TikTokLive client → event queues → RCON/datapack/overlay/shell/hook |
| GUI | `src/python/gui.py` | pywebview desktop app (loads Dashboard from `templates/gui/`) |
| Plugins | `src/plugins/*/main.py` | Subprocesses, long-poll `/api/v1/plugins/{name}/commands?wait=1` |
| Hooks | `src/hooks/*/main.py` | In-process, `register(api: HookAPI)` |
| Overlay | `src/python/overlay.py` | Standalone overlay renderer (optional) |
| Updater | `src/python/update.py` | Self-update binary |

Supervision is handled by `CrashManager` (`src/core/crash_manager.py`) using `asyncio` tasks with `observe_task` / `supervised_async_task`.

---

## 2. EventBus (`src/core/api/eventbus.py`)

In-process publish/subscribe bus (module-level singleton). Used for:

- Bridge → API: `POST /api/v1/events` (TikTok events, plugin state)
- API → GUI: WebSocket endpoint `/api/v1/ws` plus SSE streams (`/events/stream`, `/logs/stream`, `/overlay/stream`, `/plugins/{name}/stream`)
- Internal: overlay state, plugin health, crash notifications

Key topics: `tiktok.*`, `plugin.{name}.state_update`, `overlay.state_update`,
`log.unified`, `dashboard.plugin_states`, `dashboard.ecm_diagnostics`,
`server.started` / `server.stopping` / `server.restarting`,
`system.tiktok_toggle`, `system.reload_requested`, `server.console`.

---

## 3. TriggerEngine (`src/core/trigger_engine/`)

**Single source of truth** for trigger execution and validation.

- `models.py` — `TriggerType` enum, `TriggerDefinition`, `EngineConfig`, `ExecutionResult`
- `engine.py` — `TriggerEngine.execute_trigger()`, `execute_comment()`, payload building, validation, bridge HTTP POST
- `validator.py` — `.mca` syntax validation (shared with language server)
- `dispatcher.py` — action dispatch (`/`, `!`, `$`, `>>`, `&`, `@name>>`, `;`, `xN`)

Used by: `send_trigger.py` (CLI), Bridge webhook, Hook `$` actions, Event-Command-Mapper.

---

## 4. Bridge (`src/python/main.py`)

The **most sensitive file** — handles TikTokLive events, queues, retries.

### Flow

```
TikTokLive Client (thread) → on_gift/on_follow/... → _publish_tiktok_event()
    → EventBus.publish("tiktok.{type}", data)
    → enqueue_threadsafe(ctx.trigger_queue, item)
    → trigger_worker() (asyncio loop)
        → execute_global_command()
            → TriggerEngine → POST /webhook (port 29188) → RCON / Datapack / Overlay / Shell / Hook
```

### Key Queues

- `ctx.trigger_queue` — trigger execution (bounded, drops logged)
- `ctx.rcon_queue` — RCON commands (bounded, retries)

### Webhook Server (Flask, port 29188)

Endpoints: `/webhook` (trigger intake), `/health`, `/metrics`, `/test_comment`, `/custom_trigger`.

---

## 5. API Server (`src/core/api/`)

FastAPI app factory in `server.py`. Routes under `/api/v1` (see `routes/__init__.py`).

### Route Groups

| Prefix | Module | Purpose |
|--------|--------|---------|
| `/health`, `/status`, `/health/extended` | `health.py` | Health checks, bridge metrics |
| `/diagnostics/*` | `diagnostics.py` | Full reports, error codes, crash history |
| `/config` | `config.py` | Read/write `config.yaml` (ruamel.yaml, preserves comments; secrets redacted) |
| `/config-bundle` | `config_bundle.py` | Export/import full config bundles |
| `/actions` | `actions.py` | Read/write `actions.mca`, gift picker |
| `/events` | `events.py` | `POST` TikTok events from Bridge |
| `/ws` | `ws.py` | WebSocket for GUI real-time updates (SSE: see overlay/logs/plugins routes) |
| `/logs` | `logs.py` | Unified log stream, crash reports |
| `/plugins`, `/plugins/{name}/*` | `plugins.py`, `plugin_overlay.py`, `plugin_config.py`, `plugin_data.py` | Plugin lifecycle, commands, state, overlays, config, namespaced data store |
| `/hooks` | `hooks.py` | Hook enable/disable, registry, dashboard widgets |
| `/builtins` | `builtins.py` | Built-in feature config/schema (`builtins.random`) |
| `/overlay` | `overlay.py` | Core overlay HTML, SSE, preview, display |
| `/backups` | `backups.py` | List/create/verify/compare/restore config backups |
| `/reactions` | `reactions.py` | Event Reactions editor |
| `/event-commands` | `event_commands.py` | Event-Command Mapper (`data/event_commands.yaml`) |
| `/comment-commands` | `comment_commands.py` | Chat Commands editor (`data/comment_commands.yaml`) |
| `/servers`, `/server_lifecycle` | `servers.py`, `server_lifecycle.py` | Server Manager (PaperMC instances) |
| `/mc_plugins` | `mc_plugins.py` | Minecraft server plugin (jar) management |
| `/updates` | `updater.py` | Version check, update status |
| `/rcon` | `rcon.py` | RCON test/send (direct command gated by `rcon.http_command_api`) |
| `/triggers` | `triggers.py` | Trigger definitions, test execution |
| `/versions` | `versions.py` | PaperMC version list |
| `/reload` | `reload.py` | Runtime reload signals (actions/config/comment_commands/overlay/rcon/hooks) |
| `/revenue` | `revenue.py` | Gift revenue tracking |
| `/sessions`, `/analytics/leaderboard` | `sessions.py`, `analytics.py` | Stream session summaries, viewer lists, leaderboards |
| `/system` | `system.py` | App restart/shutdown |
| `/chatbot` | `chatbot.py` | TikTok chatbot status, login, replies |
| `/notifications` | `notifications.py` | Notification dispatch to channels |
| `/outbound` | `outbound.py` | Outbound channels status/test |

### Services (`src/core/api/services/`)

| Service | Purpose |
|---------|---------|
| `ApiService` (`__init__.py`) | Config read/write, uptime |
| `ActionsService` (`actions.py`) | `.mca` parse/serialize via `core.mca_parser` |
| `TriggerService` (`trigger_service.py`) | TriggerEngine wrapper for API |
| `BridgeMetricsService` (`bridge_metrics.py`) | Fetch metrics from Bridge `/metrics` |
| `BridgePortService` (`bridge_port.py`) | Bridge port discovery |
| `BackupService` (`backups.py`) | Config/action/plugin backup & restore (facade over `core.backup.BackupManager`) |
| `ReactionCatalogService` (`reaction_catalog.py`) | Event-Reaction catalog (`build_reaction_catalog()`) |
| `RconService` (`rcon.py`) | RCON connection pool |
| `AnalyticsService` (`analytics.py`) | Stream session analytics (SQLite) |
| `ConfigBundleService` (`config_bundle.py`) | Full config bundle export/import |
| `ConsoleCapture` (`console_capture.py`) | Minecraft server console capture (`server.console` events) |
| `PluginDiscovery` (`plugin_discovery.py`) | Manifest scanning (`discover_plugins_from_manifests()`) |
| `RevenueService` (`revenue.py`) | Gift revenue tracking |
| `DatapackService` (`datapack.py`) | Datapack generation/management |
| `EventTraceService` (`event_trace.py`) | Recent event/dispatch trace for Diagnostics |
| `PersistenceService` (`persistence_service.py`) | Persistent application state |

---

## 6. Plugin System

### Subprocess Model

- Each plugin runs as a **separate Python subprocess** (`python src/plugins/<name>/main.py`)
- Communication via **HTTP long-poll** to API:
  - `GET /api/v1/plugins/{name}/commands?wait=1` — fetch commands
  - `POST /api/v1/plugins/{name}/command` — enqueue command (from Bridge/hooks/other plugins)
  - `POST/GET /api/v1/plugins/{name}/state` — push/pull overlay state
  - `POST /api/v1/plugins/{name}/overlay-html` — register overlay HTML
  - `GET /api/v1/plugins/{name}/overlay` — serve overlay to OBS
  - `GET /api/v1/plugins/{name}/stream` — SSE for overlay updates

### Manifest (`plugin.json`)

Fields: `name`, `version`, `entry_point`, `display_name`, `min_api_version`, `platform`, `capabilities`, `depends_on`, `accepted_commands`, `emitted_events`, `config_schema`, `update_url`.

### BasePlugin (`src/core/base_plugin.py`)

Provides: `register_handler()`, `push_state()`, `get_overlay_html()`, `run()`, `api_post()`, `send_command()`, config loading with schema validation and healing.

### Bundled Plugin Templates & Built-in Actions

No feature plugins are shipped with the application; plugins are optional and
community-developed. The repository contains only developer templates:

| Name | Dir | Purpose |
|------|-----|---------|
| example_plugin | `src/plugins/example_plugin/` | Scaffold/template for plugin development |
| test | `src/plugins/test/` | Test fixture plugin |

Built-in functionality such as `$random` lives in the core under
`builtins.random` (`GET/PUT /api/v1/builtins/{name}/config`), managed on the
Dashboard's **Built-ins** page — no plugin required.

---

## 7. Hook System

### In-Process Model

- Hooks run **in the Bridge process** (loaded by `main.py` at startup, not subprocesses)
- `hook.json` manifest (similar to plugin.json but simpler)
- `main.py` exports `register(api: HookAPI)`
- HookAPI (`src/core/hook_api.py`): `register_action()`, `register_lifecycle()`,
  `on_live_start()`, `on_live_end()`, `on_unload()`, `register_timer()`,
  `register_event()`, `register_query()`, `query_hook()`, `rcon_enqueue()`,
  `enqueue_trigger()`, `send_overlay_text()`, `get_valid_functions()`,
  `register_dashboard_widget()`, `store_get()`/`store_set()`/`store_delete()`/`store_all()`,
  `publish_event()`, `update_runtime_state()`, `request()`, `log()`, `config()`,
  `get_hook_config()`, `for_hook()`, `clear_hook_registrations()`.
  There is no `api_post()`; use `request()` for HTTP calls to the control plane.

### Import restrictions

- AST-based import allowlist (`src/core/hook_loader.py`): hooks may only import
  `time`, `random`, `logging`, `json`, `datetime`, `re`, `math`, `collections`,
  `itertools`, `functools`, `urllib`, `requests`, plus the first-party
  modules `core.hook_api` and `core.plugin_config`. This is a convenience/lint
  guard against accidental dangerous imports — **not** a security sandbox.
  Hooks are trusted code: they run with full Python capabilities and read
  access to the config.

---

## 8. Configuration System

### User Config (`config/config.yaml`)

- Copied from `defaults/config.yaml` on first run
- Read/written by `ApiService` using **ruamel.yaml** (preserves comments & formatting)
- `auto_update_config: true` merges new keys from defaults on startup (never removes user keys)

### Key Sections

- `api.port` (29185), `server_host` (127.0.0.1 — API bind address **and** bridge RCON target host), `api_key`, `port_policy`
- `config_version`, `config_advanced`, `auto_update_config`, `show_sudo_warning`
- `rcon` (enabled, port 25575, password, `http_command_api` for the Console tab), `shell_actions` (timeout/concurrency limits)
- `minecraft_server_api` (api_port 29187, web_server_port 29188, `queue_pause_on_death`; always active, no `enabled` switch)
- `tiktok` (user, reconnect_delay_seconds, failed_connection_popup_enabled, max_connect_fails, autosave_interval_seconds, diamond_value_usd, follow_tracking, like_rate_limit)
- `like_triggers` (top-level like milestone config)
- `analytics` (SQLite `data/analytics.sqlite3`, privacy flags under `analytics.store`), `gifts` (`auto_sync`, `source`), `builtins.random`, `outbound`
- `overlay` (overlays[], display_mode)
- `console`, `java`, `gui`, `update` (incl. `auto_install`), `shutdown`

Chat Commands live in a separate file: `data/comment_commands.yaml`
(template: `defaults/comment_commands.yaml`).

---

## 9. Actions & Triggers (`data/actions.mca`)

Format: `trigger: action1 ; action2 ; action3`

### Action Prefixes

| Prefix | Handler | Example |
|--------|---------|---------|
| `/` | Datapack function | `/give @a diamond` |
| `!` | RCON direct | `!say Hello` |
| `/command !rc` | Vanilla via RCON | `/command !rc say {user}` |
| `$` | Built-in action (`$random`) or hook action | `$random` |
| `>>` | Core overlay | `>>Title|Subtitle|5` |
| `@name>>` | Named overlay | `@alerts>>Hi|{user}|3` |
| `&` | Shell command | `&notepad.exe` |

### Modifiers

- `;` — chain actions
- `xN` — repeat N times
- `{user}`, `{comment}` — placeholders
- `#` / `##` — comment / disabled trigger

---

## 10. Event-Command Mapper (`data/event_commands.yaml`)

Maps events → commands of installed plugins:

```yaml
event_commands:
  minecraft.player_death:
    - target: my-plugin
      command: on_death
  server.started:
    - target: my-plugin
      command: reset
      args: {reason: startup}
```

Built-in event types include `minecraft.player_death`, `minecraft.player_respawn`,
`server.started`, `server.stopping`, `server.restarting`; plugins can publish
their own event types. Available targets and commands depend on the plugins you
install.

---

## 11. Overlay System

### Core Overlay (Central API)

- Served at `GET /api/v1/overlay?overlay={name}&chroma={bool}`
- SSE stream at `GET /api/v1/overlay/stream`
- `POST /api/v1/overlay/display` — trigger from actions.mca (`>>`)
- `POST /api/v1/overlay/preview` — live theme editor preview

### Plugin Overlays

- Plugin provides HTML via `get_overlay_html()` → `POST /api/v1/plugins/{name}/overlay-html`
- Served at `GET /api/v1/plugins/{name}/overlay`
- SSE at `GET /api/v1/plugins/{name}/stream`
- State via `push_state()` → `POST /api/v1/plugins/{name}/state`

---

## 12. Build & Release (`build.py`)

### Build Tasks (PyInstaller)

| Task | Source | Dest | Notes |
|------|--------|------|-------|
| `start` | `src/python/start.py` | root | Supervisor |
| `app` | `src/python/main.py` | core | Bridge |
| `gui` | `src/python/gui.py` | core | Desktop app (Qt) |
| `overlay` | `src/python/overlay.py` | core | Standalone overlay |
| `server` | `src/python/server.py` | core | API-only server |
| `update` | `src/python/update.py` | root | Self-updater |
| `test_trigger` | `src/python/send_trigger.py` | test | CLI trigger tester |

- Task names (`app`, `gui`, `server`, `update`, `overlay`, `start`, `test_trigger`) are PyInstaller build targets, not necessarily the emitted binary names (e.g. `app` builds the bridge from `src/python/main.py`; `test_trigger` builds the CLI tester from `src/python/send_trigger.py`).
- Qt binaries (gui, overlay, plugins) share a single **PyQt6 runtime** under `core/runtime/`
- Windows: NSIS installer (`installer/install.nsi`) → `%LOCALAPPDATA%\Programs\TikTok2MC` (per-user, no admin)
- Linux: Shell installer (`installer/install_linux.sh`) → `~/.local/share/TikTok2Mc`
- Distribution is installer-only: no portable ZIP/TAR assets are produced or published.
- CI builds versioned assets: `TikTok2MC-v<tool-version>-Windows-Setup.exe`, `TikTok2Mc-v<tool-version>-Linux-Setup.sh`; local `python build.py installer` builds unversioned setup files.

---

## 13. Data Flow Summary

```
TikTok Live
    │
    ▼
TikTokLive Client (Bridge thread)
    │
    ├──▶ EventBus.publish("tiktok.*") ──▶ API Server ──▶ GUI (SSE / WebSocket)
    │
    ▼
Trigger Queue (asyncio)
    │
    ▼
Trigger Worker → TriggerEngine.execute_trigger()
    │
    ├──▶ / (Datapack) → .mcfunction files
    ├──▶ ! (RCON) → RCON Queue → Minecraft Server
    ├──▶ $ (Hook) → HookAPI → Hook handler
    ├──▶ >> (Overlay) → Overlay Manager → SSE → OBS
    ├──▶ & (Shell) → subprocess
    └──▶ @name>> (Named Overlay) → specific overlay channel

Minecraft Server Events (player_death, etc.)
    │
    ▼
Event-Command Mapper (event_commands.yaml)
    │
    ▼
Plugin Commands (HTTP POST /api/v1/plugins/{name}/command)
```

---

## 14. Key Design Principles

1. **Single TriggerEngine** — all trigger execution logic in one place
2. **API as Control Plane** — Bridge, GUI, Plugins, Hooks all talk via HTTP
3. **EventBus for Decoupling** — in-process pub/sub for real-time updates
4. **Supervised Subprocesses** — CrashManager restarts failed components
5. **Config Preserves Comments** — ruamel.yaml for user-friendly config
6. **Schema-Driven GUI** — plugin/hook config_schema generates forms
7. **No Shared State** — plugins/hooks communicate only via API/EventBus

---

## 15. Version Constants (`src/core/version.py`)

| Constant | Value |
|----------|-------|
| `TOOL_VERSION` | `"v2.0.0"` |
| `API_VERSION` | `"2.0.0"` |
| `UPDATER_VERSION` | `"v2.1.0"` |
| `EXPECTED_CONFIG_VERSION` | `"1.2"` |

---

## 16. Error Codes (`src/core/error_codes.py`)

Structured codes: `SUBSYSTEM-NNNN` (e.g., `TIKTOK-0001`, `HOOK-0005`, `API-0001`).
23 subsystems, 7 severity levels (DEBUG..FATAL).
Available via `GET /api/v1/diagnostics/error-codes`.

---

## 17. Developer Tools

| Tool | Purpose |
|------|---------|
| `create_plugin.py` / `create_hook.py` | Scaffold new plugin/hook |
| `src/python/send_trigger.py` | Manual trigger testing (`python src/python/send_trigger.py follow --user X`) |
| `check_deps.py` | Verify/install Python + system dependencies |
| `build.py` | Build binaries, installer, VSIX, run tests |
| `build.py clean` | Delete `build/`, `upload.py` and all `__pycache__/` directories |
| `tools/diff_test_mca.py` | Python↔JS validator parity test |
| `tools/check_gift_assets.py` | Gift catalogue ↔ `assets/gifts_picture` consistency report (`--strict` fails on missing pictures) |
| `tools/update_test/` | Updater E2E harness (mock GitHub Releases) |

Local-only directories are gitignored and safe to delete; they are recreated
on demand: `build/` (via `python build.py clean`), `logs/`,
`docs/api-html/` (via `python build.py docs-html`), `node_modules/` and
`templates/gui/node_modules/` (via `npm ci`), and `tools/Java/` (re-downloaded
when a managed Java runtime is needed).

---

*Generated from code; version values live in `src/core/version.py`. Keep in sync with implementation.*