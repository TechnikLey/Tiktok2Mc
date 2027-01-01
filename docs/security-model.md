# Security model & trust boundaries

This document describes who may talk to TikTok2MC, which components are
trusted, and what the optional protections actually defend against. It is a
threat model, not a hardening checklist — the goal is to make deliberate
decisions instead of implying protections that do not exist.

## Processes

| Process | Role | Trust level |
|---|---|---|
| `start` (supervisor) | Owns the control plane, spawns children | Trusted |
| `gui` (pywebview shell) | Desktop UI, signs shutdown requests | Trusted |
| `main` (bridge) | Reads TikTok events, runs actions/RCON | Trusted |
| Plugins | Separate processes, talk HTTP to the API | Semi-trusted |
| Hooks (`src/hooks/*`) | In-process Python modules loaded by the Bridge | Trusted (arbitrary code) |
| Browser dashboard | Served by the API, talks REST/SSE/WS | Untrusted |

"Trusted" means the component can execute arbitrary code or commands as the
user who runs TikTok2MC. Plugins and hooks are installed by the user and are
therefore part of the trusted computing base once enabled: their manifest,
`config_schema` and AST import allowlist are convenience guards, **not** a
security sandbox (the optional Plugin Sandbox feature was removed). The
`permissions` field in a plugin/hook manifest is an opt-in API whitelist, not
an isolation boundary.

## The loopback boundary

The API binds to `server_host` (default `127.0.0.1`, see
`defaults/config.yaml`). Requests from `127.0.0.1`, `::1` and `localhost`
bypass the API-key check; all other clients must authenticate with
`X-API-Key` (HTTP/WS) or `?key=` (SSE, which cannot set headers). Read-only
static dashboard files (`/gui`, `/gifts-pictures`) are public so a browser
can load the page, its styles, scripts and images; they contain no secrets or
control functionality.

Consequences:

- **Any local process can control the API without a key.** The boundary is
  the operating-system user account, not the loopback interface. Malware or a
  browser page that reaches the API from the same machine is not stopped by
  the key.
- `LocalOriginGuardMiddleware` rejects cross-origin, cross-site and
  DNS-rebinding browser requests, which blocks the common "malicious website
  talks to your localhost service" attack. It is not a substitute for the key
  on an exposed interface.
- When `server_host` is not loopback and `api_key` is empty, `start.py` logs a
  loud startup warning (`_warn_exposed_api`). The application still starts so
  an intentional LAN setup is not broken, but anyone on the network can run
  the actions in `data/actions.mca`, including `&` shell commands.

If the API must be reachable from the LAN, set `api_key` and put the service
behind a firewall or reverse proxy that terminates TLS. Remote Connect supports
both `http://` and `https://`, sends the key in `X-API-Key`, and blocks
unexpected redirects so the key cannot leak to another host.

## Reserved events and the bridge token

The bridge marks `tiktok.*` and `minecraft.*` events with
`X-T2M-Source: bridge`. Because any client can set a header, the API also
requires the per-install token in `X-T2M-Bridge-Token`. The token is created by
`core.bridge_auth.ensure_bridge_secret()` in the runtime directory and read by
both processes.

This prevents a remote or browser client from injecting fake core events. It
does **not** isolate local processes from each other: any process that can read
the runtime directory can read the token. Local isolation is out of scope for
an application that already permits shell actions.

## Shutdown and restart

- `POST /shutdown/now` requires an HMAC-SHA256 signature (`X-Shutdown-*`
  headers) over method, path, timestamp, nonce and identity from the local GUI,
  or a valid `X-API-Key` from an authenticated Remote Connect client. Every
  attempt is audited. The browser dashboard has neither the runtime secret nor
  an API key on loopback, so it cannot shut the backend down directly.
- `POST /restart` is recoverable and intentionally does not require the HMAC
  signature. It is restricted to loopback clients unless `api_key` is
  configured; a remote caller without a key gets HTTP 403.

## Configuration, uploads and updates

- Config reads redact secret keys and credentials embedded in webhook URLs.
  Echoing a redacted config back preserves the stored secret; the
  `__REDACTED__` placeholder is never written to disk outside bundle exports.
- Plugin, hook and server-instance names are validated as single path
  segments before being joined to a directory. Uploads and archive extraction
  reject traversal, symlinks and oversized payloads.
- Plugin/hook updates are only accepted from URLs that declare a checksum
  (GitHub asset digest or `.sha256` companion). A missing checksum fails the
  update instead of installing unverified code.

## Hooks and shell actions

Hooks run **in the Bridge process** (`src/python/main.py`) and may import
arbitrary modules; the API process only discovers hook directories and manages
the registry. The loader isolates exceptions and reloads, but it cannot safely
interrupt a hook that blocks forever. Treat third-party hooks like any other
code you install.

`&` actions in `data/actions.mca` execute programs without a shell, using
POSIX quoting rules. This blocks shell metacharacter injection but not the
command itself: a trigger author can run any executable the user can run.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Contact the
maintainers privately with a reproduction and the affected version, then give
them time to release a fix before disclosure.
