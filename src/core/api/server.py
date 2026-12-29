"""FastAPI application factory and process-wide startup/shutdown lifecycle."""

import asyncio
import ipaddress
import json
import logging
import os
import secrets
import socket
from collections.abc import Iterable
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.status import HTTP_401_UNAUTHORIZED

from core.api_base import DEFAULT_API_PORT
from core.bridge_auth import ensure_bridge_secret
from core.degraded import report_degraded
from core.error_codes import CONFIG_0009
from core.overlay import set_event_loop
from core.paths import get_root_dir

from .api_key import set_api_key
from .chatbot_status import get_chatbot_status_tracker
from .dashboard_publisher import get_dashboard_publisher
from .eventbus import event_bus
from .gift_image_loader import get_gift_image_loader
from .models import API_VERSION
from .outbound_dispatcher import get_outbound_dispatcher
from .plugin_event_bridge import get_plugin_event_bridge
from .plugin_health import get_plugin_health_monitor
from .plugin_overlay import command_queue
from .plugin_watcher import get_plugin_watcher
from .routes import api_router
from .services import ApiService
from .services.rcon import get_rcon_service
from .tiktok_live import get_tiktok_live_tracker

log = logging.getLogger(__name__)

DEFAULT_PORT = DEFAULT_API_PORT

_LOCALHOSTS = frozenset({"127.0.0.1", "::1", "localhost"})

# Read-only static assets served without an API key: a browser loads the
# dashboard's CSS/JS/images as subresources without the initial ?key=, so they
# cannot attach X-API-Key. All data and control endpoints stay key-protected.
_PUBLIC_STATIC_PREFIXES = ("/gui", "/gifts-pictures")


def _is_public_static_path(path: str) -> bool:
    """Return ``True`` when *path* is a public static asset mount."""
    return any(
        path == prefix or path.startswith(prefix + "/")
        for prefix in _PUBLIC_STATIC_PREFIXES
    )


def _same_host_origin(origin: str, host: str) -> bool:
    """Return ``True`` when an Origin's netloc matches the request Host."""
    if not origin or not host:
        return False
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    if parsed.netloc == host:
        return True
    # Desktop webviews (notably pywebview/WebKitGTK on Linux) may serve the
    # local GUI from a random localhost port (e.g. http://127.0.0.1:22949)
    # while the API listens on 127.0.0.1:29185. Treat loopback origins as
    # same-machine: a malicious web page cannot obtain a localhost origin, and
    # a local process can already call the API directly without a browser.
    origin_host = (parsed.hostname or "").lower()
    return origin_host in _LOCALHOSTS


def _is_local_machine_host(hostname: str | None) -> bool:
    """Whether *hostname* (Host header without port) refers to this machine.

    Loopback names and any IP literal are accepted.  A DNS name is only
    accepted when it is this machine's own hostname — DNS rebinding works
    by pointing a *foreign* domain at 127.0.0.1, which this check detects.
    """
    if not hostname:
        return False
    if hostname in _LOCALHOSTS:
        return True
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        return True
    return hostname.lower() == socket.gethostname().lower()


