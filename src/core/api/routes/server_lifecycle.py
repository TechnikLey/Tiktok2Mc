"""Endpoints that start, stop and monitor the supervised Minecraft server process."""

import asyncio
import logging
import sys
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException

from core.java_utils import (
    MIN_JAVA_VERSION,
    detect_java,
    install_java_linux,
    install_java_windows,
)
from core.lifecycle import ProcessState, get_supervisor
from core.minecraft_readiness import make_minecraft_readiness_check
from core.paths import get_base_dir, get_config_file, get_root_dir
from core.server_jar import ServerJarError, ensure_instance_jar

log = logging.getLogger(__name__)

router = APIRouter(tags=["Server Lifecycle"])

SERVER_PROCESS_NAME = "Minecraft Server"
IS_WINDOWS = sys.platform == "win32"
SUFFIX = ".exe" if IS_WINDOWS else ".bin"

# The Minecraft server can take a while to finish its first boot on slower
# machines (world generation, datapack load). Give it generous headroom so a
# slow start is not mistaken for a crash, while still failing on a real stall.
MC_READINESS_TIMEOUT = 240.0


def _read_instance_log_tail(instance_dir: Path, max_lines: int = 40) -> str:
    """Return diagnostic tail of the MC server log for *instance_dir*.

    On failure the GUI should show why the server did not become ready,
    instead of a generic message. Prefers ``latest.log`` and falls back to
    ``debug.log`` when no ``latest.log`` exists.
    """
    for name in ("latest.log", "debug.log"):
        path = instance_dir / "logs" / name
        if not path.exists():
            continue
        try:
            lines = path.read_text("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        return "\n".join(lines[-max_lines:])
    return ""


async def auto_start_mc_instances() -> None:
    """Start all MC server instances that have ``auto_start: True``.

    The default instance is already registered and started by the supervisor's
    ``start_all()``.  This function handles non-default instances that need
    dynamic registration before they can be started.
    """
    from core.api.services.server_files import get_instance_dir, load_instances

    supervisor = get_supervisor()
    instances = load_instances()

    for inst_id, inst_data in instances.items():
        if not inst_data.get("auto_start", False):
            continue
        if not inst_data.get("enabled", True):
            continue

        pname = _proc_name(inst_id)

        # Default instance is already registered — skip it
        if supervisor.get(pname) is not None:
            continue

        # Non-default instance: dynamically register then start
        instance_dir = get_instance_dir(inst_id)
        jar_path = instance_dir / "server.jar"
        if not jar_path.exists() or jar_path.stat().st_size == 0:
            # Download the missing version automatically (and place it in the
            # instance folder), instead of silently skipping the instance.
            version = inst_data.get("version") or "1.21.11"
            try:
                ensure_instance_jar(inst_id, str(version))
            except ServerJarError as exc:
                log.warning(
                    "[AUTO-START] Instance '%s' has no server.jar and the "
                    "automatic download failed — skipping: %s",
                    inst_id,
                    exc,
                )
                continue

        port = inst_data.get("port", 25565)
        try:
            cmd = _build_server_cmd(instance_dir, port)
            supervisor.register(
                pname,
                cmd,
                cwd=instance_dir,
                hidden=True,
                readiness_check=make_minecraft_readiness_check(instance_dir),
                readiness_timeout=MC_READINESS_TIMEOUT,
            )
            log.info(
                "[AUTO-START] Registered and starting server instance '%s'", inst_id
            )
            await supervisor.start(pname)
        except Exception as exc:
            log.warning("[AUTO-START] Failed to start instance '%s': %s", inst_id, exc)


# Background Java installation state, polled by the GUI.
# Uses a dict keyed by install_id to avoid race conditions between concurrent requests.
_JAVA_INSTALL: dict[str, dict] = {}


def _new_install_id() -> str:
    """Return a short random id used to correlate Java install jobs."""
    return uuid.uuid4().hex[:8]


def _proc_name(instance_id: str) -> str:
    """Return the supervisor process name for an instance.

    The default instance keeps the historic process name; other instances are
    suffixed with their id."""

    if instance_id == "default":
        return SERVER_PROCESS_NAME
    return f"{SERVER_PROCESS_NAME}:{instance_id}"


def _java_status_payload(install_id: str | None = None) -> dict:
    """Structured Java status for the GUI (detection + install progress)."""
    status = detect_java(get_root_dir(), get_config_file())
    payload = {
        "ok": status.ok,
        "path": status.path or None,
        "version": status.version or None,
        "source": status.source,
        "reason": status.reason,
        "hints": status.hints,
        "autoInstallable": status.auto_installable,
        "minJavaVersion": MIN_JAVA_VERSION,
    }
    if install_id and install_id in _JAVA_INSTALL:
        payload["install"] = dict(_JAVA_INSTALL[install_id])
    return payload


async def _run_java_install(install_id: str) -> None:
    """Run the platform-appropriate Java installer in the background."""
    _JAVA_INSTALL[install_id] = {
        "installing": True,
        "message": "Starting Java installation...",
        "done": False,
        "ok": False,
    }
    try:
        if IS_WINDOWS:
            ok, message = await asyncio.to_thread(install_java_windows, get_root_dir())
        else:
            ok, message = await asyncio.to_thread(install_java_linux, get_root_dir())
        _JAVA_INSTALL[install_id].update(message=message, done=True, ok=ok)
        log.info("Java install finished ok=%s: %s", ok, message)
    except (
        Exception
    ) as exc:  # background install: any crash is surfaced via install state
        log.exception("Java installation crashed")
        _JAVA_INSTALL[install_id].update(
            message=f"Java installation crashed: {exc}", done=True, ok=False
        )
    finally:
        _JAVA_INSTALL[install_id]["installing"] = False


def _require_java() -> None:
    """Raise a clear HTTP 400 when no usable Java runtime is present.

    This is the pre-flight check: it runs in the API process before any
    Minecraft server subprocess is spawned, so the GUI receives a precise,
    actionable error instead of a generic "failed to start".
    """
    status = detect_java(get_root_dir(), get_config_file())
    if status.ok:
        return
    reason = status.reason or "No suitable Java runtime was found."
    raise HTTPException(
        status_code=400,
        detail=(
            f"Minecraft needs Java {MIN_JAVA_VERSION}+ to start. {reason} "
            f"Use the 'Install Java' button in the Server Manager, or run one of:\n"
            + "\n".join(status.hints)
        ),
    )


def _find_server_exe() -> Path | None:
    """Locate the Minecraft server executable/binary or source script."""
    base = get_base_dir()
    candidates = [
        base / "core" / f"server{SUFFIX}",
        base / f"server{SUFFIX}",
        base.parent / "core" / f"server{SUFFIX}",
    ]

    # P3a versioned release: program binaries live in the active app dir
    # (e.g. <root>/app-vX.Y.Z/core/server.exe), while the API process may run
    # from the install root (start.exe). Without this, dynamic server starts
    # fail with "Minecraft server executable not found".
    try:
        from core.paths import get_active_app_dir

        active_app = get_active_app_dir()
    except Exception:
        active_app = None
    if active_app is not None:
        candidates.extend(
            [
                active_app / "core" / f"server{SUFFIX}",
                active_app / f"server{SUFFIX}",
            ]
        )

    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    # Development fallback: server.py
    dev_server = (
        Path(__file__).resolve().parent.parent.parent.parent / "python" / "server.py"
    )
    if dev_server.exists():
        return dev_server
    return None


def _build_server_cmd(instance_dir: Path, port: int) -> list[str]:
    """Build the command list to start a Minecraft server instance."""
    server_exe = _find_server_exe()
    if server_exe is None:
        raise HTTPException(
            status_code=500, detail="Minecraft server executable not found"
        )

    cmd: list[str] = []
    if server_exe.suffix == ".py":
        cmd.append(sys.executable)
    cmd.append(str(server_exe))
    cmd.extend(["--instance-dir", str(instance_dir), "--port", str(port)])
    return cmd


# ---------------------------------------------------------------------------
# Status builder
# ---------------------------------------------------------------------------


def _build_status(proc) -> dict:
    """Build the JSON status payload from a supervised process, or a stopped payload for ``None``."""
    if proc is None:
        return {
            "status": "stopped",
            "state": "stopped",
            "alive": False,
            "pid": None,
            "uptime": None,
            "restartCount": 0,
        }
    alive = proc.proc is not None and proc.proc.poll() is None
    uptime_seconds = None
    if alive and proc.start_time > 0 and proc.state == ProcessState.RUNNING:
        uptime_seconds = int(time.time() - proc.start_time)
    return {
        "status": proc.state.value,
        "state": proc.state.value,
        "alive": alive,
        "pid": proc.proc.pid if proc.proc and alive else None,
        "uptime": uptime_seconds,
        "restartCount": proc.restart_count,
    }


# ── Java status / install (registered before per-instance routes so that
# the literal path "/server/java/status" wins over "/server/{id}/status") ──


@router.get("/server/java/status")
async def java_status(install_id: str | None = None):
    """Return Java detection and installation status (``GET /server/java/status``)."""
    return _java_status_payload(install_id)


@router.post("/server/java/install")
async def java_install():
    # Check if any install is currently in progress
    """Report or start a platform-specific Java installation (``POST /server/java/install``).

    Returns ``already_installed``/``in_progress``/``started`` and raises 400 when
    automatic installation is not supported."""

    any_installing = any(v.get("installing") for v in _JAVA_INSTALL.values())
    if any_installing:
        # Return the first in-progress install
        for inst in _JAVA_INSTALL.values():
            if inst.get("installing"):
                return {
                    "status": "in_progress",
                    "message": inst.get("message")
                    or "Java installation is already in progress...",
                }

    status = detect_java(get_root_dir(), get_config_file())
    if status.ok:
        return {
            "status": "already_installed",
            "message": f"Java {status.version} is already available at {status.path}",
        }
    if not status.auto_installable:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Automatic installation is not supported on this system. "
                f"Install Java {MIN_JAVA_VERSION}+ manually:\n"
                + "\n".join(status.hints)
            ),
        )

    install_id = _new_install_id()
    asyncio.create_task(_run_java_install(install_id))
    return {
        "status": "started",
        "message": "Java installation started...",
        "install_id": install_id,
    }


