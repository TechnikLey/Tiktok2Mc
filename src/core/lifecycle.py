#!/usr/bin/env python3
"""Lifecycle supervisor for TikTok2Mc.

This module provides the central process-management architecture for the
application.  It is intentionally small and focused: it starts, monitors,
and stops child processes, and it exposes a deterministic state machine for
startup, shutdown, and restart.

Design goals
------------
1. **No daemon threads for critical services.**
   The API server runs as an asyncio task in the supervisor's event loop,
   not in a daemon thread.  This gives us real graceful shutdown via task
   cancellation and proper lifespan hook execution.

2. **GUI survives backend restart.**
   The GUI process is classified as a *shell* process.  During a normal
   restart the supervisor stops all backend services but leaves the GUI
   alive.  The GUI detects the restart through the API health endpoint / SSE
   and reloads the dashboard when the backend comes back.

3. **Explicit state machine.**
   ``SupervisorState`` makes the lifecycle explicit: idle, starting,
   running, restarting, shutting_down, complete.  Every command checks the
   state and refuses illegal transitions.

4. **Wait for processes and ports.**
   Stopping a child waits (with a timeout) for the process to actually exit.
   Restarting waits for the API port to become free before binding it again.

5. **Direct command dispatch.**
   REST endpoints and the console command loop call supervisor methods
   directly.  File-based signal files are still supported as a fallback for
   external scripts / CLI tools.

6. **PyInstaller-safe restart.**
   When the supervisor itself must be restarted (e.g. after an update) it
   spawns a fresh, independent process using ``PYINSTALLER_RESET_ENVIRONMENT``
   as required by PyInstaller 6.9+.
"""

from __future__ import annotations

import asyncio
import enum
import json
import logging
import os
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.health_monitor import HealthState, get_health_monitor
from core.paths import get_base_dir, get_root_dir

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"


class _ProcessStartupError(Exception):
    """Raised when a child process fails to start.

    *intentional* is True when the process exited with code 0, which usually
    means it chose not to run (e.g. a single-instance guard).
    """

    def __init__(self, message: str, intentional: bool = False) -> None:
        """Create a startup error and record whether the exit was intentional.

        Intentional exits (normally exit code 0) are not treated as failures by
        callers that inspect the flag."""

        super().__init__(message)
        self.intentional = intentional


SUFFIX = ".exe" if IS_WINDOWS else ".bin"


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------


class SupervisorState(str, enum.Enum):
    """Lifecycle states of the supervisor."""

    IDLE = "idle"
    STARTING = "starting"
    RUNNING = "running"
    COUNTDOWN = "countdown"
    RESTARTING = "restarting"
    SHUTTING_DOWN = "shutting_down"
    COMPLETE = "complete"


class ProcessState(str, enum.Enum):
    """Lifecycle states of a managed child process."""

    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    FAILED = "failed"


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class ManagedProcess:
    """A child process known to the supervisor."""

    name: str
    cmd: list[str]
    # If True, this process is a UI shell and survives backend restart.
    shell: bool = False
    # If True, hide the console window on Windows.
    hidden: bool = False
    # Optional working directory.
    cwd: Path | None = None
    # Optional environment overrides.
    env: dict[str, str] | None = None
    # If False, the supervisor knows about the process but will not start it.
    enabled: bool = True
    # Optional async readiness check (returns True when fully online).
    readiness_check: Callable[[], Awaitable[bool]] | None = None
    # Maximum seconds to wait for readiness before marking FAILED.
    readiness_timeout: float = 120.0
    # Runtime state
    state: ProcessState = field(default=ProcessState.STOPPED)
    proc: subprocess.Popen | None = field(default=None, repr=False)
    session_name: str | None = field(default=None)
    start_time: float = field(default=0.0)
    restart_count: int = field(default=0)
    # Captured subprocess output file (Windows hidden / Linux non-session)
    log_file: Path | None = field(default=None, repr=False)


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------


def _sanitize_session_name(name: str) -> str:
    """Convert a process name into a tmux/screen-safe session name.

    Spaces and slashes become hyphens and the result is lowercased."""

    return name.replace(" ", "-").replace("/", "-").lower()


