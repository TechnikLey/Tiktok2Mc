#!/usr/bin/env python3
"""Standalone Minecraft server launcher for development and single-instance runs."""

import argparse
import os
import signal
import subprocess
import sys
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError

from core.api.services.datapack import sync_datapack, wait_for_datapack
from core.crash_manager import get_crash_manager
from core.error_codes import MC_0002, MC_0003
from core.health_monitor import HealthState, get_health_monitor
from core.java_utils import MIN_JAVA_VERSION, ensure_java
from core.logger import (
    handle_unhandled_exception,
    initialize_logging,
    install_global_exception_hook,
    start_heartbeat,
)
from core.paths import get_root_dir
from core.server_jar import ServerJarError, ensure_instance_jar
from core.yaml_utils import load_yaml

log = initialize_logging(__name__)
install_global_exception_hook("server")

# ==================================================
# server.py - Minecraft server launcher
# ==================================================
# Configures and starts a Minecraft server with the
# bundled Java runtime. Manages RCON, server.properties,
# EULA acceptance, and the MinecraftServerAPI plugin.
# ==================================================


def _is_interactive() -> bool:
    """Return whether both stdin and stdout are attached to a terminal."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _as_mapping(value: object) -> dict:
    """Return *value* when it is a mapping, otherwise an empty dict.

    Config files are user-editable, so a section that should be a mapping may
    contain a scalar or a list. Treat those as absent instead of crashing the
    launcher with ``AttributeError``.
    """
    return value if isinstance(value, dict) else {}


def _parse_port(value: object) -> int | None:
    """Return *value* as a valid TCP port, or ``None`` when it is unusable."""
    try:
        port = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return port if 1 <= port <= 65535 else None


def _port(value: object, default: int, label: str) -> int:
    """Coerce *value* to a valid TCP port, falling back to *default*.

    Args:
        value: Raw port value from the environment or config (may be empty,
            ``None`` or a non-numeric string).
        default: Port used when *value* cannot be parsed or is out of range.
        label: Human-readable name used in the warning message.

    Returns:
        The parsed port in the range 1-65535, or *default*.
    """
    port = _parse_port(value)
    if port is None:
        log.warning("Invalid %s %r — using default %d.", label, value, default)
        return default
    return port


def _wait_or_skip(prompt: str = "Press Enter to continue..."):
    """Wait for Enter only in interactive sessions, ignoring EOF and interrupts.

    Args:
        prompt: Prompt shown before waiting."""

    if _is_interactive():
        try:
            input(prompt)
        except (EOFError, KeyboardInterrupt):
            pass


# === Parse arguments (instance-based only) ===
_parser = argparse.ArgumentParser(add_help=False)
_parser.add_argument(
    "--instance-dir",
    type=str,
    default=None,
    help="Path to the server instance directory",
)
_parser.add_argument("--port", type=str, default=None, help="Override the server port")
_args, _ = _parser.parse_known_args()

ROOT_DIR = get_root_dir()
CONFIG_FILE = (ROOT_DIR / "config" / "config.yaml").resolve()

if _args.instance_dir:
    INSTANCE_DIR = Path(_args.instance_dir).resolve()
else:
    INSTANCE_DIR = (ROOT_DIR / "server" / "default").resolve()
INSTANCE_DIR.mkdir(parents=True, exist_ok=True)

SERVER_PROPERTIES = (INSTANCE_DIR / "server.properties").resolve()
IGNORE_RCON_FILE = (ROOT_DIR / "config" / ".ignore_rcon_warning").resolve()
PLUGINS_DIR = (INSTANCE_DIR / "plugins").resolve()
CONFIGSERVERAPI_FILE = (PLUGINS_DIR / "MinecraftServerAPI" / "config.yml").resolve()

# === Determine server.jar path (instance-based ONLY) ===
# NO version-based paths. NO legacy paths. NO fallback paths.
SERVER_JAR = (INSTANCE_DIR / "server.jar").resolve()

# If the jar is missing, try to obtain it automatically: download the version
# configured in config.yaml (default 26.3) and place it in the instance
# directory. This covers fresh installs/instances where the user never
# manually dropped a jar into the folder.
if not SERVER_JAR.exists():
    log.warning(
        "server.jar not found at %s — attempting automatic download.", SERVER_JAR
    )
    try:
        cfg_probe = load_yaml(CONFIG_FILE) if CONFIG_FILE.exists() else {}
        want_version = str(cfg_probe.get("mc_version", "26.3"))
        from core.server_jar import ServerJarError, ensure_instance_jar

        SERVER_JAR = ensure_instance_jar(INSTANCE_DIR.name, want_version)
        log.info(
            "Automatically downloaded server.jar (%s) into the instance directory.",
            want_version,
        )
    except (ServerJarError, OSError, ValueError) as e:
        log.error("server.jar not found at %s", SERVER_JAR)
        log.error(
            "Place a valid Minecraft server.jar in the instance directory and restart."
        )
        log.error("Automatic download failed: %s", e)
        _wait_or_skip()
        sys.exit(1)

log.info("Using instance jar: %s", SERVER_JAR)

# === Java detection ===
# Try to find a usable runtime and, as a last resort for CLI use, attempt an
# automatic installation. In the GUI flow the API already ran this check
# before spawning this process, so we usually only get here when Java exists.
JAVA_STATUS = ensure_java(ROOT_DIR, CONFIG_FILE)
if JAVA_STATUS.ok:
    JAVA_EXE = Path(JAVA_STATUS.path)
    if JAVA_STATUS.source == "config":
        log.info("Using custom Java path from config: %s", JAVA_STATUS.path)
    elif JAVA_STATUS.source == "bundled":
        log.info("Using bundled Java runtime: %s", JAVA_STATUS.path)
    else:
        log.info("Using system Java: %s", JAVA_STATUS.path)
else:
    log.error("No Java runtime available. Cannot start Minecraft server.")
    log.error("Reason: %s", JAVA_STATUS.reason)
    log.error("server.jar path: %s", SERVER_JAR)
    if not JAVA_STATUS.auto_installable:
        log.info("Please install Java %d or newer manually:", MIN_JAVA_VERSION)
        for hint in JAVA_STATUS.hints:
            log.info("  %s", hint)
    crash_mgr = get_crash_manager()
    crash_mgr.report_error(MC_0002, detail=JAVA_STATUS.reason)
    _wait_or_skip()
    sys.exit(1)

# === MinecraftServerAPI config — create default if missing ===
if not CONFIGSERVERAPI_FILE.exists():
    log.info(
        "MinecraftServerAPI config not found at %s — creating default.",
        CONFIGSERVERAPI_FILE,
    )
    CONFIGSERVERAPI_FILE.parent.mkdir(parents=True, exist_ok=True)
    yaml_obj = YAML(typ="rt")
    yaml_obj.preserve_quotes = True
    yaml_obj.indent(mapping=2, sequence=4, offset=2)
    yaml_obj.width = 120
    default_cfg = CommentedMap()
    default_cfg["port"] = 29187
    default_cfg["webhooks"] = {"urls": ["http://127.0.0.1:29188"]}
    try:
        with CONFIGSERVERAPI_FILE.open("w", encoding="utf-8") as f:
            yaml_obj.dump(default_cfg, f)
        log.info("Default MinecraftServerAPI config created.")
    except OSError as e:
        log.warning("Failed to write default config: %s", e)

# === Load configuration ===
Xms = "1G"
Xmx = "1G"
MC_PORT = 25565
WEBSERVERPORT = 29188
APIPORT = 29187
SERVER_HOST = "127.0.0.1"
MC_VERSION = "26.3"
cfg: dict = {}

try:
    if CONFIG_FILE.exists():
        cfg = _as_mapping(load_yaml(CONFIG_FILE))
        java_cfg = _as_mapping(cfg.get("java"))
        api_cfg = _as_mapping(cfg.get("minecraft_server_api"))
        Xms = java_cfg.get("xms", "1G")
        Xmx = java_cfg.get("xmx", "1G")
        MC_PORT = _port(
            os.environ.get("RESOLVED_PORT_MC_GAME_PORT", java_cfg.get("port", 25565)),
            25565,
            "MC game port",
        )
        WEBSERVERPORT = _port(
            os.environ.get(
                "RESOLVED_PORT_WEBHOOK_PORT",
                api_cfg.get("web_server_port", 29188),
            ),
            29188,
            "webhook port",
        )
        APIPORT = _port(
            os.environ.get(
                "RESOLVED_PORT_MCSERVER_API_PORT", api_cfg.get("api_port", 29187)
            ),
            29187,
            "MinecraftServerAPI port",
        )
        SERVER_HOST = cfg.get("server_host", "127.0.0.1")
        MC_VERSION = cfg.get("mc_version", "26.3")
    else:
        log.warning("Config not found at %s — using defaults.", CONFIG_FILE)
except (OSError, TypeError, ValueError, YAMLError) as e:
    log.warning("Failed to load config: %s — using defaults.", e)

# === Port override from CLI ===
if _args.port:
    cli_port = _parse_port(_args.port)
    if cli_port is None:
        log.warning("Invalid --port value '%s' — using config default.", _args.port)
    else:
        MC_PORT = cli_port
        log.info("Port overridden by CLI: %d", MC_PORT)

# === Ensure MinecraftServerAPI config is in sync ===
if CONFIGSERVERAPI_FILE.exists():
    yaml_obj = YAML(typ="rt")
    yaml_obj.preserve_quotes = True
    yaml_obj.indent(mapping=2, sequence=4, offset=2)
    yaml_obj.width = 120
    try:
        with CONFIGSERVERAPI_FILE.open("r", encoding="utf-8") as f:
            loaded_api = yaml_obj.load(f)
        cfg_api = _as_mapping(loaded_api)
    except (OSError, TypeError, ValueError, YAMLError) as e:
        log.warning(
            "Failed to load MinecraftServerAPI config: %s — rewriting defaults.", e
        )
        cfg_api = CommentedMap()

    webhook = _as_mapping(cfg_api.get("webhooks"))
    cfg_api["webhooks"] = webhook
    webhook.setdefault("urls", [f"http://127.0.0.1:{WEBSERVERPORT}"])

    if APIPORT != cfg_api.get("port", 29187):
        cfg_api["port"] = APIPORT

    try:
        with CONFIGSERVERAPI_FILE.open("w", encoding="utf-8") as f:
            yaml_obj.dump(cfg_api, f)
    except OSError as e:
        log.warning("Failed to write MinecraftServerAPI config: %s", e)

# === RCON settings ===
RCON = _as_mapping(cfg.get("rcon"))
RCON_ENABLED = RCON.get("enabled", False)
RCON_PASSWORD = RCON.get("password", "")
RCON_PORT = RCON.get("port", 25575)

# === RCON disabled warning (only in interactive mode) ===
if not RCON_ENABLED and not IGNORE_RCON_FILE.exists() and _is_interactive():
    log.info("\nWARNING: RCON is disabled!")
    log.info("Some features may not work correctly without RCON.")
    log.info(
        "It is recommended to enable RCON in the config file unless you know exactly what you are doing.\n"
    )
    log.info("Type one of the following options and press ENTER:")
    log.info("  continue  - Start the server anyway")
    log.info("  ignore    - Do not show this warning again")
    log.info("  break     - Abort startup\n")
    while True:
        try:
            choice = input("Your choice: ").strip().lower()
            if choice == "continue":
                break
            elif choice == "ignore":
                try:
                    with IGNORE_RCON_FILE.open("w", encoding="utf-8") as f:
                        f.write("ignore RCON warning")
                    log.info("RCON warning will be ignored in the future.")
                except OSError as e:
                    log.warning("Could not write ignore file: %s", e)
                break
            elif choice == "break":
                log.info("Startup aborted by user.")
                sys.exit(0)
            else:
                log.info("Invalid input. Please type: continue, ignore, or break.")
        except (EOFError, KeyboardInterrupt):
            break
elif not RCON_ENABLED and not _is_interactive():
    log.info("RCON is disabled — continuing (non-interactive mode).")

# === Accept EULA ===
EULA_FILE = INSTANCE_DIR / "eula.txt"
if not EULA_FILE.exists():
    try:
        with EULA_FILE.open("w", encoding="utf-8") as f:
            f.write("eula=true\n")
        log.info("EULA accepted automatically.")
    except OSError as e:
        log.warning("Could not write eula.txt: %s", e)


# === Update server.properties ===
def set_server_property(file_path: Path, key, value):
    """Set or append a ``key=value`` line in a properties file.

    Existing lines are replaced; a missing file is created first. Write errors
    are logged and otherwise ignored.

    Args:
        file_path: Properties file to update.
        key: Property name.
        value: New property value."""

    try:
        if not file_path.exists():
            with file_path.open("w", encoding="utf-8") as f:
                f.write("")

        with file_path.open("r", encoding="utf-8") as f:
            lines = f.read().splitlines()

        found = False
        for i, line in enumerate(lines):
            if line.startswith(f"{key}="):
                lines[i] = f"{key}={value}"
                found = True
                break

        if not found:
            lines.append(f"{key}={value}")

        with file_path.open("w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    except OSError as e:
        log.warning("Failed to set server property %s: %s", key, e)


set_server_property(SERVER_PROPERTIES, "enable-rcon", str(RCON_ENABLED).lower())
set_server_property(SERVER_PROPERTIES, "rcon.password", RCON_PASSWORD)
set_server_property(SERVER_PROPERTIES, "rcon.port", RCON_PORT)
set_server_property(SERVER_PROPERTIES, "server-port", MC_PORT)

# === Empty RCON password warning ===
if RCON_ENABLED and not RCON_PASSWORD:
    log.warning(
        "RCON password is not set! Set one in config.yaml or use the setup wizard."
    )
    log.info(
        "Starting Minecraft server with RCON disabled until a password is configured."
    )
    set_server_property(SERVER_PROPERTIES, "enable-rcon", "false")

# === Sync StreamingTool datapack into the instance world ===
# Vanilla ``/`` actions in actions.mca run as ``function streamingtool:...``,
# so the generated datapack must be present in the world before the server
# boots. The bridge generates it into the staging area concurrently — wait
# briefly for a complete snapshot (see wait_for_datapack).
DP_SOURCE = (ROOT_DIR / "server" / "datapack").resolve()
if not wait_for_datapack(DP_SOURCE):
    log.warning(
        "[DATAPACK] Datapack was not ready within the wait window — "
        "vanilla actions may be unavailable"
    )
sync_datapack(INSTANCE_DIR, DP_SOURCE)

# === Start Minecraft server ===
log.info("\n--- Minecraft Server ---")
log.info("RAM:     %s -> %s", Xms, Xmx)
log.info("Java:    %s", JAVA_EXE)
log.info("Version: %s", MC_VERSION)
log.info("Path:    %s", INSTANCE_DIR)
log.info("Port:    %s", MC_PORT)
log.info("--------------------------\n")

heartbeat = start_heartbeat(log, interval=60.0)
crash_mgr = get_crash_manager()
health = get_health_monitor()
health.register("mc_server", HealthState.STARTING)
child: subprocess.Popen[bytes] | None = None
_shutdown_requested = False
_end_state = HealthState.STOPPED


def _stop_child(*_args: object) -> None:
    """Forward termination to the Java child so it doesn't outlive server.py."""
    global _shutdown_requested
    _shutdown_requested = True
    proc = child
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        pass