async def _send_json_error(send, status: int, detail: str) -> None:
    """Send a minimal JSON error response directly over ASGI.

    Used by middleware, which runs before/outside FastAPI's exception
    handling and therefore cannot raise ``HTTPException``."""

    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class LocalOriginGuardMiddleware:
    """Reject browser requests that did not originate from the dashboard.

    Blocks the two browser-based attack classes against a localhost API:

    * **Cross-site request forgery ("drive-by"):** a malicious web page
      makes ``fetch()`` calls to ``http://127.0.0.1:<port>``.  Browsers
      attach a foreign ``Origin`` header (and/or ``Sec-Fetch-Site:
      cross-site``) to such requests — they are rejected with ``403``
      instead of being silently executed.
    * **DNS rebinding:** an attacker domain resolves to ``127.0.0.1``, so
      the request arrives from localhost but carries the attacker's
      hostname in the ``Host`` header.  Requests from localhost clients
      whose ``Host`` is neither a loopback name, an IP literal nor this
      machine's own hostname are rejected as well.

    Non-browser clients (the bridge, plugins, curl, scripts) send neither
    ``Origin`` nor ``Sec-Fetch-Site`` and are unaffected.

    WebSocket connections are covered by the same checks.  This blocks
    cross-site WebSocket hijacking: browsers always attach an ``Origin``
    header to WS handshakes, so a web page cannot open ``ws://`` against
    this API and read the event stream.  A rejected handshake is closed
    before it completes (uvicorn answers with HTTP 403).
    """

    def __init__(self, app, extra_origins: Iterable[str] = ()) -> None:
        """Wrap *app* and allow the given additional origins.

        ``extra_origins`` is stored as a frozenset for O(1) membership checks."""

        self.app = app
        self.extra_origins = frozenset(extra_origins)

    async def __call__(self, scope, receive, send) -> None:
        """Reject browser requests that are cross-origin or rebound.

        Checks the ``Origin`` and ``Sec-Fetch-Site`` headers, and for loopback
        clients also validates the ``Host`` header. Non-HTTP scopes and trusted
        requests are forwarded unchanged."""

        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)

        origin = headers.get("origin")
        if origin is not None and not (
            origin in self.extra_origins
            or _same_host_origin(origin, headers.get("host", ""))
        ):
            await self._reject(scope, send, "Cross-origin request rejected")
            return

        if headers.get("sec-fetch-site") == "cross-site":
            await self._reject(scope, send, "Cross-site request rejected")
            return

        client = scope.get("client")
        client_host = client[0] if client else ""
        if client_host in _LOCALHOSTS:
            host_header = headers.get("host", "")
            hostname = urlsplit(f"//{host_header}").hostname if host_header else None
            if not _is_local_machine_host(hostname):
                await self._reject(scope, send, "Invalid Host header")
                return

        await self.app(scope, receive, send)

    @staticmethod
    async def _reject(scope, send, detail: str) -> None:
        """Reject a request with JSON 403, or close a WebSocket handshake.

        WebSockets are closed with code 1008 before the handshake completes."""

        if scope["type"] != "websocket":
            await _send_json_error(send, 403, detail)
            return
        # Reject the WebSocket handshake before accepting it.
        await send({"type": "websocket.close", "code": 1008})