def _read_log_tail(log_file: Path | None, max_lines: int = 30) -> str:
    """Return the last *max_lines* lines from *log_file*, or empty string."""
    if log_file is None:
        return ""
    try:
        with log_file.open("r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        tail = lines[-max_lines:]
        return "".join(tail)
    except (OSError, ValueError):
        return ""


def _read_instance_dir_log_tail(cwd: Path | None, max_lines: int = 40) -> str:
    """Best-effort diagnostic tail of a child's output in its working dir.

    Used as a fallback when the child runs inside a tmux/screen session (so
    no ``proc.log_file`` exists) — e.g. the Minecraft server's
    ``logs/latest.log``. Returns an empty string when nothing is readable.
    """
    if cwd is None:
        return ""
    for rel in ("logs/latest.log", "logs/debug.log", "latest.log"):
        path = cwd / rel
        if not path.is_file():
            continue
        try:
            lines = path.read_text("utf-8", errors="replace").splitlines()
        except (OSError, ValueError):
            continue
        if lines:
            return "\n".join(lines[-max_lines:])
    return ""


def _update_process_health(proc_name: str, state: ProcessState) -> None:
    """Update the health monitor for a managed process."""
    try:
        hm = get_health_monitor()
        hstate = {
            ProcessState.STOPPED: HealthState.STOPPED,
            ProcessState.STARTING: HealthState.STARTING,
            ProcessState.RUNNING: HealthState.RUNNING,
            ProcessState.STOPPING: HealthState.STOPPING,
            ProcessState.FAILED: HealthState.FAILED,
        }.get(state)
        if hstate:
            hm.set_state(f"process.{proc_name}", hstate)
            if state == ProcessState.RUNNING:
                hm.record_heartbeat(f"process.{proc_name}")
    except Exception:  # health reporting is best-effort
        pass


def _build_display_env_tmux() -> list[str]:
    """Build -e flags for tmux new-session to forward display vars and
    any RESOLVED_PORT_* / SERVER_HOST environment variables.

    tmux may reuse an existing server process with its own environment,
    so we explicitly forward the vars the child processes need (display
    context for GUI children, port resolution for the server).
    """
    vars_to_forward = (
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "XDG_RUNTIME_DIR",
        "SERVER_HOST",
    )
    # Also forward RESOLVED_PORT_* vars (needed by server.bin for port
    # resolution).
    for k in os.environ:
        if k.startswith("RESOLVED_PORT_"):
            vars_to_forward = vars_to_forward + (k,)
    args: list[str] = []
    for var in vars_to_forward:
        val = os.environ.get(var)
        if val:
            args.extend(["-e", f"{var}={val}"])
    return args


def _build_display_env_screen() -> list[str]:
    """Build env prefix for screen sessions to forward display vars and
    any RESOLVED_PORT_* host vars.

    screen spawns a fresh shell, but we still forward the critical vars
    explicitly in case screen uses the caller's environment directly.
    """
    vars_to_forward = (
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "XDG_RUNTIME_DIR",
        "SERVER_HOST",
    )
    for k in os.environ:
        if k.startswith("RESOLVED_PORT_"):
            vars_to_forward = vars_to_forward + (k,)
    env_args: list[str] = []
    for var in vars_to_forward:
        val = os.environ.get(var)
        if val:
            env_args.append(f"{var}={val}")
    if env_args:
        return ["env"] + env_args
    return []


def _write_env_file(env: dict[str, str], dest: Path) -> None:
    """Write an env file that a tmux/screen session can source.

    This ensures the child inherits the full parent environment (including
    RESOLVED_PORT_*, JAVA_HOME, PATH, etc.) rather than relying on
    selective ``-e`` forwarding which may drop variables.
    """
    with dest.open("w", encoding="utf-8") as f:
        for key, val in sorted(env.items()):
            safe_val = val.replace("\\", "\\\\").replace('"', '\\"')
            f.write(f'export {key}="{safe_val}"\n')


def _build_session_env_file(env: dict[str, str], session_name: str) -> Path | None:
    """Write a temporary env file for a tmux/screen session.

    The filename is keyed to *session_name* (unique per managed process) so
    multiple concurrent sessions started by the same supervisor do not
    overwrite each other's env files.
    """
    try:
        env_dir = get_root_dir() / "tmp"
        env_dir.mkdir(parents=True, exist_ok=True)
        env_file = env_dir / f"session_env_{_sanitize_session_name(session_name)}.sh"
        _write_env_file(env, env_file)
        return env_file
    except OSError as exc:
        log.debug("[SUPERVISOR] Could not write session env file: %s", exc)
        return None


def _session_env_file(session_name: str) -> Path:
    """Return the (sanitized) path of the env file for *session_name*."""
    return (
        get_root_dir()
        / "tmp"
        / f"session_env_{_sanitize_session_name(session_name)}.sh"
    )


def _port_is_free(host: str, port: int) -> bool:
    """Return True if *port* on *host* is available to bind."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
            return True
    except OSError:
        return False


async def _wait_for_port_free(
    host: str,
    port: int,
    timeout: float = 10.0,
    interval: float = 0.25,
) -> bool:
    """Wait until *port* is free or *timeout* expires."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _port_is_free(host, port):
            return True
        await asyncio.sleep(interval)
    return _port_is_free(host, port)


def _health_check(base_url: str) -> bool:
    """Synchronous health check helper for asyncio.to_thread."""
    try:
        # Cache-bust to avoid reusing a stale connection.
        url = f"{base_url}/health?_={time.time()}"
        req = urllib.request.Request(url, headers={"Connection": "close"})
        with urllib.request.urlopen(req, timeout=1) as resp:
            return resp.status == 200
    except (urllib.error.URLError, urllib.error.HTTPError, OSError):
        return False


async def _wait_for_api_ready(
    base_url: str,
    timeout: float = 15.0,
    interval: float = 0.25,
) -> bool:
    """Poll the health endpoint until it responds or *timeout* expires."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        # Run the blocking urllib call in a thread so the API server task
        # in the same event loop can make progress.
        if await asyncio.to_thread(_health_check, base_url):
            return True
        await asyncio.sleep(interval)
    return False


async def _wait_for_sse_ready(
    base_url: str,
    timeout: float = 10.0,
    interval: float = 0.5,
) -> bool:
    """Poll the SSE log stream endpoint to verify the event bus is operational.

    This ensures the EventBus and log streaming are functional before
    declaring the restart complete. Uses a lightweight HEAD request to
    avoid establishing a full SSE connection.
    """
    deadline = time.time() + timeout
    sse_url = base_url.rstrip("/") + "/logs/stream"

    while time.time() < deadline:
        if await asyncio.to_thread(_sse_ready_check, sse_url):
            return True
        await asyncio.sleep(interval)
    log.warning("[SUPERVISOR] SSE endpoint not ready after %.1fs", timeout)
    return False


def _sse_ready_check(sse_url: str) -> bool:
    """Synchronous SSE HEAD check helper for asyncio.to_thread."""
    try:
        req = urllib.request.Request(sse_url, method="HEAD")
        req.add_header("Accept", "text/event-stream")
        with urllib.request.urlopen(req, timeout=2) as resp:
            return resp.status == 200
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, TimeoutError):
        return False


# ---------------------------------------------------------------------------
# Supervisor
# ---------------------------------------------------------------------------


class ProcessSupervisor:
    """Owns the lifecycle of the application and its child processes.

    The supervisor is a singleton-like object created once in ``start.py``.
    It is safe to import from other modules in the same process to dispatch
    lifecycle commands directly.
    """

    def __init__(self) -> None:
        """Create an idle supervisor with no managed processes.

        Ensures the runtime directory exists and registers the supervisor and API
        server with the health monitor. State listeners and the asyncio loop are
        attached later by :meth:`configure` and the startup code."""

        self._lock = threading.RLock()
        self._state = SupervisorState.IDLE
        self._processes: dict[str, ManagedProcess] = {}
        self._api_server_task: asyncio.Task | None = None
        self._api_server: Any | None = None
        self._api_base_url: str = ""
        self._shutdown_complete_event: asyncio.Event | None = None
        self._state_listeners: list[Callable[[SupervisorState], None]] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session_tool: str | None = None
        self._linux_sessions: list[str] = []
        self._restart_command: list[str] | None = None
        self._restart_cwd: str | None = None
        self._runtime_dir = (get_root_dir() / "core" / "runtime").resolve()
        self._runtime_dir.mkdir(parents=True, exist_ok=True)
        self.shutdown_delay = 30.0
        # Register with health monitor
        _health = get_health_monitor()
        _health.register("supervisor", HealthState.UNKNOWN)
        _health.register("api_server", HealthState.STARTING)

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------

    @property
    def state(self) -> SupervisorState:
        """Set the supervisor state and notify listeners.

        Logs real transitions only, mirrors the state to the health monitor and
        invokes every listener. Listener and health errors are caught so they
        cannot break the state machine."""

        with self._lock:
            return self._state

    @state.setter
    def state(self, value: SupervisorState) -> None:
        """Set the supervisor state and notify listeners.

        Logs real transitions only, mirrors the state to the health monitor
        and invokes every listener. Listener and health errors are caught so
        they cannot break the state machine.
        """
        with self._lock:
            old = self._state
            self._state = value
        if old != value:
            log.info("[SUPERVISOR] State: %s -> %s", old.value, value.value)
            # Notify health monitor
            try:
                _health = get_health_monitor()
                _state_map = {
                    SupervisorState.IDLE: HealthState.UNKNOWN,
                    SupervisorState.STARTING: HealthState.STARTING,
                    SupervisorState.RUNNING: HealthState.RUNNING,
                    SupervisorState.COUNTDOWN: HealthState.RUNNING,
                    SupervisorState.RESTARTING: HealthState.RECOVERING,
                    SupervisorState.SHUTTING_DOWN: HealthState.STOPPING,
                    SupervisorState.COMPLETE: HealthState.STOPPED,
                }
                hs = _state_map.get(value, HealthState.UNKNOWN)
                _health.set_state("supervisor", hs)
            except Exception as exc:  # health reporting is best-effort
                log.debug("[SUPERVISOR] Health monitor update failed: %s", exc)
            for listener in self._state_listeners:
                try:
                    listener(value)
                except (
                    Exception
                ) as exc:  # listener is user code — must not break state machine
                    log.warning("State listener failed: %s", exc)

    def add_state_listener(self, callback: Callable[[SupervisorState], None]) -> None:
        """Register a callback invoked with each new supervisor state.

        Callbacks run synchronously from the setter; keep them short."""

        self._state_listeners.append(callback)

    def remove_state_listener(
        self, callback: Callable[[SupervisorState], None]
    ) -> None:
        """Unregister a state listener; unknown callbacks are ignored."""
        try:
            self._state_listeners.remove(callback)
        except ValueError:
            pass

    def _assert_state(self, allowed: set[SupervisorState], action: str) -> None:
        """Raise when the current state is not in *allowed*.

        Args:
            allowed: States in which *action* may run.
            action: Human-readable action name used in the error message.

        Raises:
            RuntimeError: When the supervisor is in any other state."""

        if self.state not in allowed:
            raise RuntimeError(
                f"Cannot {action} while supervisor is in state {self.state.value}"
            )

    # ------------------------------------------------------------------
    # Configuration / session detection
    # ------------------------------------------------------------------

    def configure(
        self,
        *,
        session_tool: str | None = None,
        api_base_url: str = "",
        restart_command: list[str] | None = None,
        restart_cwd: str | None = None,
    ) -> None:
        """Set the session tool and API base URL used for child processes.

        Args:
            session_tool: ``tmux``, ``screen`` or ``None`` to spawn direct children.
            api_base_url: URL children use to reach the control plane.
            restart_command: Full command argv used to spawn a fresh process for a
                full restart. When set, ``restart()`` performs a full process restart.
            restart_cwd: Working directory for the restarted process."""

        self._session_tool = session_tool
        self._api_base_url = api_base_url
        if restart_command is not None:
            self._restart_command = list(restart_command)
        if restart_cwd is not None:
            self._restart_cwd = restart_cwd

    # ------------------------------------------------------------------
    # Process registration
    # ------------------------------------------------------------------

    def register(
        self,
        name: str,
        cmd: list[str],
        *,
        shell: bool = False,
        hidden: bool = False,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        enabled: bool = True,
        readiness_check: Callable[[], Awaitable[bool]] | None = None,
        readiness_timeout: float = 120.0,
    ) -> ManagedProcess:
        """Register a process to be managed.

        Registration does not start the process; call ``start`` or
        ``start_all`` afterwards.  Disabled processes are tracked but
        not started automatically.
        """
        with self._lock:
            if name in self._processes:
                raise ValueError(f"Process '{name}' is already registered")
            proc = ManagedProcess(
                name=name,
                cmd=cmd,
                shell=shell,
                hidden=hidden,
                cwd=cwd,
                env=env,
                enabled=enabled,
                readiness_check=readiness_check,
                readiness_timeout=readiness_timeout,
            )
            self._processes[name] = proc
        # Register with health monitor
        try:
            _health = get_health_monitor()
            _health.register(f"process.{name}", HealthState.STOPPED)
        except Exception:  # health registration is best-effort
            pass
        return proc

    def unregister(self, name: str) -> bool:
        """Remove a registered process.  Stops it first if running."""
        with self._lock:
            proc = self._processes.get(name)
            if proc is None:
                return False
        # Stop outside the lock because stop() may need to await.
        if proc.state in (ProcessState.STARTING, ProcessState.RUNNING):
            asyncio.create_task(self.stop(name))
        with self._lock:
            del self._processes[name]
        return True

    def get(self, name: str) -> ManagedProcess | None:
        """Return a registered process by name, or ``None``."""
        with self._lock:
            return self._processes.get(name)

    def list_processes(self) -> list[ManagedProcess]:
        """Return a snapshot of all registered processes."""
        with self._lock:
            return list(self._processes.values())

    # ------------------------------------------------------------------
    # Starting processes
    # ------------------------------------------------------------------

    async def _process_is_alive(self, proc: ManagedProcess) -> bool:
        """Return True while the managed process (or its session) is alive.

        Direct Popen children are polled. tmux/screen children are checked via
        session liveness. Unknown states are conservatively treated as alive.
        """
        if proc.proc is not None:
            return proc.proc.poll() is None
        if proc.session_name and self._session_tool:
            try:
                if self._session_tool == "tmux":
                    res = await asyncio.to_thread(
                        subprocess.run,
                        ["tmux", "has-session", "-t", proc.session_name],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    return res.returncode == 0
                if self._session_tool == "screen":
                    res = await asyncio.to_thread(
                        subprocess.run,
                        ["screen", "-ls", proc.session_name],
                        capture_output=True,
                        text=True,
                    )
                    return proc.session_name in res.stdout
            except (
                Exception
            ):  # unknown session state is conservatively treated as alive
                return True
        return True

    async def start(self, name: str) -> bool:
        """Start a single registered process."""
        proc = self.get(name)
        if proc is None:
            log.error("[SUPERVISOR] Unknown process: %s", name)
            return False

        if not proc.enabled:
            log.info("[SUPERVISOR] %s is disabled — not starting", name)
            return False

        with self._lock:
            if proc.state in (ProcessState.STARTING, ProcessState.RUNNING):
                log.info("[SUPERVISOR] %s is already %s", name, proc.state.value)
                return True
            proc.state = ProcessState.STARTING
        _update_process_health(name, ProcessState.STARTING)

        try:
            await self._do_start(proc)

            # Optional readiness probe
            if proc.readiness_check is not None:
                ready = False
                exited_early = False
                deadline = time.time() + proc.readiness_timeout
                log.info(
                    "[SUPERVISOR] %s waiting for readiness (timeout %.0fs)...",
                    name,
                    proc.readiness_timeout,
                )
                while time.time() < deadline:
                    try:
                        if await proc.readiness_check():
                            ready = True
                            break
                    except (
                        Exception
                    ):  # a failing readiness probe must not abort the loop
                        pass
                    # If the child already exited (e.g. missing server.jar),
                    # do not keep polling until the full readiness timeout.
                    if not await self._process_is_alive(proc):
                        exit_code = (
                            proc.proc.returncode if proc.proc is not None else "?"
                        )
                        # A concurrent stop() may have changed proc.state while we
                        # were waiting. Treat that as an intentional stop, not an
                        # unexpected startup failure.
                        if proc.state != ProcessState.STARTING:
                            log.info(
                                "[SUPERVISOR] %s stopped during readiness check "
                                "(state: %s, exit code %s)",
                                name,
                                proc.state.value,
                                exit_code,
                            )
                            return False
                        log.error(
                            "[SUPERVISOR] %s exited before becoming ready "
                            "(exit code %s). Its service stays unavailable, "
                            "but the rest of the application continues to run.",
                            name,
                            exit_code,
                        )
                        tail = _read_log_tail(proc.log_file)
                        if tail:
                            log.error(
                                "[SUPERVISOR] %s output (last 30 lines):\n%s",
                                name,
                                tail,
                            )
                        exited_early = True
                        break
                    await asyncio.sleep(1.0)
                if not ready:
                    if not exited_early:
                        log.error(
                            "[SUPERVISOR] %s failed readiness check within %.0fs",
                            name,
                            proc.readiness_timeout,
                        )
                        tail = _read_log_tail(proc.log_file)
                        if not tail and proc.cwd:
                            # On Linux processes usually run inside a
                            # tmux/screen session and never write a
                            # ``proc.log_file`` — fall back to the child's
                            # output files in its working directory (e.g. the
                            # Minecraft server's logs/latest.log) so the
                            # reason is not lost.
                            tail = _read_instance_dir_log_tail(proc.cwd)
                        if tail:
                            log.error(
                                "[SUPERVISOR] %s output (last lines):\n%s",
                                name,
                                tail,
                            )
                    proc.state = ProcessState.FAILED
                    _update_process_health(name, ProcessState.FAILED)
                    return False

            # A concurrent stop() may have changed proc.state while we were
            # blocked in the readiness loop.  Honour that and bail out instead
            # of racing the health monitor with an illegal transition.
            if proc.state != ProcessState.STARTING:
                log.info(
                    "[SUPERVISOR] %s was stopped/restarted during readiness check "
                    "(state: %s) — aborting start",
                    name,
                    proc.state.value,
                )
                return False

            proc.state = ProcessState.RUNNING
            proc.start_time = time.time()
            _update_process_health(name, ProcessState.RUNNING)
            log.info(
                "[SUPERVISOR] %s started (PID %s)",
                name,
                proc.proc.pid if proc.proc else "?",
            )
            return True
        except _ProcessStartupError as exc:
            if exc.intentional:
                log.warning("[SUPERVISOR] %s", exc)
                proc.state = ProcessState.STOPPED
                _update_process_health(name, ProcessState.STOPPED)
            else:
                log.exception("[SUPERVISOR] Failed to start %s", name)
                proc.state = ProcessState.FAILED
                _update_process_health(name, ProcessState.FAILED)
            return False
        except Exception:  # any unexpected start error marks the process FAILED
            log.exception("[SUPERVISOR] Failed to start %s", name)
            proc.state = ProcessState.FAILED
            _update_process_health(name, ProcessState.FAILED)
            return False

    def _prepare_start(
        self, proc: ManagedProcess
    ) -> tuple[list[str], str, dict[str, str]]:
        """Resolve command, working directory and environment for *proc*.

        Validates that the executable exists and (on Linux) carries the
        execute bit before any subprocess is spawned.

        Raises:
            FileNotFoundError: The executable cannot be resolved.
            _ProcessStartupError: The executable lacks the Linux execute bit.
        """
        cmd = list(proc.cmd)
        cwd = str(proc.cwd) if proc.cwd else str(get_base_dir())
        env = os.environ.copy()
        if proc.env:
            env.update(proc.env)
        env["PYTHONIOENCODING"] = "utf-8"

        if not shutil.which(cmd[0]) and not Path(cmd[0]).exists():
            raise FileNotFoundError(f"Executable not found: {cmd[0]}")

        # On Linux, verify the executable has the +x bit before attempting
        # to start it — otherwise the error is cryptic (exit code 126).
        if not IS_WINDOWS and Path(cmd[0]).exists() and not os.access(cmd[0], os.X_OK):
            log.error(
                "[SUPERVISOR] %s: executable permission missing: %s. "
                "Fix with: chmod +x %s",
                proc.name,
                cmd[0],
                cmd[0],
            )
            raise _ProcessStartupError(
                f"{proc.name}: executable permission missing on {cmd[0]}. "
                f"Fix with: chmod +x {cmd[0]}"
            )
        return cmd, cwd, env

    async def _spawn_windows(
        self, proc: ManagedProcess, cmd: list[str], cwd: str, env: dict[str, str]
    ) -> None:
        """Spawn *proc* on Windows, hiding or showing a console window."""
        flags = (
            subprocess.CREATE_NO_WINDOW
            if proc.hidden
            else subprocess.CREATE_NEW_CONSOLE
        )
        if proc.hidden:
            log_dir = get_root_dir() / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            proc.log_file = log_dir / f"{_sanitize_session_name(proc.name)}.log"

            kwargs: dict[str, Any] = {
                "cwd": cwd,
                "env": env,
                "close_fds": True,
                "stdin": subprocess.DEVNULL,
                "creationflags": flags,
            }

            def _spawn_win_log() -> subprocess.Popen | None:
                with open(proc.log_file, "w", encoding="utf-8") as lf:  # type: ignore[arg-type]
                    return subprocess.Popen(cmd, stdout=lf, stderr=lf, **kwargs)

            proc.proc = await asyncio.to_thread(_spawn_win_log)
        else:
            kwargs = {
                "cwd": cwd,
                "env": env,
                "close_fds": True,
                "creationflags": flags,
            }
            proc.proc = await asyncio.to_thread(subprocess.Popen, cmd, **kwargs)

    async def _spawn_tmux(
        self, proc: ManagedProcess, cmd: list[str], cwd: str, env: dict[str, str]
    ) -> None:
        """Start *proc* inside a detached tmux session on Linux."""
        session_name = _sanitize_session_name(f"mc-{proc.name}")
        await asyncio.to_thread(
            subprocess.run,
            ["tmux", "kill-session", "-t", session_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        env_file = _build_session_env_file(env, session_name)
        session_cmd = [
            "tmux",
            "new-session",
            "-d",
            "-s",
            session_name,
        ] + _build_display_env_tmux()
        if env_file is not None:
            session_cmd.extend(
                [
                    "bash",
                    "-c",
                    f'source "{env_file}" && exec {" ".join(shlex.quote(c) for c in cmd)}',
                ]
            )
        else:
            session_cmd.extend(cmd)
        try:
            tmux_proc = await asyncio.to_thread(
                subprocess.Popen,
                session_cmd,
                cwd=cwd,
                env=env,
            )
            if env_file is not None:
                try:
                    tmux_proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
                if tmux_proc.poll() is not None and tmux_proc.returncode != 0:
                    log.error(
                        "[SUPERVISOR] tmux session '%s' failed to start "
                        "(exit code %s). Check that tmux is installed and "
                        "executable.",
                        session_name,
                        tmux_proc.returncode,
                    )
        except FileNotFoundError:
            log.error(
                "[SUPERVISOR] tmux not found. Install it with: "
                "sudo apt install tmux / sudo dnf install tmux / "
                "sudo pacman -S tmux"
            )
            raise _ProcessStartupError("tmux not found — cannot start session")
        proc.session_name = session_name
        self._linux_sessions.append(session_name)
        proc.proc = None

    async def _spawn_screen(
        self, proc: ManagedProcess, cmd: list[str], cwd: str, env: dict[str, str]
    ) -> None:
        """Start *proc* inside a detached GNU screen session on Linux."""
        session_name = _sanitize_session_name(f"mc-{proc.name}")
        await asyncio.to_thread(
            subprocess.run,
            ["screen", "-X", "-S", session_name, "quit"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        env_file = _build_session_env_file(env, session_name)
        session_cmd = ["screen", "-dmS", session_name] + _build_display_env_screen()
        if env_file is not None:
            session_cmd.extend(
                [
                    "bash",
                    "-c",
                    f'source "{env_file}" && exec {" ".join(shlex.quote(c) for c in cmd)}',
                ]
            )
        else:
            session_cmd.extend(cmd)
        try:
            await asyncio.to_thread(
                subprocess.Popen,
                session_cmd,
                cwd=cwd,
                env=env,
            )
        except FileNotFoundError:
            log.error(
                "[SUPERVISOR] screen not found. Install it with: "
                "sudo apt install screen / sudo dnf install screen / "
                "sudo pacman -S screen"
            )
            raise _ProcessStartupError("screen not found — cannot start session")
        proc.session_name = session_name
        self._linux_sessions.append(session_name)
        proc.proc = None

    async def _spawn_with_log(
        self, proc: ManagedProcess, cmd: list[str], cwd: str, env: dict[str, str]
    ) -> None:
        """Spawn *proc* directly, redirecting stdout/stderr to a log file."""
        log_dir = get_root_dir() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / f"{_sanitize_session_name(proc.name)}.log"
        proc.log_file = log_file
        kwargs: dict[str, Any] = {"cwd": cwd, "env": env, "stdin": subprocess.DEVNULL}
        if not IS_WINDOWS:
            kwargs["start_new_session"] = True

        def _spawn_with_log_file() -> subprocess.Popen | None:
            with open(log_file, "w", encoding="utf-8") as lf:
                return subprocess.Popen(cmd, stdout=lf, stderr=lf, **kwargs)

        proc.proc = await asyncio.to_thread(_spawn_with_log_file)

    async def _check_immediate_exit(self, proc: ManagedProcess, cmd: list[str]) -> None:
        """Raise ``_ProcessStartupError`` if *proc* exits right after starting.

        Polls for one second so spawn failures (missing libraries, bad args)
        surface as actionable errors instead of a silently dead process.
        """
        if proc.proc is None:
            return
        for _ in range(20):
            await asyncio.sleep(0.05)
            if proc.proc.poll() is not None:
                code = proc.proc.returncode
                tail = _read_log_tail(proc.log_file)
                msg = (
                    f"{proc.name} exited immediately with code {code} "
                    f"(command: {cmd[0]!r})"
                )
                if not IS_WINDOWS and code == 126:
                    msg += (
                        "\nThis usually means the executable lacks execute "
                        "permission. Fix: chmod +x <executable>"
                    )
                elif not IS_WINDOWS and code == 127:
                    msg += (
                        "\nThis usually means the executable was not found "
                        "or a required dependency is missing."
                    )
                if tail:
                    msg += f"\n--- subprocess output (last 30 lines) ---\n{tail}"
                raise _ProcessStartupError(msg, intentional=(code == 0))

    async def _do_start(self, proc: ManagedProcess) -> None:
        """Low-level process start with cross-platform window/session handling."""
        cmd, cwd, env = self._prepare_start(proc)

        if IS_WINDOWS:
            await self._spawn_windows(proc, cmd, cwd, env)
        elif proc.shell:
            # Shell processes (GUI) are desktop apps: keep a real PID so shutdown
            # can terminate/kill them reliably (tmux/screen sessions may outlive a
            # session kill on some Qt/WebKit setups).
            await self._spawn_with_log(proc, cmd, cwd, env)
        elif self._session_tool == "tmux":
            await self._spawn_tmux(proc, cmd, cwd, env)
        elif self._session_tool == "screen":
            await self._spawn_screen(proc, cmd, cwd, env)
        else:
            await self._spawn_with_log(proc, cmd, cwd, env)

        # Brief wait to catch immediate startup failures.
        await self._check_immediate_exit(proc, cmd)

    async def start_all(self) -> dict[str, bool]:
        """Start all registered non-shell backend processes in parallel.

        Disabled processes are tracked but skipped.
        """
        names = [
            proc.name
            for proc in self.list_processes()
            if not proc.shell and proc.enabled
        ]
        results_list = await asyncio.gather(
            *(self.start(name) for name in names),
            return_exceptions=True,
        )
        results: dict[str, bool] = {}
        for name, res in zip(names, results_list):
            if isinstance(res, Exception):
                log.warning("[SUPERVISOR] start_all: %s raised %s", name, res)
                results[name] = False
            else:
                results[name] = res  # type: ignore[assignment]
        return results

    async def start_shell(self) -> dict[str, bool]:
        """Start registered shell processes (e.g. the GUI) in parallel."""
        names = [proc.name for proc in self.list_processes() if proc.shell]
        results_list = await asyncio.gather(
            *(self.start(name) for name in names),
            return_exceptions=True,
        )
        results: dict[str, bool] = {}
        for name, res in zip(names, results_list):
            if isinstance(res, Exception):
                log.warning("[SUPERVISOR] start_shell: %s raised %s", name, res)
                results[name] = False
            else:
                results[name] = res  # type: ignore[assignment]
        return results

    # ------------------------------------------------------------------
    # Stopping processes
    # ------------------------------------------------------------------

    async def stop(
        self,
        name: str,
        *,
        graceful_timeout: float = 5.0,
        force_timeout: float = 5.0,
    ) -> bool:
        """Stop a single process gracefully, then forcefully if needed."""
        proc = self.get(name)
        if proc is None:
            log.warning("[SUPERVISOR] stop() unknown process: %s", name)
            return False

        with self._lock:
            if proc.state in (ProcessState.STOPPED, ProcessState.FAILED):
                return True
            if proc.state == ProcessState.STOPPING:
                return False
            proc.state = ProcessState.STOPPING
        _update_process_health(name, ProcessState.STOPPING)

        try:
            await self._do_stop(
                proc, graceful_timeout=graceful_timeout, force_timeout=force_timeout
            )
            proc.state = ProcessState.STOPPED
            _update_process_health(name, ProcessState.STOPPED)
            proc.proc = None
            proc.session_name = None
            log.info("[SUPERVISOR] %s stopped", name)
            return True
        except Exception as exc:  # any unexpected stop error marks the process FAILED
            log.exception("[SUPERVISOR] Failed to stop %s", name)
            proc.state = ProcessState.FAILED
            _update_process_health(name, ProcessState.FAILED)
            return False

    async def _do_stop(
        self,
        proc: ManagedProcess,
        *,
        graceful_timeout: float,
        force_timeout: float,
    ) -> None:
        """Low-level stop with tmux/screen/Popen handling."""
        # Linux session stop
        if not IS_WINDOWS and self._session_tool and proc.session_name:
            try:
                if self._session_tool == "tmux":
                    await asyncio.to_thread(
                        subprocess.run,
                        ["tmux", "kill-session", "-t", proc.session_name],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                elif self._session_tool == "screen":
                    await asyncio.to_thread(
                        subprocess.run,
                        ["screen", "-X", "-S", proc.session_name, "quit"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                if proc.session_name in self._linux_sessions:
                    self._linux_sessions.remove(proc.session_name)
            except OSError as exc:
                log.warning(
                    "[SUPERVISOR] Session stop failed for %s: %s", proc.name, exc
                )
            # Clean up session env file
            try:
                env_file = _session_env_file(proc.session_name)
                if env_file.exists():
                    env_file.unlink()
            except OSError:
                pass
            return

        # Direct Popen stop
        p = proc.proc
        if p is None or p.poll() is not None:
            return

        if IS_WINDOWS:
            try:
                await asyncio.to_thread(
                    subprocess.run,
                    ["taskkill", "/PID", str(p.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    timeout=2.0,
                )
                # Wait briefly for graceful termination
                try:
                    await asyncio.to_thread(p.wait, timeout=graceful_timeout)
                    return
                except subprocess.TimeoutExpired:
                    pass
            except (OSError, subprocess.TimeoutExpired) as exc:
                log.warning("[SUPERVISOR] taskkill failed for %s: %s", proc.name, exc)

            # Force kill tree
            try:
                await asyncio.to_thread(
                    subprocess.run,
                    ["taskkill", "/F", "/T", "/PID", str(p.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    timeout=force_timeout,
                )
                await asyncio.to_thread(p.wait, timeout=force_timeout)
            except (OSError, subprocess.TimeoutExpired) as exc:
                log.warning("[SUPERVISOR] Force kill failed for %s: %s", proc.name, exc)
        else:
            try:
                p.terminate()
                await asyncio.to_thread(p.wait, timeout=graceful_timeout)
                return
            except subprocess.TimeoutExpired:
                try:
                    p.kill()
                    await asyncio.to_thread(p.wait, timeout=force_timeout)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    log.warning("[SUPERVISOR] Kill failed for %s: %s", proc.name, exc)
            except OSError as exc:
                log.warning("[SUPERVISOR] Terminate failed for %s: %s", proc.name, exc)

    async def stop_all(
        self,
        *,
        keep_shell: bool = False,
        graceful_timeout: float = 5.0,
        force_timeout: float = 5.0,
    ) -> dict[str, bool]:
        """Stop all registered processes in parallel.

        If *keep_shell* is True, shell processes (the GUI) are left running.
        """
        names = [
            proc.name
            for proc in self.list_processes()
            if not (keep_shell and proc.shell)
        ]
        results_list = await asyncio.gather(
            *(
                self.stop(
                    name,
                    graceful_timeout=graceful_timeout,
                    force_timeout=force_timeout,
                )
                for name in names
            ),
            return_exceptions=True,
        )
        results: dict[str, bool] = {}
        for name, res in zip(names, results_list):
            if isinstance(res, Exception):
                log.warning("[SUPERVISOR] stop_all: %s raised %s", name, res)
                results[name] = False
            else:
                results[name] = res  # type: ignore[assignment]
        return results

    # ------------------------------------------------------------------
    # API server lifecycle (asyncio task, not thread)
    # ------------------------------------------------------------------

    def set_api_server_task(
        self, task: asyncio.Task, server: Any, base_url: str
    ) -> None:
        """Store the running API server task and uvicorn server object."""
        self._api_server_task = task
        self._api_server = server
        self._api_base_url = base_url

    async def stop_api_server(self, timeout: float = 5.0) -> bool:
        """Gracefully stop the API server task and wait for port release."""
        if self._api_server_task is None or self._api_server_task.done():
            return True

        log.info("[SUPERVISOR] Stopping API server...")
        if self._api_server is not None:
            try:
                self._api_server.should_exit = True
            except (AttributeError, OSError) as exc:
                log.warning("[SUPERVISOR] Error setting should_exit: %s", exc)

        # Prefer uvicorn's graceful path: ``should_exit`` makes ``serve()``
        # close the listening socket and return on its own.  Cancelling the
        # task immediately can interrupt that path and leave the port bound.
        task = self._api_server_task
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except TimeoutError:
            log.warning(
                "[SUPERVISOR] API server did not stop within %.1fs — cancelling",
                timeout,
            )
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except (TimeoutError, asyncio.CancelledError):
                log.warning("[SUPERVISOR] API server task did not cancel cleanly")
        except asyncio.CancelledError:
            log.warning("[SUPERVISOR] API server task was cancelled")

        self._api_server_task = None
        self._api_server = None

        # Extract host/port from base_url and wait for release
        try:
            host, port = self._parse_api_url(self._api_base_url)
            freed = await _wait_for_port_free(host, port, timeout=timeout)
            if not freed:
                log.warning("[SUPERVISOR] API port %s:%s still in use", host, port)
                return False
        except (
            Exception
        ) as exc:  # port wait is defensive; failure should not crash shutdown
            log.warning("[SUPERVISOR] Could not parse API URL: %s", exc)

        log.info("[SUPERVISOR] API server stopped")
        return True

    @staticmethod
    def _parse_api_url(base_url: str) -> tuple[str, int]:
        """Parse host and port from an API base URL like http://127.0.0.1:29185/api/v1."""
        from urllib.parse import urlparse

        parsed = urlparse(base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        return host, port

    # ------------------------------------------------------------------
    # High-level lifecycle commands
    # ------------------------------------------------------------------

    async def shutdown(self, *, delay: float = 0.0, restart: bool = False) -> None:
        """Shut down the application.

        If *restart* is True, the GUI shell is kept alive and the supervisor
        will transition back to RUNNING after restarting backend services.

        This method is idempotent: calling it while already shutting down
        is a no-op (logged and returned) instead of raising RuntimeError.
        """
        # COUNTDOWN is also allowed because shutdown_countdown calls this after
        # the timer expires, and an immediate shutdown cancels an active countdown.
        allowed = {
            SupervisorState.IDLE,
            SupervisorState.STARTING,
            SupervisorState.RUNNING,
            SupervisorState.COUNTDOWN,
        }
        with self._lock:
            current = self._state

        # Handle concurrent/repeated calls gracefully — no exception.
        if current not in allowed:
            if current in {
                SupervisorState.SHUTTING_DOWN,
                SupervisorState.RESTARTING,
                SupervisorState.COMPLETE,
            }:
                log.info(
                    "[SUPERVISOR] Shutdown/restart already in progress (state=%s) — ignoring",
                    current.value,
                )
                return
            log.warning(
                "[SUPERVISOR] Cannot %s in state %s — ignoring",
                "shut down" if not restart else "restart",
                current.value,
            )
            return

        if current == SupervisorState.COUNTDOWN:
            log.info("[SUPERVISOR] Cancelling active shutdown countdown")
            self.clear_shutdown_status()

        if delay > 0 and not restart:
            # Console countdown handled by caller; just sleep here.
            await asyncio.sleep(delay)

        self.state = (
            SupervisorState.SHUTTING_DOWN if not restart else SupervisorState.RESTARTING
        )

        # 1. Stop all backend child processes.
        await self.stop_all(keep_shell=restart, graceful_timeout=5.0, force_timeout=5.0)

        if not restart:
            # 2a. Full shutdown: stop the API server, then the GUI.
            await self.stop_api_server(timeout=5.0)
            await self.stop_all(graceful_timeout=5.0, force_timeout=5.0)
            self.state = SupervisorState.COMPLETE
            if self._shutdown_complete_event is not None:
                self._shutdown_complete_event.set()
        else:
            # 2b. Restart: keep API server + GUI alive, restart backend children.
            log.info("[SUPERVISOR] Restarting backend services...")
            await asyncio.sleep(0.5)  # Let OS release handles.
            await self._restart_backend()

    async def _restart_backend(self) -> None:
        """Restart backend children after a shutdown(keep_shell=True).

        The API server itself is kept alive in this design, so we only confirm
        it is still reachable before declaring the restart complete.
        """
        self.state = SupervisorState.STARTING

        # Start backend children again.
        await self.start_all()

        # Confirm the API server is fully operational (health + event bus + SSE).
        if self._api_base_url:
            if not await _wait_for_api_ready(self._api_base_url, timeout=15.0):
                log.warning(
                    "[SUPERVISOR] API server was not reachable after restart; "
                    "children are running but the dashboard may need a manual reload."
                )
            else:
                # Additional check: verify event bus / SSE endpoint responds
                await _wait_for_sse_ready(self._api_base_url, timeout=10.0)

        # Notify listeners (including the GUI via SSE) that the backend is back.
        try:
            from core.api.eventbus import event_bus

            await event_bus.publish("server.started", {})
        except Exception as exc:  # restart must succeed even if event publishing fails
            log.debug(
                "[SUPERVISOR] Could not publish restart completion event: %s", exc
            )

        self.state = SupervisorState.RUNNING
        log.info("[SUPERVISOR] Restart complete")

    def _spawn_replacement_process(self) -> None:
        """Spawn a replacement supervisor process for a full restart.

        Raises:
            RuntimeError: When no restart command was configured.
        """
        import subprocess
        import sys

        cmd = self._restart_command
        if not cmd:
            raise RuntimeError("No restart command configured")
        env = os.environ.copy()
        if getattr(sys, "frozen", False):
            # PyInstaller 6+ bootloader: reset inherited extraction/runtime state so
            # the restarted executable boots like a fresh launch (avoids missing bundled
            # modules such as _multiprocessing in the child process on Windows).
            env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            for key in ("_MEIPASS2", "PYTHONHOME", "PYTHONPATH"):
                env.pop(key, None)
            for key in list(env):
                if key.startswith("_PYI_"):
                    env.pop(key, None)
        cwd = self._restart_cwd or os.getcwd()
        kwargs: dict[str, Any] = {
            "cwd": cwd,
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": False if os.name == "nt" else True,
        }
        if os.name == "nt":
            # Match GUI launcher behavior: suppress console window without creating
            # a detached/empty terminal for console-subsystem builds.
            CREATE_NO_WINDOW = 0x08000000
            kwargs["creationflags"] = CREATE_NO_WINDOW
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(cmd, **kwargs)
        log.info("[SUPERVISOR] Spawned replacement process: %s", cmd)

    async def _full_process_restart(self) -> None:
        """Restart the whole tool process.

        Keeps the GUI shell alive so the window can show the restart overlay and
        reconnect to the new process. Stops backend children and the API server,
        spawns a fresh supervisor process, then exits this process.
        """
        log.info("[SUPERVISOR] Full process restart requested")
        self.state = SupervisorState.RESTARTING

        # Notify GUI before API goes down.
        try:
            from core.api.eventbus import event_bus

            await event_bus.publish("server.restarting", {"version": None})
        except Exception as exc:
            log.debug("[SUPERVISOR] Could not publish restarting event: %s", exc)

        # Give SSE/event delivery a moment to flush.
        await asyncio.sleep(0.3)

        # Stop backend children, keep GUI alive for reconnect overlay.
        await self.stop_all(keep_shell=True, graceful_timeout=5.0, force_timeout=5.0)

        # Release API port for the replacement process.
        await self.stop_api_server(timeout=5.0)

        # Spawn replacement before exiting.
        self._spawn_replacement_process()

        self.state = SupervisorState.COMPLETE
        if self._shutdown_complete_event is not None:
            self._shutdown_complete_event.set()

        log.info("[SUPERVISOR] Exiting current process for full restart")
        await asyncio.sleep(0.2)
        os._exit(0)

    async def restart(self) -> None:
        """Public restart command.

        Performs a full process restart when a restart command is configured
        (re-reads config, rebinds API/ports, restarts all services). Falls back
        to a soft backend-only restart when no restart command is available.
        """
        self._assert_state(
            {SupervisorState.IDLE, SupervisorState.STARTING, SupervisorState.RUNNING},
            "restart",
        )
        if self._restart_command:
            await self._full_process_restart()
            return
        await self.shutdown(restart=True)

    async def full_exit(self) -> None:
        """Exit the supervisor process cleanly."""
        await self.shutdown()
        # Signal the event loop to exit.
        if self._loop is not None:
            self._loop.stop()

    async def shutdown_countdown(
        self,
        delay: float | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> bool:
        """Count down from *delay* seconds, then shut down.

        Returns True if shutdown completed, False if cancelled.
        """
        self._assert_state(
            {SupervisorState.IDLE, SupervisorState.STARTING, SupervisorState.RUNNING},
            "start shutdown countdown",
        )
        if delay is None:
            delay = self.shutdown_delay
        if cancel_event is None:
            cancel_event = shutdown_cancel_event
        self.state = SupervisorState.COUNTDOWN
        remaining = int(delay)
        try:
            while remaining > 0:
                if cancel_event.is_set():
                    self.state = SupervisorState.RUNNING
                    self.clear_shutdown_status()
                    return False
                self.write_shutdown_status(remaining, self.state.value)
                log.info("Shutdown in %d seconds... Press 'stop' to cancel.", remaining)
                await asyncio.wait_for(cancel_event.wait(), timeout=1.0)
                if cancel_event.is_set():
                    self.state = SupervisorState.RUNNING
                    self.clear_shutdown_status()
                    return False
                remaining -= 1
        except TimeoutError:
            pass

        self.write_shutdown_status(0, SupervisorState.SHUTTING_DOWN.value)
        await self.shutdown()
        return True

    # ------------------------------------------------------------------
    # Monitoring
    # ------------------------------------------------------------------

    async def health_check(self) -> dict[str, Any]:
        """Return a snapshot of process health."""
        result: dict[str, Any] = {"state": self.state.value, "processes": {}}
        for proc in self.list_processes():
            alive = False
            if proc.proc is not None:
                alive = proc.proc.poll() is None
            result["processes"][proc.name] = {
                "state": proc.state.value,
                "alive": alive,
                "restart_count": proc.restart_count,
                "shell": proc.shell,
            }
        return result

    def write_shutdown_status(self, remaining: int | None, state: str) -> None:
        """Write current shutdown state to a runtime file for the API."""
        try:
            status_file = self._runtime_dir / "shutdown_status"
            data = {"remaining": remaining, "state": state}
            status_file.write_text(json.dumps(data), encoding="utf-8")
        except (OSError, TypeError):
            pass

    def clear_shutdown_status(self) -> None:
        """Delete the runtime shutdown-status file, ignoring I/O errors."""
        try:
            (self._runtime_dir / "shutdown_status").unlink(missing_ok=True)
        except OSError:
            pass

    def kill_all_linux_sessions(self) -> None:
        """Kill all tracked tmux/screen sessions.

        Called by external processes (e.g. gui.py) when the supervisor
        process has been terminated but its child sessions may still be
        running.
        """
        if IS_WINDOWS or not self._session_tool:
            return
        for name in list(self._linux_sessions):
            try:
                if self._session_tool == "tmux":
                    subprocess.run(
                        ["tmux", "kill-session", "-t", name],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                        check=False,
                    )
                elif self._session_tool == "screen":
                    subprocess.run(
                        ["screen", "-X", "-S", name, "quit"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                        check=False,
                    )
            except (OSError, subprocess.TimeoutExpired) as exc:
                log.debug("[SUPERVISOR] Session cleanup failed for %s: %s", name, exc)
        self._linux_sessions.clear()
        # Clean up session env files
        try:
            env_dir = get_root_dir() / "tmp"
            if env_dir.is_dir():
                for f in env_dir.glob("session_env_*.sh"):
                    try:
                        f.unlink()
                    except OSError:
                        pass
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

_supervisor: ProcessSupervisor | None = None

# Shared event used to cancel an active shutdown countdown from the GUI/API.
shutdown_cancel_event = asyncio.Event()


def get_supervisor() -> ProcessSupervisor:
    """Return the global supervisor instance, creating it if necessary."""
    global _supervisor
    if _supervisor is None:
        _supervisor = ProcessSupervisor()
    return _supervisor


def set_supervisor(supervisor: ProcessSupervisor) -> None:
    """Replace the global supervisor instance (used by tests)."""
    global _supervisor
    _supervisor = supervisor