try:
    health.set_state("mc_server", HealthState.RUNNING)
    child = subprocess.Popen(
        [str(JAVA_EXE), f"-Xms{Xms}", f"-Xmx{Xmx}", "-jar", str(SERVER_JAR), "nogui"],
        cwd=str(INSTANCE_DIR),
    )

    # If the supervisor/OS terminates server.py, forward the signal to the
    # Minecraft Java process. Without this, SIGTERM kills only server.py and
    # leaves the Java server orphaned (still bound to the game port).
    previous_sigterm = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, _stop_child)
    if hasattr(signal, "SIGINT"):
        try:
            signal.signal(signal.SIGINT, _stop_child)
        except (OSError, ValueError):
            # SIGINT handlers can only be set from the main thread.
            pass

    try:
        returncode = child.wait()
    finally:
        # Restore SIGTERM handler to avoid leaking the closure.
        try:
            signal.signal(signal.SIGTERM, previous_sigterm)
        except (OSError, ValueError):
            pass

    if returncode != 0:
        if _shutdown_requested:
            log.info("Minecraft server stopped (exit code %s).", returncode)
            _end_state = HealthState.STOPPED
        else:
            log.warning("Minecraft server exited with code %s", returncode)
            crash_mgr.report_error(MC_0003, detail=f"Exit code: {returncode}")
            _end_state = HealthState.FAILED
            sys.exit(returncode)