class SameHostCORSMiddleware:
    """Reflect an Origin only when it belongs to the server's own host.

    The desktop GUI (pywebview) and any LAN browser that opens the
    dashboard at ``http://<server-host>:<port>`` send an ``Origin`` whose
    host matches the request's ``Host`` header — those are allowed and the
    origin is echoed.  Foreign origins never match, so no CORS headers are
    reflected to arbitrary pages.  Note that reflection alone does not
    block cross-origin *execution*; request rejection is handled by
    :class:`LocalOriginGuardMiddleware`.
    """

    def __init__(self, app, extra_origins: Iterable[str] = ()) -> None:
        """Wrap *app* and allow the given additional origins."""
        self.app = app
        self.extra_origins = frozenset(extra_origins)

    async def __call__(self, scope, receive, send) -> None:
        """Reflect CORS headers when the origin matches the request host.

        Preflight requests are answered directly; normal requests are forwarded
        with the CORS headers appended to the response start message. Foreign
        origins pass through without CORS headers."""

        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        origin = headers.get("origin")
        if origin is None or not (
            origin in self.extra_origins
            or _same_host_origin(origin, headers.get("host", ""))
        ):
            await self.app(scope, receive, send)
            return

        origin_bytes = origin.encode()
        if scope["method"] == "OPTIONS":
            allow_headers = headers.get("access-control-request-headers", "")
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [
                        (b"access-control-allow-origin", origin_bytes),
                        (b"access-control-allow-credentials", b"true"),
                        (
                            b"access-control-allow-methods",
                            b"GET, POST, PUT, PATCH, DELETE, OPTIONS",
                        ),
                        (b"access-control-allow-headers", allow_headers.encode()),
                        (b"access-control-max-age", b"600"),
                        (b"vary", b"origin"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_with_cors(message):
            """Add the reflected CORS headers to a response start message."""
            if message["type"] == "http.response.start":
                message = dict(message)
                message["headers"] = [
                    *message.get("headers", []),
                    (b"access-control-allow-origin", origin_bytes),
                    (b"access-control-allow-credentials", b"true"),
                    (b"vary", b"origin"),
                ]
            await send(message)

        await self.app(scope, receive, send_with_cors)


def _discover_hooks_at_startup() -> None:
    """Auto-discover hooks from filesystem and populate the hook registry.

    Mirrors what PluginWatcher does for plugins — ensures hooks appear
    in the GUI immediately without waiting for the bridge process.
    """
    try:
        from core.hook_loader import _discover_hook_dirs
        from core.hook_registry import get_hook_registry

        discovered = _discover_hook_dirs()
        hook_infos = []
        for info in discovered:
            hook_infos.append(
                {
                    "name": info["name"],
                    "version": info["version"],
                    "display_name": info["display_name"],
                    "description": info["description"],
                    "author": info["author"],
                    "capabilities": info["capabilities"],
                    "plugin": info["plugin"],
                    "update_url": info["update_url"],
                    "source": info["source"],
                }
            )
        registry = get_hook_registry()
        new_count = registry.sync_from_discovery(hook_infos)
        active_names = {info["name"] for info in discovered}
        cleaned = registry.clean_stale(active_names)
        if new_count or cleaned:
            log.info(
                "[HOOK] Auto-discovered: %d new, %d removed at startup",
                new_count,
                cleaned,
            )
        else:
            log.info("[HOOK] Auto-discovered %d hook(s) at startup", len(discovered))
    except Exception as exc:  # hook discovery must never block API startup
        log.warning("[HOOK] Auto-discovery at startup failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start and stop all API-owned background services.

    Startup prepares the shutdown secret, event loop bindings, watchers,
    health monitoring, event bridges, trackers, the background gift catalog
    and image loader, and RCON. Shutdown disconnects RCON and stops every
    service in reverse order.
    Individual optional steps are best effort so the API still starts when
    they fail; ``CancelledError`` during shutdown is propagated so uvicorn can
    close its listener and the supervisor process can exit."""

    from core.event_command_mapper import get_event_command_mapper

    log.info("API server v%s starting up ...", API_VERSION)
    log.info(
        "CORS reflects same-host origins (local GUI + LAN dashboard); "
        'use create_app(cors_origins=["*"]) to open for development'
    )
    # Persist the shutdown signature secret now so the GUI can sign its
    # (future) shutdown requests. The GUI re-reads the file per request.
    try:
        from core.api.shutdown_signature import ensure_secret

        ensure_secret()
        log.info("Shutdown signature secret ready")
    except Exception as exc:  # secret creation must never block startup
        log.warning("Could not prepare shutdown signature secret: %s", exc)
    set_event_loop(asyncio.get_running_loop())
    command_queue.set_loop(asyncio.get_running_loop())
    get_plugin_watcher().start()
    _discover_hooks_at_startup()
    await get_plugin_health_monitor().start()
    get_event_command_mapper().start()
    get_plugin_event_bridge().start()
    get_outbound_dispatcher().start()
    get_dashboard_publisher().start()
    get_tiktok_live_tracker().start()
    get_chatbot_status_tracker().start()
    # Auto-sync the gift catalog and download missing icons in a supervised
    # background task at boot so startup (and image serving) never blocks.
    # Failures are reported via the loader without affecting the stale catalog.
    # Tests set T2M_DISABLE_GIFT_SYNC=1 so the boot sync never hits the network.
    get_gift_image_loader().bind_loop()
    try:
        cfg = ApiService().read_config()
        gifts_cfg = cfg.get("gifts", {}) or {}
        disable_sync = os.environ.get("T2M_DISABLE_GIFT_SYNC", "") in ("1", "true")
        if gifts_cfg.get("auto_sync", True) and not disable_sync:
            get_gift_image_loader().start(source=gifts_cfg.get("source", "auto"))
    except Exception as exc:  # config read may fail; sync is optional
        log.warning("Gift catalog sync skipped: could not read config")
        report_degraded(
            CONFIG_0009,
            "gift_catalog",
            f"Gift catalog sync skipped: could not read config ({exc})",
        )
    # Pre-configure RCON from config for the console feature
    try:
        cfg = ApiService().read_config()
        rcon_cfg = cfg.get("rcon", {})
        get_rcon_service().configure(
            host=rcon_cfg.get("host", "localhost"),
            port=rcon_cfg.get("port", 25575),
            password=rcon_cfg.get("password", ""),
        )
    except (
        Exception
    ) as exc:  # RCON is optional; console auto-configures on first request
        log.warning(
            "Could not read RCON config — console will auto-configure on first request"
        )
        report_degraded(
            CONFIG_0009,
            "rcon_service",
            f"RCON pre-configuration skipped: could not read config ({exc})",
        )

    await event_bus.publish("server.started", {"version": API_VERSION})
    # ``asyncio.CancelledError`` is deliberately NOT swallowed here: it must
    # propagate so uvicorn closes its listener socket and ``Server.serve()``
    # actually returns.  Swallowing it leaves the port bound and the
    # supervisor process alive after shutdown.  The cleanup below still runs.
    try:
        yield
    finally:
        await get_gift_image_loader().stop()
        await get_rcon_service().disconnect()
        await get_plugin_event_bridge().stop()
        await get_outbound_dispatcher().stop()
        await get_dashboard_publisher().stop()
        await get_tiktok_live_tracker().stop()
        await get_chatbot_status_tracker().stop()
        await get_event_command_mapper().stop()
        await get_plugin_health_monitor().stop()
        get_plugin_watcher().stop()
        await event_bus.publish("server.stopping", {})
        log.info("API server shutting down ...")


def create_app(
    title: str = "TikTok2MC API",
    version: str = API_VERSION,
    cors_origins: list[str] | None = None,
    api_key: str = "",
) -> FastAPI:
    """Build and return a configured FastAPI application instance.

    Parameters
    ----------
    title:
        Application title shown in the OpenAPI docs.
    version:
        API version string.
    cors_origins:
        Optional explicit list of allowed origins for CORS.  When omitted,
        the ``SameHostCORSMiddleware`` reflects any origin whose host
        matches the request (local GUI and LAN dashboard) and the
        ``LocalOriginGuardMiddleware`` rejects cross-origin, cross-site
        and DNS-rebinding requests outright.  Pass ``["*"]`` only for
        development — it disables both middlewares.
    api_key:
        Optional API key for authentication.  When set, all non-localhost
        requests to data/control endpoints must include the ``X-API-Key``
        header (or ``?key=`` query parameter for SSE); read-only static UI
        assets under ``/gui`` and ``/gifts-pictures`` are public so browsers
        can load the dashboard's styles, scripts and images.  Empty means
        authentication is disabled.  Non-string values from YAML are
        normalized to ``str`` so authentication fails closed instead of
        raising ``TypeError`` on remote requests.

    Returns
    -------
    FastAPI
        Ready-to-serve application.
    """
    api_key = set_api_key(api_key)
    # Create the bridge token before any child process starts so the bridge
    # can authenticate its reserved-event publishes from the first request.
    ensure_bridge_secret()
    app = FastAPI(
        title=title,
        version=version,
        lifespan=lifespan,
    )

    if cors_origins is not None:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    else:
        app.add_middleware(SameHostCORSMiddleware)
        # Rejects (not just de-CORS) cross-origin / rebinding requests.
        # Only active in the default mode — an explicit cors_origins list
        # is the documented development escape hatch and replaces the
        # whole origin-protection stack.
        app.add_middleware(LocalOriginGuardMiddleware)

    class CancelledErrorMiddleware:
        """Suppress CancelledError spam when clients disconnect or the server shuts down."""

        def __init__(self, app):
            """Store the wrapped ASGI application."""
            self.app = app

        async def __call__(self, scope, receive, send):
            """Convert client disconnects into a 499 response when possible.

            Non-HTTP scopes are passed through. If the client is already gone while
            sending the response, the send error is ignored."""

            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return
            try:
                await self.app(scope, receive, send)
            except asyncio.CancelledError:
                # Client disconnected or the supervisor is shutting down.
                # Send a 499 (client closed request) if possible, then stop.
                try:
                    await send(
                        {"type": "http.response.start", "status": 499, "headers": []}
                    )
                    await send({"type": "http.response.body", "body": b""})
                except Exception:  # client already gone; nothing more to do
                    pass

    app.add_middleware(CancelledErrorMiddleware)

    app.include_router(api_router)

    if api_key:

        @app.middleware("http")
        async def check_api_key(request: Request, call_next):
            """Enforce the optional API key for non-local HTTP requests.

            CORS preflights, localhost clients and public static UI assets
            bypass the check.  Remote clients must send ``X-API-Key`` (or
            ``?key=`` for SSE clients, which cannot set headers); a missing or
            wrong key yields HTTP 401.
            """
            # CORS preflights carry no API key by design; the actual request
            # (which does send it) is still checked below.
            if request.method == "OPTIONS":
                return await call_next(request)

            # Browser subresources (<link>, <script>, <img>) cannot carry the
            # key from the initial page URL; the static files hold no secrets.
            if _is_public_static_path(request.url.path):
                return await call_next(request)

            client_host = request.client.host if request.client else ""

            if client_host not in _LOCALHOSTS:
                # Header is preferred; the ?key= query parameter exists so
                # EventSource (SSE) clients can authenticate — they cannot
                # set custom headers.
                req_key = request.headers.get("X-API-Key", "")
                if not req_key:
                    req_key = request.query_params.get("key", "")
                if not secrets.compare_digest(req_key, api_key):
                    return JSONResponse(
                        {
                            "detail": "Missing or invalid API key. Provide X-API-Key header."
                        },
                        status_code=HTTP_401_UNAUTHORIZED,
                    )
            return await call_next(request)

    # Serve the central GUI dashboard at /gui
    # Release layout: <active-app-dir>/core/templates/gui/
    #                 or <root>/core/templates/gui/
    # Dev layout:     <root>/templates/gui/
    root = get_root_dir()
    try:
        from core.paths import get_active_app_dir

        _active = get_active_app_dir()
    except Exception:
        _active = None
    gui_candidates = []
    if _active is not None:
        gui_candidates.append(_active / "core" / "templates" / "gui")
    gui_candidates.append(root / "core" / "templates" / "gui")
    gui_candidates.append(root / "templates" / "gui")
    gui_dir = next((p for p in gui_candidates if p.exists()), None)
    if gui_dir is not None:
        app.mount(
            "/gui",
            StaticFiles(directory=str(gui_dir), html=True),
            name="gui",
        )

    # Serve gift images at /gifts-pictures. Release builds omit the bundled
    # picture directory, so create it before mounting (best-effort under the
    # test WriteGuard) to serve background-downloaded icons without a restart.
    from core.paths import get_gift_pictures_dir

    gifts_pics = get_gift_pictures_dir()
    try:
        gifts_pics.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    if gifts_pics.is_dir():
        app.mount(
            "/gifts-pictures",
            StaticFiles(directory=str(gifts_pics)),
            name="gifts_pictures",
        )

    return app
