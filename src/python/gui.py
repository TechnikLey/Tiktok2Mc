#!/usr/bin/env python3
"""TikTok2Mc — Central GUI (pywebview shell).

Opens a local launcher dashboard that works without the API server.
Users can start the API server on-demand from within the GUI.
Supports --gui-hidden for headless mode.
"""

import argparse
import atexit
import base64
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

# Ensure src/ is on the path for development runs.
_src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _src not in sys.path:
    sys.path.insert(0, _src)

from core.api.shutdown_signature import make_headers  # noqa: E402
from core.api_base import get_api_port  # noqa: E402
from core.crash_manager import get_crash_manager  # noqa: E402
from core.error_codes import CHATBOT_0004  # noqa: E402
from core.health_monitor import HealthState, get_health_monitor  # noqa: E402
from core.logger import (  # noqa: E402
    handle_unhandled_exception,
    initialize_logging,
    install_global_exception_hook,
    start_heartbeat,
)
from core.paths import get_base_dir, get_root_dir, get_runtime_dir  # noqa: E402
from core.qt_hints import linux_install_hint  # noqa: E402

log = initialize_logging(__name__)

BASE_DIR = get_base_dir()
ROOT_DIR = get_root_dir()
# The supervisor exports RESOLVED_PORT_API_PORT when port_policy.auto_resolve
# relocated the API port; fall back to the default when unset (standalone runs).
API_PORT = str(get_api_port())
API_URL = f"http://127.0.0.1:{API_PORT}"
GUI_URL = f"{API_URL}/gui/index.html"
# Release layout: <active-app-dir>/core/templates/gui/  |  <root>/core/templates/gui/  |  Dev: templates/gui/
from core.paths import get_active_app_dir as _gad  # noqa: E402

_active = _gad()


def _find_launcher_html() -> Path:
    """Return the launcher page for the active layout.

    Release layouts ship ``core/templates/gui/launcher.html``; a development
    checkout keeps it under ``templates/gui/``.  The last path is returned even
    when missing so callers get a stable, non-optional path and can report the
    error themselves.
    """
    for _cand in (
        (_active / "core" / "templates" / "gui" / "launcher.html") if _active else None,
        ROOT_DIR / "core" / "templates" / "gui" / "launcher.html",
        ROOT_DIR / "templates" / "gui" / "launcher.html",
    ):
        if _cand is not None and _cand.exists():
            return _cand
    return ROOT_DIR / "core" / "templates" / "gui" / "launcher.html"


LAUNCHER_HTML: Path = _find_launcher_html()

IS_WINDOWS = sys.platform == "win32"


def _is_root() -> bool:
    """Whether the process runs as root on POSIX.

    ``os.geteuid`` does not exist on Windows; the platform check keeps the
    GUI importable there (the supervisor is always started as the current
    user on Windows).
    """
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid and geteuid() == 0)


SUFFIX = ".exe" if IS_WINDOWS else ".bin"


