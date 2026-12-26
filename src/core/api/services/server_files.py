"""Filesystem and configuration logic for Minecraft server management.

The server routes are kept thin: this module owns version directories, instance
metadata persisted in the config, jar downloads/switches, and OS file-manager
integration. Routes validate the HTTP contract and translate the returned
dictionaries into their Pydantic response models.

All functions raise ``fastapi.HTTPException`` for request-level failures
(unknown instance, unsupported version, upstream errors), mirroring the status
codes the REST API has always returned.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from ruamel.yaml.error import YAMLError

from core.api.services import ApiService
from core.api.services.datapack import sync_datapack
from core.paths import get_root_dir, get_servers_dir, get_versions_dir
from core.server_jar import copy_version_jar_to_instances

log = logging.getLogger(__name__)

PAPER_API = "https://fill.papermc.io/v3/projects/paper"

# Version support classification (used by GUI badges and switch warnings).
# - < SUPPORTED_MIN_VERSION  -> broken (red)
# - SUPPORTED_MIN..SUPPORTED_MAX (inclusive) -> supported/verified (green)
# - > SUPPORTED_MAX_VERSION  -> untested future version (yellow)
SUPPORTED_MIN_VERSION = "1.21"
SUPPORTED_MAX_VERSION = "26.4.1"


def _version_tuple(version: str) -> tuple[int, ...]:
    """Parse a dotted version string into an integer tuple for comparison.

    Non-numeric segments are ignored defensively so unexpected labels do not
    crash classification.
    """
    parts: list[int] = []
    for raw in version.split("."):
        digits = "".join(ch for ch in raw if ch.isdigit())
        if digits:
            parts.append(int(digits))
    return tuple(parts) or (0,)


def classify_server_version(name: str) -> str:
    """Classify a Minecraft/Paper version name for the server manager UI.

    Returns one of ``supported``, ``untested``, or ``broken``.
    """
    vt = _version_tuple(name)
    if vt < _version_tuple(SUPPORTED_MIN_VERSION):
        return "broken"
    if vt > _version_tuple(SUPPORTED_MAX_VERSION):
        return "untested"
    return "supported"


_MIN_SUPPORTED_MAJOR = 1
_MIN_SUPPORTED_MINOR = 13

INSTANCE_CONFIG_KEY = "instances"

DEFAULT_INSTANCES: dict[str, dict[str, Any]] = {
    "default": {
        "name": "Default Server",
        "version": "26.3",
        "port": 25565,
        "enabled": True,
        "auto_start": True,
        "java_args": "",
    }
}


# ── Version helpers ──────────────────────────────────────────────────


def flatten_versions(nested: dict) -> list[str]:
    """Flatten the nested PaperMC version listing into version strings.

    Only list values are considered; unexpected shapes are ignored so a
    malformed upstream response still yields the versions that could be read."""
    result = []
    for versions in nested.values():
        if isinstance(versions, list):
            result.extend(versions)
    return result


def semver_sort_key(v: str) -> tuple[int, ...]:
    """Build a numeric sort key for dotted version strings.

    Non-numeric components (for example a pre-release suffix) sort as ``0``."""
    return tuple(int(p) if p.isdigit() else 0 for p in v.split("."))


def is_stable_version(version: str) -> bool:
    """Return whether *version* is stable (contains no pre-release suffix)."""
    return "-" not in version


def is_supported_version(version: str) -> bool:
    """Return whether *version* is stable and meets the minimum supported release.

    PaperMC builds for versions below ``_MIN_SUPPORTED_MAJOR._MIN_SUPPORTED_MINOR``
    are rejected because the bundled plugins and datapack do not support them."""
    if not is_stable_version(version):
        return False
    parts = version.split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 0
    except (ValueError, IndexError):
        return False
    return major > _MIN_SUPPORTED_MAJOR or (
        major == _MIN_SUPPORTED_MAJOR and minor >= _MIN_SUPPORTED_MINOR
    )


# ── Paths ────────────────────────────────────────────────────────────

_service: ApiService | None = None


def get_service() -> ApiService:
    """Return the process-wide :class:`ApiService` used by server logic."""
    global _service
    if _service is None:
        _service = ApiService()
    return _service


def get_versions_dir_path() -> Path:
    """Return the directory that holds downloaded server jars.

    The directory is not created here; use :func:`ensure_versions_dir` when
    writing."""
    return get_versions_dir()


def get_instance_dir(instance_id: str) -> Path:
    """Return the resolved data directory of a server instance.

    The caller is responsible for validating *instance_id* before using the
    result for filesystem operations."""
    return (get_servers_dir() / instance_id).resolve()


def instance_has_jar(instance_id: str) -> bool:
    """Whether the instance directory actually contains a runnable server.jar."""
    return (get_instance_dir(instance_id) / "server.jar").is_file()


def ensure_versions_dir() -> Path:
    """Create the versions directory if needed and return it."""
    d = get_versions_dir_path()
    d.mkdir(parents=True, exist_ok=True)
    return d


def ensure_instance_dir(instance_id: str) -> Path:
    """Create the data directory for *instance_id* if needed and return it."""
    d = get_instance_dir(instance_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def resolve_version_jar(version: str) -> Path | None:
    """Return the path to server.jar for an installed *version*.

    Only checks the canonical template repository:
    versions/<version>/server.jar
    """
    jar = get_versions_dir_path() / version / "server.jar"
    return jar if jar.exists() else None


# ── Datapack / plugin sync ───────────────────────────────────────────


def sync_datapack_to_instance(instance_id: str) -> Path | None:
    """Copy the StreamingTool datapack from the central store to *instance_id*.

    Creates the instance's ``world/datapacks/`` directory if needed and copies
    the full datapack folder and zip from ``server/datapack/``.
    Returns the instance's datapack root path, or ``None`` on failure.
    """
    return sync_datapack(
        get_servers_dir() / instance_id, get_servers_dir() / "datapack"
    )


def sync_plugins_to_instance(instance_id: str) -> None:
    """Copy required MC server plugins (MinecraftServerAPI, DelayedTNT) to *instance_id*.

    Both plugins are essential for the TikTok-to-Minecraft bridge.  The JARs and
    default configs are copied from the central ``server/plugins_source/`` directory
    (like the datapack sync uses ``server/datapack/``).
    """
    src_root = get_servers_dir() / "plugins_source"
    if not src_root.exists():
        log.warning(
            "[PLUGINS] Plugin source not found at %s — nothing to sync", src_root
        )
        return

    plugins_dst = get_servers_dir() / instance_id / "plugins"
    plugins_dst.mkdir(parents=True, exist_ok=True)

    # (source_jar_name, config_dir_name, config_file_name)
    required_plugins: list[tuple[str, str, str]] = [
        ("MinecraftServerAPI-1.21.x.jar", "MinecraftServerAPI", "config.yml"),
        ("DelayedTNT.jar", "DelayedTNT", "config.yml"),
    ]

    for jar_name, cfg_dir, cfg_name in required_plugins:
        src_jar = src_root / jar_name
        dst_jar = plugins_dst / jar_name
        src_cfg = src_root / cfg_dir / cfg_name
        dst_cfg_dir = plugins_dst / cfg_dir
        dst_cfg = dst_cfg_dir / cfg_name

        try:
            if src_jar.exists() and not dst_jar.exists():
                shutil.copy2(src_jar, dst_jar)
                log.info("[PLUGINS] Copied %s to instance '%s'", jar_name, instance_id)
            if src_cfg.exists() and not dst_cfg.exists():
                dst_cfg_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_cfg, dst_cfg)
        except OSError as exc:
            log.warning(
                "[PLUGINS] Failed to sync %s to instance '%s': %s",
                jar_name,
                instance_id,
                exc,
            )


# ── Upstream / metadata ──────────────────────────────────────────────


def fetch_json(url: str, timeout: int = 30) -> dict | list:
    """Fetch *url* and decode its JSON body.

    Args:
        url: Absolute HTTP(S) URL to request.
        timeout: Timeout in seconds for the request.

    Returns:
        The decoded JSON value.

    Raises:
        HTTPException: With status 502 when the request fails or the body is not
            valid JSON."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "TikTok2Mc/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        log.warning("Failed to fetch %s: %s", url, e)
        raise HTTPException(status_code=502, detail=f"Upstream error: {e}")


