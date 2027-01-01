---
name: tiktok2mc
description: Helps users set up and troubleshoot TikTok2Mc, a desktop tool that connects TikTok Live events to a Minecraft Java server. Use when the user asks about TikTok2Mc setup, config.yaml, actions.mca, comment commands, overlays, OBS browser sources, plugins, hooks, or release-install troubleshooting.
---

# TikTok2Mc Support

Use this skill when helping someone configure or troubleshoot TikTok2Mc.

## What TikTok2Mc is

TikTok2Mc listens to a TikTok Live stream and turns events into actions for a Minecraft Java server. Common events are gifts, follows, likes, chat messages, joins, and shares. Actions can run Minecraft commands, show on-screen overlay messages, call hooks/plugins, or run local commands.

## Know which files you can access

Only give instructions based on files that actually exist.

- **Release install (most users):** there is no source code. Expect files like `start.exe`/`start.bin`, `gui.exe`/`gui.bin`, `config/config.yaml`, `config/config.default.yaml`, `data/actions.mca`, `data/comment_commands.yaml`, `README.md`, `LICENSE`, `plugins/`, `hooks/`, `server/`, `logs/`, and `versions/`. There is usually no `src/`, no `tests/`, and no `build.py`.
- **Self-built/source checkout:** the repository may include `src/`, `docs/`, `AGENTS.md`, `build.py`, and tests. Use those only if they are present.
- **If a needed detail is not in the release files:** say so clearly and check the official GitHub repository: <https://github.com/TechnikLey/Tiktok2Mc>. Do not invent hidden files or settings.

## Quick start (release users)

1. Start TikTok2Mc with `start.exe` (Windows) or `sudo ./start.bin` (Linux).
2. Open the Dashboard at `http://127.0.0.1:29185`.
3. Set the TikTok username (without `@`) and a secure RCON password.
4. Make sure Minecraft uses the same RCON host/port/password as configured.
5. Go live on TikTok before expecting live TikTok events.

Manual trigger testing is possible without going live by using the included trigger test program if it exists (`test_trigger.exe` / `test_trigger.bin` / `send_trigger.py` in source builds).

## Files to edit

| File | Use |
|---|---|
| `config/config.yaml` | Main settings. Change this file, not the default template. |
| `config/config.default.yaml` | Reference template. Do not treat it as the active config. |
| `data/actions.mca` | Maps TikTok events to actions. |
| `data/comment_commands.yaml` | Chat command rules and permissions. |

Before suggesting edits, read the file first and keep the user's existing formatting and values.

## `actions.mca` format

Each non-comment line uses:

```text
trigger:command
```

Use `#` for comments. Use `##` at the start of a line to disable an action but keep it as a template.

Common triggers:

- `follow`, `join`, `comment`, `share`, `likes`, `like_2`
- a gift ID such as `5655`
- a gift name such as `Rose` (quote names with spaces: `'Tom the Tomato'`)

Command prefixes:

| Prefix | Meaning | Example |
|---|---|---|
| `/` | Minecraft command (datapack/vanilla path) | `/give @a minecraft:diamond 1` |
| `/... !rc` | Minecraft command sent through RCON, useful for placeholders | `/say {user} sent a gift! !rc` |
| `!` | Direct RCON/plugin-style command | `!say Hello` |
| `$` | Built-in action (`$random`) or hook action | `$random` |
| `>>` | Overlay message | `>>New Follower!|{user}|5` |
| `@slot>>` | Overlay message in a named slot | `@top>>Hello|World|5` |
| `&` | Local shell command on the PC running TikTok2Mc | `&echo hello` |

Useful rules:

- Chain commands with `;`
- Repeat a command with `xN` (for example `x3`)
- `{user}` is replaced by the viewer name in supported command paths
- `{comment}` is only available for the `comment` trigger
- Do not claim shell commands support every placeholder or shell feature; keep examples simple and safe

## Comment commands

Comment commands are configured in `data/comment_commands.yaml`.

Safety rules:

- Keep `mode: deny-all` when broad roles like `all`, `fanclub`, or `superfan` are allowed.
- RCON commands can affect the Minecraft server directly. Only suggest safe, explicit command allowlists.
- Explain the risk before enabling powerful commands.

## Overlays

Overlays are served by the local API (default `http://127.0.0.1:29185`). Add them as an OBS Browser Source.

Common URLs:

- `http://127.0.0.1:29185/api/v1/overlay?overlay=default`
- `http://127.0.0.1:29185/api/v1/overlay?overlay=default&chroma=true`
- `http://127.0.0.1:29185/api/v1/plugins/<plugin-name>/overlay` (only when that plugin is installed and enabled)

If an overlay does not load, check that TikTok2Mc is running, the port matches `config/config.yaml`, and the plugin is enabled.

## Troubleshooting checklist

- **No TikTok events:** the TikTok account must be live; username must be correct (no `@`).
- **Minecraft commands do nothing:** check RCON is enabled, host/port/password match, and the Minecraft server is running.
- **Dashboard not reachable:** confirm TikTok2Mc is running and use `http://127.0.0.1:29185` (or the configured port).
- **Windows Defender warning:** this can be a false positive for unsigned PyInstaller builds. Tell the user to verify the release checksum before allowing it.
- **Linux permission warning:** running the tool may require `sudo` depending on setup.
- **Plugin missing:** plugins are not bundled in the normal release; they must be installed separately.

## How to respond

- Be practical and user-facing. Avoid internal code/file names unless the user asked or they exist in the user's install.
- Give exact file paths and small examples.
- Do not invent config keys, command prefixes, or plugin names.
- If you are not sure, say what to check.
- When changing files, make the smallest safe change.