def _find_start_executable() -> Path:
    """Resolve the supervisor executable across flat and versioned layouts.

    In a versioned install the GUI runs from ``<root>/app-<ver>/core/`` while
    ``start.exe`` stays at the install root so it can outlive app updates.
    Flat installs keep both binaries directly under the install root, and the
    final fallback covers source trees and unusual unpack layouts.

    Returns:
        The first existing supervisor path; when none exists, the expected
        install-root path is returned so callers can report it consistently.
    """
    candidates = (
        ROOT_DIR / f"start{SUFFIX}",
        BASE_DIR.parent / f"start{SUFFIX}",
        BASE_DIR.parent.parent / f"start{SUFFIX}",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return candidates[0].resolve()


START_EXE = _find_start_executable()

_full_system_proc = None
_start_error: str | None = None
_start_log_file: Path | None = None
_window = None
# Set once the launcher navigates to a remote instance, so the local
# api-ready poll thread cannot switch the window back to the local dashboard.
_remote_connected = threading.Event()

GUI_LOCKFILE = (ROOT_DIR / "tmp" / "gui.lock").resolve()
SHUTDOWN_PENDING = (ROOT_DIR / "tmp" / "shutdown_pending").resolve()
SHUTDOWN_STATE_FILE = (
    ROOT_DIR / "data" / "diagnostics" / "shutdown_state.json"
).resolve()
_shutdown_watchdog_timer = None

# ── TikTok webview login (docs/plans/CHATBOT.md §4, Variante B) ──
TIKTOK_LOGIN_URL = "https://www.tiktok.com/login"
TIKTOK_LOGIN_TIMEOUT_S = 300.0
_login_lock = threading.Lock()
_login_state: dict[str, Any] = {
    "state": "idle",  # idle | waiting | success | cancelled | timeout | error
    "masked_session_id": None,
    "error": "",
}


def _set_login_state(state: str, masked: str | None = None, error: str = "") -> None:
    """Publish the TikTok login state for the web UI.

    Args:
        state: Coarse state name such as ``idle``, ``waiting`` or ``error``.
        masked: Masked session identifier safe to show in the browser.
        error: Human-readable error message; empty when there is no error.

    The shared dictionary is updated under ``_login_lock`` because the login
    worker publishes from a background thread while the GUI reads it."""

    with _login_lock:
        _login_state["state"] = state
        _login_state["masked_session_id"] = masked
        _login_state["error"] = error


def _tiktok_login_worker() -> None:
    """Open the TikTok login window and capture the session cookies.

    Runs on a supervised thread.  Polls ``Window.get_cookies()`` until a
    ``sessionid`` cookie appears (successful login), the user closes the
    window, or the timeout hits.  On success the credentials are stored
    encrypted via :mod:`core.chatbot_session` — the raw value never
    reaches JavaScript or the log.
    """
    try:
        import webview
    except ImportError as exc:
        _set_login_state("error", error=f"pywebview missing: {exc}")
        return

    from core.chatbot_session import (
        extract_session_cookies,
        request_bridge_reload,
        save_chatbot_session,
    )

    closed = threading.Event()

    def _on_closed() -> None:
        """Signal that the user closed the login window.

        Sets the ``closed`` event so the polling loop can stop waiting for a
        ``sessionid`` cookie."""

        closed.set()

    try:
        login_window = webview.create_window(
            "TikTok Login",
            TIKTOK_LOGIN_URL,
            width=430,
            height=760,
            resizable=True,
            on_top=True,
        )
    except Exception as exc:  # backend may refuse extra windows
        log.warning("[TIKTOK-LOGIN] Could not open login window: %s", exc)
        _set_login_state("error", error=f"{type(exc).__name__}: {exc}")
        return
    if login_window is None:  # defensive: backend returned no window handle
        _set_login_state("error", error="window handle missing")
        return

    login_window.events.closed += _on_closed
    log.info("[TIKTOK-LOGIN] Login window opened")

    deadline = time.monotonic() + TIKTOK_LOGIN_TIMEOUT_S
    creds: tuple[str, str] | None = None
    while time.monotonic() < deadline:
        if closed.is_set():
            _set_login_state("cancelled")
            return
        try:
            creds = extract_session_cookies(login_window.get_cookies() or [])
        except Exception as exc:  # page not loaded yet / backend hiccup
            log.debug("[TIKTOK-LOGIN] Cookie poll failed: %s", exc)
        if creds:
            break
        time.sleep(1.0)

    try:
        login_window.destroy()
    except Exception:  # window may already be gone
        pass

    if not creds:
        _set_login_state("timeout")
        log.warning("[TIKTOK-LOGIN] Timed out without a session cookie")
        return

    session_id, tt_target_idc = creds
    try:
        info = save_chatbot_session(session_id, tt_target_idc)
    except Exception as exc:  # validation/storage errors surface to the GUI
        _set_login_state("error", error=f"{type(exc).__name__}: {exc}")
        get_crash_manager().report_error(
            CHATBOT_0004, detail=f"{type(exc).__name__}: {exc}"
        )
        return

    request_bridge_reload()
    masked = str(info.get("masked_session_id") or "")
    _set_login_state("success", masked=masked)
    log.info("[TIKTOK-LOGIN] Session stored (%s)", masked or "?")


def _check_xcb_cursor() -> bool:
    """Return True if libxcb-cursor.so.0 is available (required by Qt6 >= 6.5)."""
    if sys.platform != "linux":
        return True
    import ctypes

    for name in ("libxcb-cursor.so.0", "libxcb-cursor.so"):
        try:
            ctypes.CDLL(name)
            return True
        except OSError:
            continue
    return False


_DISPLAY_ENV_VARS = (
    "DISPLAY",
    "XAUTHORITY",
    "WAYLAND_DISPLAY",
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
)


def _display_env() -> dict[str, str]:
    """Forward the current display/graphical session vars.

    pkexec sanitizes the environment and drops these, so the elevated
    supervisor would otherwise have no display context — breaking both
    "Open Folder" (file manager can't show a window) and any graphical
    children. Returning only currently-set values keeps the child env sane.
    """
    return {k: v for k, v in os.environ.items() if k in _DISPLAY_ENV_VARS}


def _ensure_launcher_runtime_link() -> None:
    """Repair the root ``_internal`` symlink before spawning ``start.bin``.

    The GUI runs from ``<active_app_dir>/core`` and therefore knows where the
    shared PyInstaller runtime lives. On versioned installs whose root symlink
    still points at the pre-migration flat path, ``start.bin`` fails to load
    ``libpython`` (sudo exit 255). Repairing the link here heals such installs
    immediately, without requiring a launcher boot or reinstall.
    """
    if IS_WINDOWS:
        return
    try:
        from core.update_engine.launch_layout import ensure_launcher_runtime_link

        runtime = (BASE_DIR / "_internal").resolve()
        if not runtime.is_dir():
            return
        ensure_launcher_runtime_link(
            ROOT_DIR, BASE_DIR.parent, runtime_internal=runtime
        )
    except (ImportError, OSError) as exc:
        log.debug("Could not repair launcher runtime link: %s", exc)


def _api_ready(timeout: float = 1.0) -> bool:
    """Quick check if the API health endpoint responds."""
    try:
        with urllib.request.urlopen(
            f"{API_URL}/api/v1/health", timeout=timeout
        ) as resp:
            return resp.status == 200
    except OSError:
        return False


def _api_reachable(timeout: float = 1.0) -> bool:
    """Raw HTTP check — returns True if the API health endpoint responds.

    Unlike :func:`_api_ready`, this ignores any in-progress shutdown state
    and is used by the atexit cleanup handler which *must* reach the API
    to request a graceful shutdown.
    """
    try:
        with urllib.request.urlopen(
            f"{API_URL}/api/v1/health", timeout=timeout
        ) as resp:
            return resp.status == 200
    except OSError:
        return False


def _signed_shutdown_headers(identity: str) -> dict[str, str] | None:
    """Build the signed headers for a shutdown request (or None on failure).

    A valid HMAC signature is appended for every shutdown call so the API
    can verify — and later audit — exactly who requested the shutdown.
    """
    headers = make_headers(identity)
    if not headers:
        log.warning(
            "[SHUTDOWN-AUTH] Cannot sign shutdown request — no shared secret "
            "available yet (identity=%s). The API will reject the request.",
            identity,
        )
        return None
    log.debug("[SHUTDOWN-AUTH] Signed shutdown request (identity=%s)", identity)
    return headers


def _is_sudo_password_failure(stderr: str) -> bool:
    """Return True when sudo stderr indicates an authentication failure.

    Args:
        stderr: Captured stderr/stdout text from a sudo invocation.

    Returns:
        ``True`` when the text contains a known sudo password/auth marker.
    """
    text = (stderr or "").lower()
    markers = (
        "incorrect password",
        "sorry, try again",
        "no password was provided",
        "a password is required",
        "password attempt",
        "authentication failure",
        "falsches passwort",
        "passwortversuch",
        "authentifizierungsfehler",
        "keine passwortangabe",
    )
    return any(marker in text for marker in markers)


def _read_start_log() -> str:
    """Return the last start log content, or an empty string on failure.

    Returns:
        The captured start log text, or an empty string when unavailable.
    """
    if _start_log_file is None:
        return ""
    try:
        return _start_log_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _monitor_elevation(proc: subprocess.Popen) -> None:
    """Background monitor for the elevated start.bin launch on Linux.

    pkexec shows a graphical password prompt and only runs the target after
    the user authenticates (which can take many seconds).  We therefore must
    NOT block or poll in the start_system() bridge call, or the prompt would
    be cut off.  This daemon thread instead waits a generous grace period and
    then, if the process exited prematurely, logs the reason so it is
    diagnosable without interfering with password entry.
    """
    try:
        # Give the user ample time to enter the password before deciding a
        # launch has genuinely failed.
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        return  # still running (user authenticated or is authenticating) — fine
    except OSError:
        return

    global _full_system_proc, _start_error
    if proc.poll() is not None and proc.returncode not in (0, None):
        code = proc.returncode
        if _full_system_proc is proc:
            _full_system_proc = None
        log_text = _read_start_log()
        if code == 1 and _is_sudo_password_failure(log_text):
            _start_error = "wrong_password"
            log.warning("[ELEVATION] Start process exited after sudo auth failure")
            return
        if code in (126, 127):
            _start_error = (
                f"error:executable not found or not executable (exit code {code})"
            )
            log.error(
                "Full system failed to start (exit code %s). "
                "The executable may not be found or is not executable. "
                "Check that %s exists and is executable (chmod +x).",
                code,
                START_EXE,
            )
        else:
            _start_error = f"error:process exited (exit code {code})"
            log.error(
                "Full system failed to start (exit code %s). "
                "On Linux, root privileges are required. Ensure pkexec "
                "is installed (PolicyKit) for graphical password prompts, "
                "or run 'sudo -k' and then start from a terminal with: "
                "sudo ./start.bin",
                code,
            )


def _kill_orphaned_sessions() -> None:
    """Best-effort: kill any tmux/screen sessions the supervisor may have left.

    Called when the supervisor process is already gone (e.g. after a force-
    kill or unexpected crash) so its child sessions (Minecraft server, bridge,
    overlay) don't remain running.
    """
    if IS_WINDOWS:
        return

    tmux = shutil.which("tmux")
    screen = shutil.which("screen")
    if not tmux and not screen:
        return

    if tmux:
        try:
            res = subprocess.run(
                [tmux, "list-sessions", "-F", "#{session_name}"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            for name in res.stdout.splitlines():
                name = name.strip()
                if name.startswith("mc-"):
                    try:
                        subprocess.run(
                            [tmux, "kill-session", "-t", name],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=5,
                            check=False,
                        )
                        log.info("Killed orphaned tmux session: %s", name)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
        except (OSError, subprocess.TimeoutExpired):
            pass

    if screen:
        try:
            res = subprocess.run(
                [screen, "-ls"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            for line in res.stdout.splitlines():
                # screen -ls output lines look like: "  12345.session-name  (03/01/2026 10:00:00 AM)  (Detached)"
                if ".mc-" in line:
                    parts = line.strip().split()
                    if parts:
                        screen_name = parts[0]
                        try:
                            subprocess.run(
                                [screen, "-X", "-S", screen_name, "quit"],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                timeout=5,
                                check=False,
                            )
                            log.info("Killed orphaned screen session: %s", screen_name)
                        except (OSError, subprocess.TimeoutExpired):
                            pass
        except (OSError, subprocess.TimeoutExpired):
            pass

    # Clean up session env files
    try:
        env_dir = ROOT_DIR / "tmp"
        if env_dir.is_dir():
            for f in env_dir.glob("session_env_*.sh"):
                try:
                    f.unlink()
                except OSError:
                    pass
    except OSError:
        pass


# DNS label / hostname pattern (RFC 1123 labels, optional trailing dot).
_REMOTE_HOST_RE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.?$"
)


def _parse_remote_target(host: str, port: str | None) -> tuple[str, str]:
    """Validate a remote host/port pair and build its base URL.

    Accepts an optional ``http://`` or ``https://`` scheme prefix, IPv4,
    bracketed or bare IPv6, and DNS hostnames.  Rejects credentials
    (``user@host``), paths, queries and whitespace so ``X-API-Key`` can never
    be sent to an attacker-controlled URL.

    Args:
        host: User-supplied host, optionally prefixed with a scheme.
        port: Port string; defaults to the locally resolved API port.

    Returns:
        ``(base_url, "")`` on success, or ``("", error_message)`` on failure.
    """
    raw = (host or "").strip()
    scheme = "http"
    for prefix in ("https://", "http://"):
        if raw.lower().startswith(prefix):
            scheme = prefix[:-3]
            raw = raw[len(prefix) :]
            break
    if (
        not raw
        or "://" in raw
        or any(ch.isspace() for ch in raw)
        or any(ch in raw for ch in ("@", "/", "?", "#", "\\"))
    ):
        return "", "invalid host"

    port_str = str(port or get_api_port()).strip()
    if not port_str.isascii() or not port_str.isdigit():
        return "", "invalid port"
    port_num = int(port_str)
    if not 1 <= port_num <= 65535:
        return "", "invalid port"

    if raw.startswith("["):
        if not raw.endswith("]"):
            return "", "invalid host"
        try:
            addr = ipaddress.ip_address(raw[1:-1])
        except ValueError:
            return "", "invalid host"
        host_part = f"[{addr}]" if addr.version == 6 else raw
    else:
        try:
            addr = ipaddress.ip_address(raw)
        except ValueError:
            if ":" in raw or len(raw) > 253 or not _REMOTE_HOST_RE.match(raw):
                return "", "invalid host"
            host_part = raw
        else:
            host_part = f"[{addr}]" if addr.version == 6 else raw

    return f"{scheme}://{host_part}:{port_num}", ""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects during the remote health check.

    ``urllib`` forwards custom headers on cross-host redirects, which would
    leak ``X-API-Key`` to the redirect target.  The health endpoint never
    redirects legitimately, so denying redirects aborts the check instead.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Deny every redirect by returning ``None``."""
        return None


class LauncherAPI:
    """JS-accessible API for the launcher page.

    Methods are callable from JavaScript via pywebview.api.*().
    All methods must be synchronous (no I/O, no evaluate_js).
    """

    def __init__(self):
        """Initialise the launcher close-flow flags.

        ``_approved`` records that JavaScript allowed the window to close and
        ``_close_requested`` records an outstanding close request from the page."""

        self._approved = False
        self._close_requested = False

    # ---- Close flow ----
    def approve_close(self):
        """Allow the pending window close to proceed.

        Called from JavaScript after the user confirmed closing the application."""

        self._approved = True

    def close_requested(self) -> bool:
        """Return whether JavaScript requested a close.

        Returns:
            ``True`` while a close request is waiting to be handled."""

        return self._close_requested

    def reset_close_request(self):
        """Clear a previously raised close request.

        Called before showing another confirmation dialog so an old request does
        not close the window immediately."""

        self._close_requested = False

    def close_app(self) -> str:
        """Destroy the GUI window immediately so the process exits."""
        _destroy_window()
        return "closing"

    def _signal_supervisor_shutdown(self) -> bool:
        """Ask the supervisor to shut down via its runtime signal file.

        Used as a fallback when the signed API request cannot be made (for
        example because the shared shutdown secret is temporarily missing).
        ``start.py`` watches ``core/runtime/shutdown_now`` and routes it through
        the same :class:`ShutdownController` as the API.

        Returns:
            ``True`` when the signal file was written, otherwise ``False``.
        """
        try:
            runtime_dir = get_runtime_dir()
            runtime_dir.mkdir(parents=True, exist_ok=True)
            signal_file = runtime_dir / "shutdown_now"
            signal_file.write_text(str(os.getpid()), encoding="utf-8")
            log.warning(
                "request_shutdown() fell back to runtime signal %s", signal_file
            )
            return True
        except OSError as exc:
            log.warning("Could not write shutdown signal: %s", exc)
            return False

    def request_shutdown(self) -> str:
        """Request a full application shutdown through the signed API.

        The dashboard's shutdown button uses this instead of only closing the
        GUI window.  Unlike :meth:`stop_system` it does not require the GUI to
        own the supervisor process, so it also works when ``start.exe`` owns
        the process tree.

        When the signed request cannot be delivered (missing secret or API
        error), the supervisor's ``shutdown_now`` runtime signal is written as
        a fallback so the button always stops the whole application.

        Returns:
            ``"requested"`` when the shutdown was requested, otherwise an
            ``"error:<reason>"`` string.
        """
        _write_shutdown_marker()
        reason = "no_secret"
        headers = _signed_shutdown_headers("gui.py:request_shutdown")
        if headers is not None:
            headers["Content-Type"] = "application/json"
            try:
                req = urllib.request.Request(
                    f"{API_URL}/api/v1/shutdown/now",
                    method="POST",
                    headers=headers,
                    data=b"{}",
                )
                with urllib.request.urlopen(req, timeout=5.0) as resp:
                    if resp.status == 200:
                        log.warning("request_shutdown() accepted by API")
                        return "requested"
                    reason = f"http_{resp.status}"
            except OSError as exc:
                log.warning("request_shutdown() failed: %s", exc)
                reason = str(exc)
        if self._signal_supervisor_shutdown():
            return "requested"
        return f"error:{reason}"

    def close_for_update(self, lang: str = "en") -> str:
        """Close the GUI so the updater can replace ``core/gui.exe``.

        The updater restarts the app afterwards, and the launcher shows the
        update progress in the meantime.
        """
        log.warning("close_for_update() called (lang=%s)", lang)
        if _window is not None:
            try:
                _window.destroy()
            except Exception as e:  # webview teardown errors are best-effort
                log.warning("Failed to destroy window: %s", e)
        return "closing"

    def _pick_save_path(self, filename: str) -> Path | None:
        """Open a native save dialog and return the chosen path.

        Returns None when the user cancels. Falls back to the Downloads folder
        when no GUI window is available (headless mode).
        """
        safe_name = Path(filename).name
        if _window is not None:
            try:
                import webview

                result = _window.create_file_dialog(
                    webview.SAVE_DIALOG,
                    save_filename=safe_name,
                )
                if not result:
                    return None
                # pywebview may return a string or a tuple/list depending on platform.
                if isinstance(result, (list, tuple)):
                    result = result[0] if result else None
                if not result:
                    return None
                return Path(str(result))
            except Exception as e:  # dialog failures should not break export
                log.warning("Save dialog failed, falling back to Downloads: %s", e)

        downloads = Path.home() / "Downloads"
        try:
            downloads.mkdir(parents=True, exist_ok=True)
        except OSError:
            downloads = Path.home()
        return downloads / safe_name

    def download_file(self, content: str, filename: str) -> str:
        """Save text content via a save dialog and return the selected path."""
        path = self._pick_save_path(filename)
        if path is None:
            return "cancelled"
        try:
            path.write_text(content, encoding="utf-8")
            return str(path)
        except OSError as e:
            log.warning("Failed to save file: %s", e)
            return f"error:{e}"

    def download_file_b64(self, data: str, filename: str) -> str:
        """Save base64-encoded binary content via a save dialog and return the path."""
        path = self._pick_save_path(filename)
        if path is None:
            return "cancelled"
        try:
            path.write_bytes(base64.b64decode(data))
            return str(path)
        except (OSError, ValueError) as e:
            log.warning("Failed to save file: %s", e)
            return f"error:{e}"

    def open_folder(self, path: str) -> str:
        """Open *path* in the OS file manager, from the GUI process.

        Runs in the GUI process rather than the (possibly elevated, display-less)
        backend so that a file-manager window actually appears on Linux. Returns
        ``"ok"`` on success or a short human-readable error message otherwise.
        """
        target = Path(path)
        if not target.exists():
            return f"Path does not exist: {target}"
        try:
            import platform

            if platform.system() == "Windows":
                os.startfile(str(target))  # type: ignore[attr-defined]
                return "ok"
            if platform.system() == "Darwin":
                subprocess.run(
                    ["open", str(target)],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return "ok"

            # Linux: try the default opener, then known file managers. Because
            # this runs in the GUI process, DISPLAY is available and a window
            # should actually appear.
            def _run_opener(cmd: list[str]) -> bool:
                return (
                    subprocess.run(
                        cmd,
                        check=False,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    ).returncode
                    == 0
                )

            xdg = shutil.which("xdg-open")
            if xdg and _run_opener([xdg, str(target)]):
                return "ok"
            for fm in (
                "nautilus",
                "dolphin",
                "thunar",
                "nemo",
                "pcmanfm",
                "caja",
                "konqueror",
            ):
                fm_path = shutil.which(fm)
                if fm_path and _run_opener([fm_path, str(target)]):
                    return "ok"
            return "No file manager could be started."
        except OSError as e:
            log.warning("[OPEN-FOLDER] Failed to open %s: %s", target, e)
            return f"Failed to open folder: {e}"

    # ---- Server control ----
    def get_start_error(self) -> str | None:
        """Return the last launcher start error, if the started process died.

        The launcher UI polls this while waiting for the API to come up so it
        can surface early process failures (for example a rejected sudo
        password) instead of staying in the "Starting" state.

        Returns:
            An error code/string, or ``None`` when no start error is pending.
        """
        return _start_error

    def start_system(self) -> str:
        """Start the full system (start.bin)."""
        global _full_system_proc, _start_error
        if _full_system_proc is not None:
            return "already_running"

        _start_error = None
        if not START_EXE.exists():
            return f"missing:{START_EXE}"
        _ensure_launcher_runtime_link()

        # On Linux, the supervisor (start.bin) needs root to bind low ports
        # and manage Minecraft server processes.  If we're already root (e.g.
        # gui.bin was launched via sudo), start directly; otherwise tell the
        # launcher to show a password dialog so the user can authenticate.
        if not IS_WINDOWS and not _is_root():
            return "needs_password"

        try:
            if IS_WINDOWS:
                _full_system_proc = subprocess.Popen(
                    [str(START_EXE)],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            elif _is_root():
                # Already root — start directly.
                _full_system_proc = subprocess.Popen(
                    [str(START_EXE)],
                    stdin=subprocess.DEVNULL,
                )
            log.info(
                "Full system process started (PID %s)",
                _full_system_proc.pid if _full_system_proc else "?",
            )
            return "started"
        except OSError as e:
            log.error("Failed to start full system: %s", e)
            return f"error:{e}"

    def start_system_with_password(self, password: str) -> str:
        """Start the full system using sudo -S with the user's password.

        The password is piped to sudo via stdin and immediately discarded.
        The launcher waits briefly for sudo to reject wrong credentials, which
        can be delayed by PAM, so the GUI does not stay stuck in "Starting".

        Returns:
            "started"        – system process launched (API will come up)
            "wrong_password" – sudo rejected the password
            "error:..."      – other OS / sudo error
        """
        global _full_system_proc, _start_error, _start_log_file
        if _full_system_proc is not None:
            return "already_running"

        _start_error = None
        if not START_EXE.exists():
            return f"missing:{START_EXE}"
        _ensure_launcher_runtime_link()

        sudo = shutil.which("sudo")
        if not sudo:
            return "error:sudo not found — install sudo to start the system"

        log_file = BASE_DIR / "logs" / "full_system.log"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        _start_log_file = log_file
        env = {**os.environ, **_display_env()}
        password_bytes = (password + "\n").encode()

        try:
            with open(log_file, "w", encoding="utf-8") as lf:
                # Run via a tiny shell wrapper so the started process never
                # inherits the sudo password pipe on stdin. sudo consumes the
                # password when needed; when credentials are already cached or
                # NOPASSWD applies, the wrapper discards the unused password by
                # redirecting stdin to /dev/null before exec'ing start.bin.
                # Without this, an unused password line would be read by
                # start.py's interactive console and logged as an "Unknown
                # command" (leaking the password into logs).
                sh = shutil.which("sh") or "/bin/sh"
                cmd = [
                    sudo,
                    "-S",
                    "-p",
                    "",
                    "--",
                    sh,
                    "-c",
                    'exec </dev/null; exec "$1"',
                    "t2m-start",
                    str(START_EXE),
                ]
                _full_system_proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=lf,
                    stderr=lf,
                    env=env,
                )
            # Pipe the password to sudo's stdin and close it so sudo can
            # proceed.
            try:
                if _full_system_proc.stdin is not None:
                    _full_system_proc.stdin.write(password_bytes)
                    _full_system_proc.stdin.flush()
                    _full_system_proc.stdin.close()
            except OSError:
                pass

            # A wrong password usually makes sudo exit quickly. PAM failure
            # delays can take longer; delayed failures are also caught by the
            # elevation monitor + frontend start-error polling.
            for _ in range(15):
                if _full_system_proc.poll() is not None:
                    break
                time.sleep(0.1)

            if _full_system_proc.poll() is not None:
                code = _full_system_proc.returncode
                _full_system_proc = None
                log_text = _read_start_log()
                if code == 1 and _is_sudo_password_failure(log_text):
                    log.warning("[ELEVATION] Wrong password (sudo exited 1)")
                    return "wrong_password"
                if code == 1:
                    # sudo exit code 1 is ambiguous (wrong password in an
                    # unknown locale, or the command itself failed). Show a
                    # concrete error instead of getting stuck in "Starting".
                    detail = (
                        log_text.strip().splitlines()[-1] if log_text.strip() else ""
                    )
                    if detail:
                        log.error(
                            "[ELEVATION] sudo/start failed (exit code 1): %s", detail
                        )
                        return f"error:sudo failed (exit code 1): {detail}"
                    log.warning("[ELEVATION] sudo exited 1 with no output")
                    return "wrong_password"
                detail = (
                    log_text.strip().splitlines()[-1]
                    if log_text.strip()
                    else f"exit code {code}"
                )
                log.error(
                    "[ELEVATION] sudo exited with code %s — cannot start the system: %s",
                    code,
                    detail,
                )
                return f"error:sudo failed (exit code {code})"

            log.info(
                "Full system process started via sudo (PID %s)",
                _full_system_proc.pid,
            )
            threading.Thread(
                target=_monitor_elevation,
                args=(_full_system_proc,),
                daemon=True,
            ).start()
            return "started"
        except OSError as e:
            log.error("Failed to start full system: %s", e)
            if _full_system_proc is not None:
                try:
                    _full_system_proc.kill()
                except OSError:
                    pass
                _full_system_proc = None
            return f"error:{e}"

    def stop_system(self) -> str:
        """Stop the system process gracefully via API, then force-kill if needed."""
        global _full_system_proc
        log.warning(
            "stop_system() called — _full_system_proc=%s, poll=%s",
            _full_system_proc,
            _full_system_proc.poll() if _full_system_proc is not None else "N/A",
        )
        if _full_system_proc is None or _full_system_proc.poll() is not None:
            # Process already gone — but tmux/screen sessions may still be
            # running as orphans.  Try to clean them up.
            _kill_orphaned_sessions()
            return "not_running"

        # Write marker FIRST so a new GUI can detect the shutdown
        _write_shutdown_marker()

        # Prefer graceful shutdown through the API.
        headers = _signed_shutdown_headers("gui.py:stop_system")
        if headers is not None:
            headers["Content-Type"] = "application/json"
            try:
                req = urllib.request.Request(
                    f"{API_URL}/api/v1/shutdown/now",
                    method="POST",
                    headers=headers,
                    data=b"{}",
                )
                with urllib.request.urlopen(req, timeout=5.0) as resp:
                    if resp.status == 200:
                        # Give the supervisor a few seconds to shut down cleanly.
                        for _ in range(40):
                            if _full_system_proc.poll() is not None:
                                _full_system_proc = None
                                return "stopped"
                            time.sleep(0.25)
            except OSError:
                pass

        # Force kill if still running.
        try:
            if IS_WINDOWS:
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(_full_system_proc.pid), "/T"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                _full_system_proc.terminate()
            _full_system_proc = None
            # After force-killing the supervisor, its tmux/screen children
            # may still be alive.  Clean them up.
            _kill_orphaned_sessions()
            return "stopped"
        except OSError as e:
            log.warning("Failed to terminate system process: %s", e)
            _kill_orphaned_sessions()
            return "error"

    def get_api_status(self) -> str:
        """Return current API server status."""
        if _api_ready(timeout=1.0):
            return "running"
        if _full_system_proc is not None and _full_system_proc.poll() is None:
            return "starting"
        return "offline"

    def get_shutdown_status(self) -> dict[str, Any]:
        """Return whether a previous supervisor shutdown is still in progress.

        The launcher calls this to decide whether to enable the Start button.
        Returns ``{"shutting_down": True/False}``.
        """
        return {"shutting_down": _shutdown_pending()}

    def get_update_status(self) -> dict[str, Any]:
        """Return the current background-update progress (if any).

        The updater writes ``core/runtime/update_status.json`` with
        ``{"phase": ..., "progress": ..., "message": ...}``. Returns ``{}``
        when no update is (or was) running.
        """
        from core.paths import get_runtime_dir

        status_file = get_runtime_dir() / "update_status.json"
        try:
            if not status_file.exists():
                return {}
            data = json.loads(status_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return {}
            return dict(data)
        except (OSError, ValueError):
            return {}

    def get_pending_update(self) -> dict[str, Any]:
        """Whether a version is staged but not yet active (P3a pointer).

        The updater flips ``current.json`` without touching running
        processes; the new version activates on the next restart. The
        launcher shows a banner while the pointer's ``tool_version``
        differs from the last-run marker the launcher writes on boot
        (``core/runtime/last_run_version.txt``, data-home aware).

        Returns ``{"pending": bool, "version": str | None}``. A missing
        marker (fresh install / brand-new version file) counts as *not
        pending*: the pointer version is exactly what boots next.
        """
        try:
            from core.paths import get_runtime_dir
            from core.update_engine.pointer import read_pointer

            pointer = read_pointer(ROOT_DIR)
            if pointer is None or not pointer.tool_version:
                return {"pending": False, "version": None}
            marker = get_runtime_dir() / "last_run_version.txt"
            try:
                last_run = marker.read_text(encoding="utf-8").strip()
            except OSError:
                last_run = ""
            return {
                "pending": bool(last_run) and last_run != pointer.tool_version,
                "version": pointer.tool_version,
            }
        except Exception:
            return {"pending": False, "version": None}

    # ---- TikTok webview login ----
    def open_tiktok_login(self) -> str:
        """Open a TikTok login window; cookies are captured automatically.

        Non-blocking: starts a supervised worker and returns immediately.
        The dashboard polls :meth:`get_tiktok_login_state` for the result.
        """
        with _login_lock:
            if _login_state["state"] == "waiting":
                return "already_running"
            # NOTE: _set_login_state() must NOT be called here — it would
            # re-acquire this non-reentrant lock and deadlock the bridge
            # call (the button would silently do nothing).
            _login_state["state"] = "waiting"
            _login_state["masked_session_id"] = None
            _login_state["error"] = ""
        t = get_crash_manager().supervised_thread(
            target=_tiktok_login_worker, name="tiktok-login", daemon=True
        )
        t.start()
        return "started"

    def get_tiktok_login_state(self) -> dict[str, Any]:
        """Current webview-login state (secret-free, poll from JS)."""
        with _login_lock:
            return dict(_login_state)

    def get_local_api_urls(self) -> dict[str, str]:
        """Return the resolved local API health and dashboard URLs.

        The launcher HTML hardcodes port 29185 as a browser fallback; the
        desktop GUI supplies the resolved port when ``port_policy.auto_resolve``
        relocated the API server.

        Returns:
            Mapping with ``api_url`` and ``gui_url`` keys.
        """
        return {"api_url": f"{API_URL}/api/v1/health", "gui_url": GUI_URL}

    def connect_remote(
        self, host: str, port: str | None = None, api_key: str = ""
    ) -> str:
        """Verify a remote TikTok2Mc instance and navigate to its dashboard.

        An omitted *port* defaults to the locally resolved API port.  Host and
        port are validated before any request is made; redirects are refused so
        the API key cannot leak to another host.  A successful connection stops
        the launcher's local API-ready poll thread from navigating away.

        Args:
            host: Remote IP address or hostname, optionally with ``http://`` or
                ``https://`` prefix and bracketed IPv6 literal.
            port: Remote API port; defaults to the local API port.
            api_key: Optional API key for the remote instance.

        Returns:
            ``"ok"`` on success, or ``"error:<message>"`` on failure.
        """
        base, err = _parse_remote_target(host, port)
        if err:
            return f"error:{err}"

        health_url = f"{base}/api/v1/health"
        key = (api_key or "").strip()
        headers: dict[str, str] = {}
        if key:
            headers["X-API-Key"] = key

        opener = urllib.request.build_opener(_NoRedirectHandler)
        req = urllib.request.Request(health_url, headers=headers)
        try:
            with opener.open(req, timeout=5.0) as resp:
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
        except (urllib.error.URLError, ValueError, OSError, TimeoutError) as exc:
            return f"error:{exc}"

        if status == 401:
            return "error:invalid API key"
        if status != 200:
            return f"error:HTTP {status}"

        dashboard_url = f"{base}/gui/index.html"
        if key:
            dashboard_url += f"?key={urllib.parse.quote(key)}"

        if _window is not None and hasattr(_window, "load_url"):
            try:
                _remote_connected.set()
                _window.load_url(dashboard_url)
                return "ok"
            except Exception as exc:
                _remote_connected.clear()
                return f"error:{exc}"
        return "error:no window"


def _cleanup_processes():
    """Terminate any spawned processes on GUI exit."""
    log.warning(
        "atexit _cleanup_processes() called — PID=%s, _full_system_proc=%s, poll=%s",
        os.getpid(),
        _full_system_proc,
        _full_system_proc.poll() if _full_system_proc is not None else "N/A",
    )
    if _full_system_proc is None or _full_system_proc.poll() is not None:
        log.debug("Cleanup: no managed process to stop, skipping.")
        return

    # Write marker FIRST — before any async shutdown request.
    # A new GUI checks this file to know a shutdown is in progress.
    _write_shutdown_marker()

    log.info(
        "Cleanup: managed process (PID %s) still running, attempting graceful shutdown.",
        _full_system_proc.pid,
    )

    # Only send shutdown request if the API is actually reachable.
    # If the API is already down, skip the request and force-kill directly.
    api_was_running = _api_reachable(timeout=1.0)
    if api_was_running:
        headers = _signed_shutdown_headers("gui.py:_cleanup_processes")
        if headers is not None:
            headers["Content-Type"] = "application/json"
            try:
                req = urllib.request.Request(
                    f"{API_URL}/api/v1/shutdown/now",
                    method="POST",
                    headers=headers,
                    data=b"{}",
                )
                urllib.request.urlopen(req, timeout=3.0)
                log.info("Cleanup: shutdown request sent, waiting for process to exit.")
                for _ in range(20):
                    if _full_system_proc.poll() is not None:
                        log.info("Cleanup: process exited cleanly.")
                        return
                    time.sleep(0.25)
                log.warning(
                    "Cleanup: process did not exit within 5s after API shutdown request."
                )
            except urllib.error.HTTPError as exc:
                log.warning("Cleanup: API shutdown request rejected: %s", exc)
            except OSError as exc:
                log.warning("Cleanup: API shutdown request failed: %s", exc)
        else:
            log.warning("Cleanup: cannot sign shutdown request, force-killing.")
    else:
        log.info("Cleanup: API not reachable, skipping shutdown request.")

    # Force kill if still running.
    try:
        if IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/F", "/PID", str(_full_system_proc.pid), "/T"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            _full_system_proc.terminate()
        log.info("Cleanup: process force-killed.")
    except OSError as exc:
        log.warning("Cleanup: force-kill failed: %s", exc)

    # After force-killing the supervisor, its tmux/screen children
    # may still be alive.  Clean them up.
    if not IS_WINDOWS:
        _kill_orphaned_sessions()


atexit.register(_cleanup_processes)


def _acquire_lock() -> None:
    """Write a lockfile so start.py can detect a running GUI."""
    try:
        GUI_LOCKFILE.parent.mkdir(parents=True, exist_ok=True)
        GUI_LOCKFILE.write_text(str(os.getpid()))
        atexit.register(_release_lock)
    except (OSError, TypeError) as exc:
        log.warning("Could not acquire GUI lockfile: %s", exc)


def _release_lock() -> None:
    """Remove the GUI lockfile when this process owns it.

    The lockfile stores a PID. It is only deleted when that PID matches the
    current process; unreadable or missing files are ignored."""

    try:
        if GUI_LOCKFILE.exists():
            pid = int(GUI_LOCKFILE.read_text().strip())
            if pid == os.getpid():
                GUI_LOCKFILE.unlink()
    except (OSError, ValueError):
        pass


def _gui_already_running() -> bool:
    """Return True if another GUI instance is already running."""
    if not GUI_LOCKFILE.exists():
        return False
    try:
        pid = int(GUI_LOCKFILE.read_text().strip())
        if pid == os.getpid():
            return False
        if IS_WINDOWS:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x0400, False, pid)
            if handle:
                kernel32.CloseHandle(handle)
                return True
            return False
        else:
            try:
                os.kill(pid, 0)
            except OSError:
                return False
            else:
                return True
    except Exception:  # lock check is best-effort; false is safe
        return False


def _write_shutdown_marker() -> None:
    """Write a marker file BEFORE initiating shutdown.

    This is called from stop_system() and _cleanup_processes() to signal
    to a future GUI instance that a shutdown is about to happen.  The
    marker is written synchronously BEFORE any asynchronous shutdown
    request, so there is no race condition.
    """
    try:
        SHUTDOWN_PENDING.parent.mkdir(parents=True, exist_ok=True)
        SHUTDOWN_PENDING.write_text(str(os.getpid()), encoding="utf-8")
    except OSError as exc:
        log.warning("Failed to write shutdown marker: %s", exc)


def _clear_shutdown_marker() -> None:
    """Remove the shutdown marker file."""
    try:
        if SHUTDOWN_PENDING.exists():
            SHUTDOWN_PENDING.unlink()
    except OSError:
        pass


def _shutdown_pending() -> bool:
    """Return True if a shutdown marker exists and the PID that wrote it
    is still alive (meaning the old GUI's cleanup is still running).

    If the PID is dead, the marker is stale and gets cleaned up.
    """
    if not SHUTDOWN_PENDING.exists():
        return False
    try:
        pid = int(SHUTDOWN_PENDING.read_text().strip())
        if IS_WINDOWS:
            import ctypes

            handle = ctypes.windll.kernel32.OpenProcess(0x0400, False, pid)
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                return True
            # PID dead → stale marker, clean it up
            _clear_shutdown_marker()
            return False
        else:
            os.kill(pid, 0)
            return True
    except (OSError, ValueError):
        _clear_shutdown_marker()
        return False


_SHUTDOWN_PHASES = frozenset(
    {"SHUTDOWN_RUNNING", "CLEANUP", "EXITING", "EXITED", "ERROR"}
)


def _shutdown_in_progress(*, max_age: float = 120.0) -> bool:
    """Return True when the supervisor has started shutting down.

    ``ShutdownController`` writes ``data/diagnostics/shutdown_state.json`` as
    soon as a shutdown request is accepted.  Watching it lets the GUI exit
    even if the supervisor fails to terminate the pywebview process (for
    example a Linux Qt GUI that outlives its tmux/screen session kill).

    Args:
        max_age: Ignore state files older than this many seconds so a stale
            diagnostic from a previous run cannot close a freshly opened GUI.

    Returns:
        True when a recent shutdown phase is recorded in the diagnostics file.
    """
    try:
        if not SHUTDOWN_STATE_FILE.is_file():
            return False
        data = json.loads(SHUTDOWN_STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False
        phase = str(data.get("phase", ""))
        timestamp = float(data.get("timestamp", 0.0))
    except (OSError, ValueError, TypeError):
        return False
    return phase in _SHUTDOWN_PHASES and (time.time() - timestamp) <= max_age


def _destroy_window() -> None:
    """Destroy the pywebview window so the GUI process can exit cleanly."""
    log.warning("close_app() called — destroying window")
    if _window is not None:
        try:
            _window.destroy()
        except Exception as e:  # webview teardown errors are best-effort
            log.warning("Failed to destroy window: %s", e)


def _check_shutdown_state_and_close() -> None:
    """Close the GUI window when a supervisor shutdown is in progress."""
    if _shutdown_in_progress():
        log.warning("Supervisor shutdown detected — closing GUI window")
        _destroy_window()


def _start_linux_shutdown_watchdog() -> None:
    """Poll the supervisor shutdown state from the Qt main thread on Linux.

    Hooked to ``before_show`` so it runs synchronously on the Qt GUI thread
    with an active QApplication and event loop. Using a Qt timer avoids
    calling ``window.destroy()`` from a background thread, which is unsafe
    with Qt's GUI thread affinity.
    """
    global _shutdown_watchdog_timer
    try:
        from PyQt6.QtCore import QTimer
        from PyQt6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            return
        timer = QTimer(app)
        timer.setInterval(500)
        timer.timeout.connect(_check_shutdown_state_and_close)
        timer.start()
        _shutdown_watchdog_timer = timer
        log.debug("Linux Qt shutdown watchdog installed")
    except Exception as exc:  # watchdog is best-effort; supervisor still stops GUI
        log.debug("Linux Qt shutdown watchdog not installed: %s", exc)


def main() -> None:
    """Start the pywebview launcher window.

    Parses ``--gui-hidden``, enforces a single GUI instance, performs the
    Linux Qt/xcb pre-flight check, and then opens either the dashboard (when
    the API is already reachable) or the local launcher page. The function
    returns when the webview loop ends."""

    parser = argparse.ArgumentParser(description="TikTok2Mc GUI")
    parser.add_argument("--gui-hidden", action="store_true", help="Run without window")
    args = parser.parse_args()

    if args.gui_hidden:
        log.info("GUI hidden mode — exiting.")
        sys.exit(0)

    if _gui_already_running():
        log.info("Another GUI instance is already running — exiting.")
        sys.exit(0)

    _acquire_lock()

    log.info("Starting GUI launcher...")

    # Pre-flight: Qt6 >= 6.5 requires libxcb-cursor.so on Linux.
    if sys.platform == "linux" and not _check_xcb_cursor():
        hint = linux_install_hint()
        log.error(
            "libxcb-cursor.so.0 not found — Qt6 cannot start the GUI. "
            "Install it with: %s",
            hint,
        )
        try:
            input("Press Enter to exit...")
        except EOFError:
            pass
        sys.exit(1)

    # If a previous supervisor is still shutting down, skip the API check
    # entirely and go straight to the launcher — the JS side will detect
    # the shutdown state, disable the Start button, and wait.
    if _shutdown_pending():
        log.info("Shutdown marker found — showing launcher")
    elif _api_ready(timeout=1.0):
        log.info("API server already running — opening dashboard at %s", GUI_URL)
        _open_window(GUI_URL, is_launcher=False)
        return

    # Otherwise show the launcher page
    if not LAUNCHER_HTML.exists():
        log.error("Launcher HTML not found at %s", LAUNCHER_HTML)
        # Fallback: try to open API URL anyway
        _open_window(GUI_URL, is_launcher=False)
        return

    log.info("API offline — showing launcher at %s", LAUNCHER_HTML)
    _open_window(str(LAUNCHER_HTML), is_launcher=True)


def _patch_pywebview_qt_permission_policy() -> None:
    """Work around a pywebview 6.2.1 + PyQt6 strict-enum crash.

    pywebview's Qt backend passes raw ``int`` permission values to
    ``QWebEnginePage.setFeaturePermission``, which PyQt6 rejects because the
    third argument must be a ``QWebEnginePage.PermissionPolicy`` enum. The
    mismatch raises ``TypeError`` from Qt's permission callback and crashes the
    GUI process (reported via crash_manager).

    The patch preserves pywebview's original policy: grant media capture,
    deny other feature requests. It is a no-op on bindings where the policy is
    already int-compatible (e.g. PyQt5).
    """
    try:
        from webview.platforms.qt import BrowserView, QWebPage, is_webengine
    except Exception as exc:
        log.debug("pywebview Qt permission patch not applied: %s", exc)
        return

    if not is_webengine:
        return

    policy = getattr(QWebPage, "PermissionPolicy", None)
    if policy is None:
        return

    granted = policy.PermissionGrantedByUser
    denied = policy.PermissionDeniedByUser

    def onFeaturePermissionRequested(self, url, feature):
        media_features = {
            QWebPage.Feature.MediaAudioCapture,
            QWebPage.Feature.MediaVideoCapture,
            QWebPage.Feature.MediaAudioVideoCapture,
        }
        decision = granted if feature in media_features else denied
        self.setFeaturePermission(url, feature, decision)

    BrowserView.WebPage.onFeaturePermissionRequested = onFeaturePermissionRequested
    log.debug("Applied pywebview Qt permission-policy compatibility patch")


def _open_window(url: str, is_launcher: bool = False) -> None:
    """Open pywebview window with the given URL."""
    global _window
    try:
        import webview
    except ImportError as exc:
        log.error("pywebview is required for the GUI: %s", exc)
        try:
            input("Press Enter to exit...")
        except EOFError:
            pass
        sys.exit(1)
    except Exception as exc:  # process exits with hints on any GUI backend failure
        hint = linux_install_hint()
        log.error("GUI backend failed to load: %s", exc)
        if hint:
            log.error("Install Qt6: %s", hint)
        try:
            input("Press Enter to exit...")
        except EOFError:
            pass
        sys.exit(1)

    launcher_api = LauncherAPI()

    window = webview.create_window(
        "TikTok2Mc",
        url,
        width=1280,
        height=800,
        min_size=(800, 600),
        js_api=launcher_api,
        text_select=True,
    )
    if window is None:
        log.error("pywebview did not create a window for %s", url)
        return
    # Module-level handle used by other callbacks to close or navigate the
    # window; the local name keeps the type non-optional in this function.
    _window = window

    if is_launcher:
        import threading as _threading

        _nav_lock = _threading.Lock()

        def _poll_api():
            """Watch for the API to come online and switch the launcher safely.

            The launcher JS also tries to navigate, but in packaged WebView2
            file:// contexts the JS health-check can fail; Python remains the
            reliable fallback. Before forcing navigation, ask the launcher to
            stop its update-status polling so no in-flight ``pywebview.api``
            callback is resolved after page teardown.
            """
            # ``wait`` returns immediately when the user navigates to a remote
            # instance via connect_remote, stopping this poll without a delay.
            while not _remote_connected.wait(2.0):
                try:
                    if _api_ready(timeout=1.0):
                        with _nav_lock:
                            if _remote_connected.is_set():
                                break
                            if _window is not None and hasattr(_window, "load_url"):
                                # Give JS navigation a chance first.
                                time.sleep(0.8)
                                try:
                                    _window.evaluate_js(
                                        "window.__t2mPrepareNavigation && window.__t2mPrepareNavigation();"
                                    )
                                except Exception:
                                    pass
                                # Let any in-flight get_update_status callback settle.
                                time.sleep(1.0)
                                if _remote_connected.is_set():
                                    break
                                if _window is not None and hasattr(_window, "load_url"):
                                    try:
                                        _window.load_url(GUI_URL)
                                        log.info(
                                            "API came online - switched to dashboard."
                                        )
                                    except Exception as nav_err:
                                        log.warning(
                                            "Navigation to dashboard failed: %s",
                                            nav_err,
                                        )
                        break
                except Exception as exc:  # poll loop must never die
                    log.debug("Poll error: %s", exc)

        t = get_crash_manager().supervised_thread(
            target=_poll_api, name="gui-api-poll", daemon=True
        )
        t.start()

    def _on_closing():
        """Log why the window is closing and allow the close.

        The stack trace is diagnostic only; returning ``True`` keeps pywebview's
        default close behaviour."""

        log.warning(
            "GUI WINDOW CLOSING — _on_closing() called. Stack trace:\n%s",
            "".join(traceback.format_stack()),
        )
        return True

    window.events.closing += _on_closing
    if sys.platform == "linux":
        # before_show fires synchronously on the Qt GUI thread (should_lock=True),
        # so creating the QTimer here keeps Qt thread affinity intact.
        window.events.before_show += _start_linux_shutdown_watchdog
    try:
        if sys.platform == "linux":
            _patch_pywebview_qt_permission_policy()
            webview.start(gui="qt", debug=False)
        else:
            webview.start(debug=False)
        log.warning("webview.start() returned — window closed or destroyed")
        log.warning("main() returning — atexit handlers will fire next")
    except Exception as exc:  # process exits with hints on any GUI backend error
        hint = linux_install_hint()
        log.error("GUI backend error: %s", exc)
        if hint:
            log.error("Install Qt6: %s", hint)
        sys.exit(1)


if __name__ == "__main__":
    install_global_exception_hook("gui")
    heartbeat = start_heartbeat(log, interval=60.0)
    health = get_health_monitor()
    health.register("gui", HealthState.STARTING)
    log.info("GUI process starting — PID=%s", os.getpid())
    try:
        health.set_state("gui", HealthState.RUNNING)
        main()
    except KeyboardInterrupt:
        log.info("GUI interrupted by user.")
        health.set_state("gui", HealthState.STOPPED)
    except Exception:  # top-level boundary: report and exit non-zero
        handle_unhandled_exception("gui")
        health.set_state("gui", HealthState.FAILED)
        sys.exit(1)
    finally:
        if health.get_state("gui") == HealthState.RUNNING:
            health.set_state("gui", HealthState.STOPPING)
        health.set_state("gui", HealthState.STOPPED)
        heartbeat.stop()