# ── Per-instance endpoints ─────────────────────────────────────────


@router.get("/server/{instance_id}/status")
async def server_instance_status(instance_id: str):
    """Return lifecycle status for one server instance."""
    supervisor = get_supervisor()
    proc = supervisor.get(_proc_name(instance_id))
    return _build_status(proc)


@router.post("/server/{instance_id}/start")
async def server_instance_start(instance_id: str):
    # Pre-flight: fail fast with a clear message when Java is missing/too old,
    # instead of spawning a subprocess that dies with a cryptic error.
    """Start an instance after a Java pre-flight check.

    Missing instances other than ``default`` are registered from the instance
    metadata before the supervisor is asked to start them."""

    _require_java()

    supervisor = get_supervisor()
    pname = _proc_name(instance_id)
    proc = supervisor.get(pname)

    # If not registered, dynamically register the instance process
    if proc is None:
        if instance_id == "default":
            raise HTTPException(
                status_code=404,
                detail=f"Server instance '{instance_id}' is not registered",
            )

        from core.api.services.server_files import get_instance_dir, load_instances

        instances = load_instances()
        if instance_id not in instances:
            raise HTTPException(
                status_code=404,
                detail=f"Server instance '{instance_id}' not found in configuration",
            )

        inst_data = instances[instance_id]
        instance_dir = get_instance_dir(instance_id)
        jar_path = instance_dir / "server.jar"
        if not jar_path.exists() or jar_path.stat().st_size == 0:
            # Auto-download the configured version and place it in the
            # instance directory instead of requiring a manual move.
            version = str(inst_data.get("version") or "1.21.11")
            try:
                ensure_instance_jar(instance_id, version)
            except ServerJarError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Instance '{instance_id}' has no server.jar and the "
                        f"automatic download of version '{version}' failed: {exc}"
                    ),
                )

        port = inst_data.get("port", 25565)
        cmd = _build_server_cmd(instance_dir, port)

        try:
            proc = supervisor.register(
                pname,
                cmd,
                cwd=instance_dir,
                hidden=True,
                readiness_check=make_minecraft_readiness_check(instance_dir),
                readiness_timeout=MC_READINESS_TIMEOUT,
            )
            log.info(
                "Dynamically registered server process '%s' with cmd: %s", pname, cmd
            )
        except ValueError:
            # Race: already registered between our get() and register()
            proc = supervisor.get(pname)
            if proc is None:
                raise HTTPException(
                    status_code=500, detail="Failed to register process"
                )

    if proc.state == ProcessState.RUNNING:
        return {
            "status": "already_running",
            "message": f"Server '{instance_id}' is already running",
        }

    # Sync datapack from default server before starting
    try:
        from core.api.services.server_files import sync_datapack_to_instance

        sync_datapack_to_instance(instance_id)
    except Exception:  # best-effort sync; server starts with whatever is on disk
        log.warning(
            "[DATAPACK] Failed to sync datapack for '%s' — server will use whatever is on disk",
            instance_id,
        )

    try:
        success = await supervisor.start(pname)
        if success:
            # Start console capture for this instance
            from core.api.services.console_capture import start_instance_capture
            from core.api.services.server_files import get_instance_dir

            start_instance_capture(instance_id, get_instance_dir(instance_id))
            return {"status": "started", "message": f"Server '{instance_id}' started"}
        # Start failed: it either crashed or never became ready within the
        # readiness window. Surface the actual server log so the GUI shows a
        # concrete reason instead of a generic "failed to start".
        from core.api.services.server_files import get_instance_dir

        tail = _read_instance_log_tail(get_instance_dir(instance_id))
        detail = (
            f"Server '{instance_id}' did not become ready within "
            f"{MC_READINESS_TIMEOUT:.0f}s."
        )
        if tail:
            detail += " Last server log output:\n" + tail
        log.error("[SERVER-START] %s", detail)
        raise HTTPException(status_code=500, detail=detail)
    except HTTPException:
        raise
    except Exception as e:  # any unexpected error becomes an HTTP 500
        log.exception("Failed to start server '%s'", instance_id)
        raise HTTPException(status_code=500, detail=f"Failed to start: {e}")