def read_meta(version_dir: Path) -> dict[str, Any]:
    """Read the ``.meta.json`` sidecar of a downloaded version.

    Returns an empty dictionary when the file is missing or unreadable, so
    callers can always treat the result as metadata with optional keys."""
    meta_file = version_dir / ".meta.json"
    if meta_file.exists():
        try:
            return json.loads(meta_file.read_text("utf-8"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            return {}
    return {}


def write_meta(version_dir: Path, meta: dict[str, Any]) -> None:
    """Write the ``.meta.json`` sidecar for a downloaded version.

    Failures are logged and swallowed: metadata is informational and must not
    break an otherwise successful download."""
    meta_file = version_dir / ".meta.json"
    try:
        meta_file.write_text(json.dumps(meta), encoding="utf-8")
    except (OSError, TypeError) as e:
        log.warning("Failed to write meta for %s: %s", version_dir, e)


def list_installed_versions() -> list[dict[str, Any]]:
    """List downloaded server versions that contain a ``server.jar``.

    Hidden directories are ignored. Each entry contains the version name, the
    path relative to the project root, its type (``supported``, ``broken``,
    ``untested`` or ``custom``), and the jar size."""
    versions_dir = get_versions_dir_path()
    versions = []

    def _resolve_type(name: str, meta: dict) -> str:
        """Classify a downloaded version for the UI.

        Returns ``custom``, ``supported``, ``untested`` or ``broken``.
        """
        if meta.get("origin") == "custom":
            return "custom"
        return classify_server_version(name)

    if versions_dir.exists():
        for subdir in sorted(versions_dir.iterdir()):
            if subdir.is_dir() and subdir.name.startswith(".") is False:
                jar = subdir / "server.jar"
                if jar.exists():
                    meta = read_meta(subdir)
                    versions.append(
                        {
                            "version": subdir.name,
                            "path": str(subdir.relative_to(get_root_dir())),
                            "type": _resolve_type(subdir.name, meta),
                            "hasJar": True,
                            "size": jar.stat().st_size,
                        }
                    )

    return versions


def get_active_version() -> str | None:
    """Return the configured ``mc_version`` or ``None`` if it cannot be read."""
    try:
        return get_service().read_config().get("mc_version")
    except Exception:  # noqa: BLE001 - best-effort; caller falls back to None
        return None


def instance_process_name(instance_id: str) -> str:
    """Return the supervisor process name for an instance.

    The default instance uses the historical name ``Minecraft Server``, while
    additional instances are suffixed with their id."""
    if instance_id == "default":
        return "Minecraft Server"
    return f"Minecraft Server:{instance_id}"


def get_server_status(instance_id: str = "default") -> str:
    """Return the supervisor state of an instance, or ``stopped`` when unknown.

    Status reporting is best effort: a missing supervisor or an unexpected
    lookup error must not fail the surrounding API request."""
    try:
        from core.lifecycle import get_supervisor

        supervisor = get_supervisor()
        proc = supervisor.get(instance_process_name(instance_id))
        if proc is None:
            return "stopped"
        return proc.state.value
    except Exception:  # noqa: BLE001 - status reporting is best-effort
        return "stopped"


# ── Instance configuration ───────────────────────────────────────────


def load_instances(svc: ApiService | None = None) -> dict[str, dict[str, Any]]:
    """Load the configured server instances.

    Falls back to a copy of :data:`DEFAULT_INSTANCES` when the config section is
    missing, empty or not a mapping, and when the config cannot be read at all.
    A copy is returned so callers cannot mutate the module-level default."""
    if svc is None:
        svc = ApiService()
    try:
        cfg = svc.read_config()
        instances = cfg.get(INSTANCE_CONFIG_KEY, {})
        if not isinstance(instances, dict) or not instances:
            return dict(DEFAULT_INSTANCES)
        return instances
    except Exception:  # noqa: BLE001 - config read failures fall back to defaults
        return dict(DEFAULT_INSTANCES)


def save_instances(instances: dict[str, dict[str, Any]]) -> None:
    """Persist the complete instances mapping to the config.

    The whole ``instances`` section is replaced, not merged; a backup of the
    previous config is written first."""
    svc = ApiService()
    cfg = svc.read_config()
    cfg[INSTANCE_CONFIG_KEY] = instances
    svc.write_config(cfg, backup=True, replace_keys=[INSTANCE_CONFIG_KEY])


def get_instance(instance_id: str) -> dict[str, Any] | None:
    """Return the stored configuration of one instance, or ``None``."""
    return load_instances().get(instance_id)


def require_instance(instance_id: str) -> dict[str, Any]:
    """Return one configured instance or raise a 404 ``HTTPException``."""
    data = get_instance(instance_id)
    if data is None:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' not found"
        )
    return data


def instance_summary(instance_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Build the API representation of one instance with its live status."""
    return {
        "id": instance_id,
        "name": data.get("name", instance_id),
        "version": data.get("version", "26.3"),
        "port": data.get("port", 25565),
        "enabled": data.get("enabled", True),
        "auto_start": data.get("auto_start", False),
        "java_args": data.get("java_args", ""),
        "status": get_server_status(instance_id),
        "hasJar": instance_has_jar(instance_id),
    }


def new_instance_id(name: str, existing: dict) -> str:
    """Derive a filesystem-friendly instance id that is not already used.

    Names are lowercased, spaces and underscores become hyphens, other special
    characters are dropped, and a numeric suffix is appended on collisions."""
    base = name.lower().replace(" ", "-").replace("_", "-")
    base = "".join(c for c in base if c.isalnum() or c == "-")
    if not base:
        base = "server"
    candidate = base
    n = 1
    while candidate in existing:
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def set_server_property(file_path: Path, key: str, value: str) -> None:
    """Set or append a property in a properties file."""
    try:
        if not file_path.exists():
            file_path.write_text("", encoding="utf-8")
        lines = file_path.read_text("utf-8").splitlines()
        found = False
        for i, line in enumerate(lines):
            if line.startswith(f"{key}="):
                lines[i] = f"{key}={value}"
                found = True
                break
        if not found:
            lines.append(f"{key}={value}")
        file_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError as e:
        log.warning("Failed to set property %s: %s", key, e)


# ── File manager integration ─────────────────────────────────────────

_LINUX_FILE_MANAGERS = [
    "nautilus",
    "dolphin",
    "thunar",
    "nemo",
    "pcmanfm",
    "caja",
    "konqueror",
]


async def open_with_check(cmd: list[str]) -> bool:
    """Run an opener command and report whether it actually succeeded.

    ``xdg-open``/``open`` often fail silently (headless, missing file
    manager), so we wait for the exit code instead of assuming success.
    A hung opener is killed after 10 seconds and reported as failure.
    """
    try:
        result = await asyncio.to_thread(
            subprocess.run,
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=10,
        )
        return result.returncode == 0
    except FileNotFoundError:
        log.warning("Opener not found: %s", cmd[0])
        return False
    except subprocess.TimeoutExpired:
        log.warning("Opener timed out after 10s: %s", cmd[0])
        return False


async def open_folder_linux(target: Path) -> tuple[bool, str]:
    """Open *target* in a Linux file manager, trying several fallbacks.

    Returns ``(success, hint)`` where *hint* is a short reason when it could
    not be opened. ``xdg-open`` is preferred (uses the default file manager);
    if it fails we fall back to known file-manager binaries so the window
    actually opens instead of silently doing nothing.
    """
    xdg = shutil.which("xdg-open")
    if xdg and await open_with_check([xdg, str(target)]):
        return True, ""
    # xdg-open failed — fall through to direct file-manager binaries.
    for fm in _LINUX_FILE_MANAGERS:
        fm_path = shutil.which(fm)
        if not fm_path:
            continue
        if await open_with_check([fm_path, str(target)]):
            return True, ""
    if xdg:
        return False, "No file manager could be started (xdg-open failed)."
    return False, "No file manager (xdg-utils) is installed."


# ── Read / CRUD operations ───────────────────────────────────────────


def list_servers_payload() -> dict[str, Any]:
    """Return installed versions, instance summaries and the active version."""
    installed = list_installed_versions()

    try:
        current_version = get_service().read_config().get("mc_version", "26.3")
    except Exception as exc:  # noqa: BLE001 - config unreadable, fall back to default version
        log.warning("Config unreadable (%s) — reporting default mc_version", exc)
        current_version = "26.3"

    instances = [
        instance_summary(inst_id, data) for inst_id, data in load_instances().items()
    ]
    return {
        "instances": instances,
        "installed": installed,
        "supported_versions": sorted(
            v["version"] for v in installed if v.get("type") == "supported"
        ),
        "supported_min_version": SUPPORTED_MIN_VERSION,
        "supported_max_version": SUPPORTED_MAX_VERSION,
        "current_version": current_version,
    }


def create_instance_payload(
    name: str, version: str, port: int, java_args: str
) -> dict[str, Any]:
    """Create a server instance directory and persist its configuration.

    Raises ``HTTPException`` (409 duplicate name/port, 400 missing version,
    500 copy failure)."""
    log.info(
        "CREATE_INSTANCE request: name='%s' version='%s' port=%d java_args='%s'",
        name,
        version,
        port,
        java_args,
    )
    instances = load_instances()

    existing_names = {
        data.get("name", "").strip().lower() for data in instances.values()
    }
    if name.strip().lower() in existing_names:
        raise HTTPException(
            status_code=409,
            detail=f"A server instance named '{name}' already exists.",
        )

    existing_ports = {data.get("port", 25565) for data in instances.values()}
    if port in existing_ports:
        conflicting = [
            iid for iid, data in instances.items() if data.get("port", 25565) == port
        ]
        raise HTTPException(
            status_code=409,
            detail=f"Port {port} is already in use by instance(s): {', '.join(conflicting)}.",
        )

    version = version.strip()
    if not version:
        raise HTTPException(status_code=400, detail="Version is required.")

    source_jar = resolve_version_jar(version)
    if source_jar is None:
        log.warning(
            "Version '%s' not found. Checked: %s",
            version,
            get_versions_dir_path() / version / "server.jar",
        )
        raise HTTPException(
            status_code=400,
            detail=f"Version '{version}' is not installed. Download it first.",
        )

    inst_id = new_instance_id(name, instances)

    instance_dir = ensure_instance_dir(inst_id)
    target_jar = instance_dir / "server.jar"
    try:
        shutil.copy2(source_jar, target_jar)
        log.info("Copied %s -> %s for instance '%s'", source_jar, target_jar, inst_id)
    except OSError as e:
        log.exception("Failed to copy server.jar for instance '%s'", inst_id)
        raise HTTPException(status_code=500, detail=f"Failed to copy server.jar: {e}")

    props_file = instance_dir / "server.properties"
    try:
        set_server_property(props_file, "server-port", str(port))
        set_server_property(props_file, "enable-rcon", "true")
    except OSError as e:
        log.warning(
            "Failed to write server.properties for instance '%s': %s", inst_id, e
        )

    eula_file = instance_dir / "eula.txt"
    try:
        eula_file.write_text("eula=true\n", encoding="utf-8")
    except OSError as e:
        log.warning("Failed to write eula.txt for instance '%s': %s", inst_id, e)

    sync_datapack_to_instance(inst_id)
    sync_plugins_to_instance(inst_id)

    instances[inst_id] = {
        "name": name,
        "version": version,
        "port": port,
        "enabled": True,
        "auto_start": False,
        "java_args": java_args,
    }
    save_instances(instances)
    return {
        "status": "ok",
        "id": inst_id,
        "message": f"Server instance '{name}' created",
    }


def list_instances_payload() -> dict[str, Any]:
    """Return all configured instances with their live status."""
    return {
        "instances": [
            instance_summary(inst_id, data)
            for inst_id, data in load_instances().items()
        ]
    }


def get_instance_payload(instance_id: str) -> dict[str, Any]:
    """Return one configured instance with its live status (404 when unknown)."""
    return instance_summary(instance_id, require_instance(instance_id))


def update_instance_payload(
    instance_id: str, changes: dict[str, Any]
) -> dict[str, Any]:
    """Apply non-``None`` *changes* to an existing instance."""
    instances = load_instances()
    if instance_id not in instances:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' not found"
        )
    instances[instance_id].update(changes)
    save_instances(instances)
    return {"status": "ok", "message": f"Server instance '{instance_id}' updated"}


def delete_instance_payload(instance_id: str) -> dict[str, Any]:
    """Remove an instance from the config and delete its data directory.

    The default instance cannot be deleted; a directory-delete failure is
    logged but does not fail the request."""
    if instance_id == "default":
        raise HTTPException(
            status_code=400, detail="Cannot delete the default server instance"
        )
    instances = load_instances()
    if instance_id not in instances:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' not found"
        )

    del instances[instance_id]
    save_instances(instances)

    instance_dir = get_instance_dir(instance_id)
    if instance_dir.exists():
        try:
            shutil.rmtree(instance_dir)
            log.info("Deleted instance directory: %s", instance_dir)
        except OSError as e:
            log.warning("Failed to delete instance directory %s: %s", instance_dir, e)

    return {"status": "ok", "message": f"Server instance '{instance_id}' deleted"}


def instance_folder_path(instance_id: str) -> str:
    """Return the absolute folder of an instance (404 when unknown/missing)."""
    require_instance(instance_id)
    target_path = get_instance_dir(instance_id)
    if not target_path.exists():
        raise HTTPException(
            status_code=404, detail=f"Directory does not exist: {target_path}"
        )
    return str(target_path)


async def open_instance_folder_payload(instance_id: str) -> dict[str, Any]:
    """Open an instance folder in the OS file manager.

    Failure to open is reported in the response instead of raising, because
    the API may run without a desktop session."""
    require_instance(instance_id)
    target_path = get_instance_dir(instance_id)
    if not target_path.exists():
        raise HTTPException(
            status_code=404, detail=f"Directory does not exist: {target_path}"
        )

    opened = False
    error = ""
    system = platform.system()
    try:
        if system == "Windows":
            os.startfile(str(target_path))
            opened = True
        elif system == "Darwin":
            opened = await open_with_check(["open", str(target_path)])
            if not opened:
                error = "The 'open' command failed."
        else:
            opened, error = await open_folder_linux(target_path)
    except OSError as e:
        log.warning("Failed to open folder %s: %s", target_path, e)
        error = str(e)

    return {"path": str(target_path), "opened": opened, "error": error}


def set_instance_version_payload(instance_id: str, version: str) -> dict[str, Any]:
    """Record a version for an instance without changing its jar."""
    version = version.strip()
    if not version:
        raise HTTPException(status_code=400, detail="Version cannot be empty")
    instances = load_instances()
    if instance_id not in instances:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' not found"
        )
    instances[instance_id]["version"] = version
    save_instances(instances)
    return {
        "status": "ok",
        "version": version,
        "message": f"Instance '{instance_id}' version set to {version}",
    }


# ── Download / switch / upload / remove ──────────────────────────────


async def download_version_payload(version: str) -> dict[str, Any]:
    """Download a PaperMC server jar for *version*.

    The newest STABLE build is preferred over BETA and ALPHA. Downloads are
    retried three times; a partial jar is removed on failure. Successful
    downloads are copied into instances that use the version but lack a jar."""
    version = version.strip()
    if not version:
        raise HTTPException(status_code=400, detail="Version cannot be empty")
    if not is_supported_version(version):
        raise HTTPException(
            status_code=400,
            detail=f"Version '{version}' is not supported. Minimum supported version is {_MIN_SUPPORTED_MAJOR}.{_MIN_SUPPORTED_MINOR}+.",
        )

    versions_dir = ensure_versions_dir()
    target_dir = versions_dir / version
    target_jar = target_dir / "server.jar"

    if target_jar.exists():
        log.info("Version %s is already installed at %s", version, target_jar)
        return {
            "status": "already_installed",
            "version": version,
            "path": str(target_dir.relative_to(get_root_dir())),
            "message": f"Version '{version}' is already installed at {target_dir.name}",
        }

    try:
        builds = await asyncio.to_thread(
            fetch_json, f"{PAPER_API}/versions/{version}/builds"
        )
    except HTTPException:
        raise HTTPException(
            status_code=400,
            detail=f"Version '{version}' is not available on PaperMC",
        )

    if not isinstance(builds, list) or not builds:
        raise HTTPException(
            status_code=400, detail=f"No builds found for version '{version}'"
        )

    channel_priority = {"STABLE": 0, "BETA": 1, "ALPHA": 2}
    candidates = [
        b
        for b in builds
        if b.get("channel") in channel_priority
        and b.get("downloads", {}).get("server:default")
    ]
    if not candidates:
        raise HTTPException(
            status_code=400,
            detail=f"No successful builds found for version '{version}'",
        )

    candidates.sort(
        key=lambda b: (channel_priority.get(b.get("channel"), 99), -b.get("id", 0))
    )
    try:
        latest = candidates[0]
        build_num = latest["id"]
        download_url = latest["downloads"]["server:default"]["url"]
    except (KeyError, TypeError) as e:
        log.exception("Unexpected PaperMC API format for version %s", version)
        raise HTTPException(
            status_code=502,
            detail=f"Unexpected API response from PaperMC for version '{version}': {e}",
        )

    if not download_url:
        raise HTTPException(
            status_code=502,
            detail=f"PaperMC did not return a download URL for version '{version}' build {build_num}",
        )

    target_dir.mkdir(parents=True, exist_ok=True)

    download_exc = None
    for attempt in range(3):
        try:
            log.info(
                "Downloading PaperMC %s build %s -> %s (attempt %d/3)",
                version,
                build_num,
                target_jar,
                attempt + 1,
            )
            req = urllib.request.Request(
                download_url, headers={"User-Agent": "TikTok2Mc/1.0"}
            )
            resp = await asyncio.to_thread(urllib.request.urlopen, req, timeout=120)
            try:
                with target_jar.open("wb") as f:
                    shutil.copyfileobj(resp, f)
            finally:
                resp.close()
            size = target_jar.stat().st_size
            if size == 0:
                target_jar.unlink()
                raise ValueError("Downloaded file is empty")
            log.info("Download complete: %s (%s bytes)", target_jar, size)
            download_exc = None
            break
        except urllib.error.HTTPError as e:
            download_exc = f"PaperMC server returned HTTP {e.code} for build {build_num}: {e.reason}"
            log.warning("Download attempt %d/3 failed: %s", attempt + 1, download_exc)
            await asyncio.sleep(1)
        except urllib.error.URLError as e:
            download_exc = f"Network error downloading build {build_num}: {e.reason}"
            log.warning("Download attempt %d/3 failed: %s", attempt + 1, download_exc)
            await asyncio.sleep(1)
        except Exception as e:  # any download failure is retried, then surfaced
            download_exc = f"Unexpected error downloading build {build_num}: {e}"
            log.exception("Download attempt %d/3 failed", attempt + 1)
            await asyncio.sleep(1)

    if download_exc:
        if target_jar.exists():
            try:
                target_jar.unlink()
            except OSError:
                pass
        raise HTTPException(status_code=500, detail=download_exc)

    try:
        copied = copy_version_jar_to_instances(version)
        if copied:
            log.info("Copied %s server.jar into %d instance(s)", version, copied)
    except OSError as exc:
        log.warning("Failed to auto-copy %s into instances: %s", version, exc)

    try:
        target_dir.joinpath("server.jar.part").unlink(missing_ok=True)
    except OSError:
        pass

    return {
        "status": "ok",
        "version": version,
        "path": str(target_dir.relative_to(get_root_dir())),
        "message": f"Downloaded PaperMC {version} build {build_num} to {target_jar.name}",
    }


async def switch_version_payload(version: str) -> dict[str, Any]:
    """Activate a downloaded version for the default instance.

    The previous jar is backed up under its version directory, ``mc_version``
    is updated, and a running default server is restarted to apply the change."""
    version = version.strip()
    if not version:
        raise HTTPException(status_code=400, detail="Version cannot be empty")
    if not is_supported_version(version):
        raise HTTPException(
            status_code=400,
            detail=f"Version '{version}' is not supported. Minimum supported version is {_MIN_SUPPORTED_MAJOR}.{_MIN_SUPPORTED_MINOR}+.",
        )

    source_jar = resolve_version_jar(version)
    if source_jar is None:
        raise HTTPException(
            status_code=404,
            detail=f"Version '{version}' is not installed. Download it first.",
        )

    default_instance_dir = get_instance_dir("default")
    target_jar = default_instance_dir / "server.jar"
    default_instance_dir.mkdir(parents=True, exist_ok=True)

    svc = get_service()
    try:
        current_version = svc.read_config().get("mc_version", "")
    except Exception:  # noqa: BLE001 - best-effort; defaults to no backup
        current_version = ""

    if target_jar.exists() and current_version and current_version != version:
        backup_dir = get_versions_dir_path() / current_version
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_jar = backup_dir / "server.jar"
        if not backup_jar.exists():
            try:
                shutil.copy2(target_jar, backup_jar)
                log.info("Backed up existing jar to %s", backup_jar)
            except OSError as e:
                log.warning("Could not backup existing jar: %s", e)

    if source_jar.resolve() != target_jar.resolve():
        try:
            shutil.copy2(source_jar, target_jar)
            log.info("Switched active server.jar to %s", target_jar)
        except OSError as e:
            log.exception("Failed to copy jar")
            raise HTTPException(
                status_code=500, detail=f"Failed to activate version: {e}"
            )
    else:
        log.info("Version %s is already active at %s", version, target_jar)

    try:
        cfg = svc.read_config()
        cfg["mc_version"] = version
        svc.write_config(cfg, backup=True)
    except (OSError, ValueError, YAMLError) as e:
        log.exception("Failed to update config")
        raise HTTPException(
            status_code=500, detail=f"Version switched but config update failed: {e}"
        )

    restart_initiated = False
    try:
        from core.lifecycle import ProcessState, get_supervisor

        supervisor = get_supervisor()
        proc = supervisor.get("Minecraft Server")
        if proc is not None and proc.state == ProcessState.RUNNING:
            log.info("Version switched to %s — restarting Minecraft Server", version)
            await supervisor.stop("Minecraft Server")
            await supervisor.start("Minecraft Server")
            restart_initiated = True
    except Exception as e:  # noqa: BLE001 - switch succeeds even if restart fails
        log.warning("Failed to auto-restart server after version switch: %s", e)

    msg = f"Switched to {version}."
    if restart_initiated:
        msg += " Server restarted to apply changes."
    else:
        vtype = classify_server_version(version)
        if vtype == "broken":
            msg += (
                " WARNING: This version is below the supported range and may not work."
            )
        elif vtype == "untested":
            msg += " WARNING: This version is untested."
    return {"status": "ok", "version": version, "message": msg}


def validate_custom_version_name(name: str, filename: str | None) -> str:
    """Sanitize an uploaded jar's version name, rejecting path traversal.

    ``..`` survives the character filter and would escape the versions
    directory, so it is rejected explicitly."""
    if not filename or not filename.endswith(".jar"):
        raise HTTPException(status_code=400, detail="Only .jar files are accepted")

    version_name = name.strip() or filename.replace(".jar", "")
    if not version_name:
        raise HTTPException(status_code=400, detail="Version name is required")

    version_name = "".join(c for c in version_name if c.isalnum() or c in "._-").strip()
    if not version_name or ".." in version_name:
        raise HTTPException(status_code=400, detail="Invalid version name")
    return version_name


def remove_version_payload(version: str) -> dict[str, Any]:
    """Delete a downloaded version directory (checked against traversal)."""
    version = version.strip()
    if not is_supported_version(version):
        raise HTTPException(
            status_code=400,
            detail=f"Version '{version}' is not a valid supported version",
        )

    versions_dir = get_versions_dir_path().resolve()
    target_dir = (versions_dir / version).resolve()
    if target_dir != versions_dir and versions_dir not in target_dir.parents:
        raise HTTPException(status_code=400, detail="Invalid version path")

    if not target_dir.exists() or not target_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Version '{version}' not found")

    try:
        shutil.rmtree(target_dir)
        log.info("Removed version directory: %s", target_dir)
    except OSError as e:
        log.exception("Failed to remove version")
        raise HTTPException(status_code=500, detail=f"Failed to remove version: {e}")

    return {
        "status": "ok",
        "version": version,
        "message": f"Version '{version}' removed",
    }