except FileNotFoundError:
    log.error("Java executable not found: %s", JAVA_EXE)
    crash_mgr.report_error(MC_0002, detail=str(JAVA_EXE))
    _end_state = HealthState.FAILED
    _wait_or_skip()
    sys.exit(1)
except KeyboardInterrupt:
    log.info("\nServer was stopped manually.")
    _stop_child()
    if child is not None and child.poll() is None:
        try:
            child.wait(timeout=30)
        except subprocess.TimeoutExpired:
            try:
                child.kill()
            except OSError:
                pass
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
    _end_state = HealthState.STOPPED
except Exception as e:  # top-level boundary: report via crash manager and exit
    log.error("Failed to start Minecraft server: %s", e)
    _stop_child()
    crash_mgr.report_exception(MC_0003, exc=e, context_info={"detail": str(e)})
    handle_unhandled_exception("server")
    _end_state = HealthState.FAILED
    _wait_or_skip()
    sys.exit(1)
finally:
    # Last-resort: never leave the Java server orphaned.
    if child is not None and child.poll() is None:
        _stop_child()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                child.kill()
            except OSError:
                pass
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
    if _end_state == HealthState.FAILED:
        health.set_state("mc_server", HealthState.FAILED)
    else:
        health.move_to_stopped("mc_server")
    heartbeat.stop()

log.info("\nServer stopped.")