@router.post("/server/{instance_id}/stop")
async def server_instance_stop(instance_id: str):
    """Stop an instance through the supervisor."""
    supervisor = get_supervisor()
    pname = _proc_name(instance_id)
    proc = supervisor.get(pname)
    if proc is None:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' is not registered"
        )

    if proc.state == ProcessState.STOPPED:
        return {
            "status": "already_stopped",
            "message": f"Server '{instance_id}' is already stopped",
        }

    try:
        # Stop console capture BEFORE killing the server process so the
        # shutdown lines written during graceful termination are not
        # captured and forwarded to the GUI console.
        from core.api.services.console_capture import stop_instance_capture

        stop_instance_capture(instance_id)

        success = await supervisor.stop(pname)
        if success:
            return {"status": "stopped", "message": f"Server '{instance_id}' stopped"}
        raise HTTPException(
            status_code=500, detail=f"Server '{instance_id}' failed to stop"
        )
    except HTTPException:
        raise
    except Exception as e:  # any unexpected error becomes an HTTP 500
        log.exception("Failed to stop server '%s'", instance_id)
        raise HTTPException(status_code=500, detail=f"Failed to stop: {e}")


@router.post("/server/{instance_id}/restart")
async def server_instance_restart(instance_id: str):
    """Restart an instance in the background.

    The response is returned immediately; the actual stop/start runs as a task."""

    supervisor = get_supervisor()
    pname = _proc_name(instance_id)
    proc = supervisor.get(pname)
    if proc is None:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' is not registered"
        )

    async def _bg_restart():
        """Stop then start the instance, logging failures because the response has already been sent."""
        try:
            await supervisor.stop(pname)
            await supervisor.start(pname)
        except Exception:  # background restart failures are only logged
            log.exception("Background restart failed for '%s'", instance_id)

    asyncio.create_task(_bg_restart())
    return {
        "status": "restart_requested",
        "message": f"Server '{instance_id}' restart initiated",
    }


# ── Legacy default-server endpoints (backward compat) ──────────────


@router.get("/server/status")
async def server_status():
    """Return status for the default server instance."""
    supervisor = get_supervisor()
    proc = supervisor.get(SERVER_PROCESS_NAME)
    return _build_status(proc)


@router.post("/server/start")
async def server_start():
    """Start the default server instance."""
    return await server_instance_start("default")


@router.post("/server/stop")
async def server_stop():
    """Stop the default server instance."""
    return await server_instance_stop("default")


@router.post("/server/restart")
async def server_restart():
    """Restart the default server instance."""
    return await server_instance_restart("default")
