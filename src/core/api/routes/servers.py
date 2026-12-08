"""REST endpoints for managing Minecraft server instances, files and settings."""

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
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from ruamel.yaml.error import YAMLError

from core.api.services import ApiService
from core.api.services.datapack import sync_datapack
from core.paths import get_root_dir, get_servers_dir, get_versions_dir
from core.server_jar import copy_version_jar_to_instances

log = logging.getLogger(__name__)

router = APIRouter(tags=["Servers"])

PAPER_API = "https://fill.papermc.io/v3/projects/paper"
SAFE_VERSIONS = {"1.21.11", "26.3"}

_MIN_SUPPORTED_MAJOR = 1
_MIN_SUPPORTED_MINOR = 13


def _flatten_versions(nested: dict) -> list[str]:
    """Flatten the nested PaperMC version listing into version strings.

    Only list values are considered; unexpected shapes are ignored so a
    malformed upstream response still yields the versions that could be read."""

    result = []
    for versions in nested.values():
        if isinstance(versions, list):
            result.extend(versions)
    return result


def _semver_sort_key(v: str) -> tuple[int, ...]:
    """Build a numeric sort key for dotted version strings.

    Non-numeric components (for example a pre-release suffix) sort as ``0``."""

    return tuple(int(p) if p.isdigit() else 0 for p in v.split("."))


def _is_stable_version(version: str) -> bool:
    """Return whether *version* is stable (contains no pre-release suffix)."""
    return "-" not in version


def _is_supported_version(version: str) -> bool:
    """Return whether *version* is stable and meets the minimum supported release.

    PaperMC builds for versions below ``_MIN_SUPPORTED_MAJOR._MIN_SUPPORTED_MINOR``
    are rejected because the bundled plugins and datapack do not support them."""

    if not _is_stable_version(version):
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


_service: ApiService | None = None


def _get_service() -> ApiService:
    """Return the process-wide :class:`ApiService` used by the server routes."""
    global _service
    if _service is None:
        _service = ApiService()
    return _service


def _get_versions_dir() -> Path:
    """Return the directory that holds downloaded server jars.

    The directory is not created here; use :func:`_ensure_versions_dir` when
    writing."""

    return get_versions_dir()


def _get_instance_dir(instance_id: str) -> Path:
    """Return the resolved data directory of a server instance.

    The caller is responsible for validating *instance_id* before using the
    result for filesystem operations."""

    return (get_servers_dir() / instance_id).resolve()


def _instance_has_jar(instance_id: str) -> bool:
    """Whether the instance directory actually contains a runnable server.jar."""
    return (_get_instance_dir(instance_id) / "server.jar").is_file()


def _ensure_versions_dir() -> Path:
    """Create the versions directory if needed and return it."""
    d = _get_versions_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ensure_instance_dir(instance_id: str) -> Path:
    """Create the data directory for *instance_id* if needed and return it."""
    d = _get_instance_dir(instance_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sync_datapack_to_instance(instance_id: str) -> Path | None:
    """Copy the StreamingTool datapack from the central store to *instance_id*.

    Creates the instance's ``world/datapacks/`` directory if needed and copies
    the full datapack folder and zip from ``server/datapack/``.
    Returns the instance's datapack root path, or ``None`` on failure.
    """
    return sync_datapack(
        get_servers_dir() / instance_id, get_servers_dir() / "datapack"
    )


def _sync_plugins_to_instance(instance_id: str) -> None:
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
    _REQUIRED_PLUGINS: list[tuple[str, str, str]] = [
        ("MinecraftServerAPI-1.21.x.jar", "MinecraftServerAPI", "config.yml"),
        ("DelayedTNT.jar", "DelayedTNT", "config.yml"),
    ]

    for jar_name, cfg_dir, cfg_name in _REQUIRED_PLUGINS:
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


def _resolve_version_jar(version: str) -> Path | None:
    """Return the path to server.jar for an installed *version*.

    Only checks the canonical template repository:
    versions/<version>/server.jar
    """
    versions_dir = _get_versions_dir()
    jar = versions_dir / version / "server.jar"
    if jar.exists():
        return jar
    return None


def _fetch_json(url: str, timeout: int = 30) -> dict | list:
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


def _read_meta(version_dir: Path) -> dict[str, Any]:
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


def _write_meta(version_dir: Path, meta: dict[str, Any]) -> None:
    """Write the ``.meta.json`` sidecar for a downloaded version.

    Failures are logged and swallowed: metadata is informational and must not
    break an otherwise successful download."""

    meta_file = version_dir / ".meta.json"
    try:
        meta_file.write_text(json.dumps(meta), encoding="utf-8")
    except (OSError, TypeError) as e:
        log.warning("Failed to write meta for %s: %s", version_dir, e)


def _list_installed_versions() -> list[dict[str, Any]]:
    """List downloaded server versions that contain a ``server.jar``.

    Hidden directories are ignored. Each entry contains the version name, the
    path relative to the project root, its type (``safe``, ``unsafe`` or
    ``custom``), and the jar size."""

    versions_dir = _get_versions_dir()
    versions = []

    def _resolve_type(name: str, meta: dict) -> str:
        """Classify a downloaded version as ``custom``, ``safe`` or ``unsafe``."""
        if meta.get("origin") == "custom":
            return "custom"
        return "safe" if name in SAFE_VERSIONS else "unsafe"

    # Scan version template directories: versions/<version>/server.jar
    if versions_dir.exists():
        for subdir in sorted(versions_dir.iterdir()):
            if subdir.is_dir() and subdir.name.startswith(".") is False:
                jar = subdir / "server.jar"
                if jar.exists():
                    meta = _read_meta(subdir)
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


def _get_active_version() -> str | None:
    """Return the configured ``mc_version`` or ``None`` if it cannot be read."""
    svc = _get_service()
    try:
        cfg = svc.read_config()
        return cfg.get("mc_version")
    except Exception:  # best-effort; caller falls back to None
        return None


def _get_server_status(instance_id: str = "default") -> str:
    """Return the supervisor state of an instance, or ``stopped`` when unknown.

    Status reporting is best effort: a missing supervisor or an unexpected
    lookup error must not fail the surrounding API request."""

    try:
        from core.lifecycle import get_supervisor

        supervisor = get_supervisor()
        proc_name = _instance_process_name(instance_id)
        proc = supervisor.get(proc_name)
        if proc is None:
            return "stopped"
        return proc.state.value
    except Exception:  # status reporting is best-effort
        return "stopped"


# ── Server Instance Model ───────────────────────────────────────────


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


def _load_instances(svc: ApiService | None = None) -> dict[str, dict[str, Any]]:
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
    except Exception:  # config read failures fall back to defaults
        return dict(DEFAULT_INSTANCES)


def _save_instances(instances: dict[str, dict[str, Any]]) -> None:
    """Persist the complete instances mapping to the config.

    The whole ``instances`` section is replaced, not merged; a backup of the
    previous config is written first."""

    svc = ApiService()
    cfg = svc.read_config()
    cfg[INSTANCE_CONFIG_KEY] = instances
    svc.write_config(cfg, backup=True, replace_keys=[INSTANCE_CONFIG_KEY])


def _get_instance(instance_id: str) -> dict[str, Any] | None:
    """Return the stored configuration of one instance, or ``None``."""
    instances = _load_instances()
    return instances.get(instance_id)


def _instance_process_name(instance_id: str) -> str:
    """Return the supervisor process name for an instance.

    The default instance uses the historical name ``Minecraft Server``, while
    additional instances are suffixed with their id."""

    if instance_id == "default":
        return "Minecraft Server"
    return f"Minecraft Server:{instance_id}"


# ── Models ──────────────────────────────────────────────────────────


class ServerVersionInfo(BaseModel):
    """Description of a downloaded server version available for instances."""

    version: str
    path: str
    type: str  # safe | unsafe | custom
    hasJar: bool
    size: int | None = None


class InstanceInfo(BaseModel):
    """Description of a configured server instance for the dashboard."""

    id: str
    name: str
    version: str
    port: int
    enabled: bool
    auto_start: bool
    java_args: str
    status: str
    path: str
    hasJar: bool


class ServersListResponse(BaseModel):
    """Combined response for the servers overview endpoint."""

    instances: list[InstanceInfo]
    installed: list[ServerVersionInfo]
    safe_versions: list[str]
    current_version: str


class DownloadRequest(BaseModel):
    """Request body selecting a PaperMC version to download."""

    version: str


class DownloadResponse(BaseModel):
    """Result of a version download request."""

    status: str
    version: str
    path: str
    message: str


class SwitchRequest(BaseModel):
    """Request body selecting the version to activate."""

    version: str


class SwitchResponse(BaseModel):
    """Result of switching the active server version."""

    status: str
    version: str
    message: str


class CustomJarResponse(BaseModel):
    """Result of uploading a custom server jar."""

    status: str
    version: str
    path: str
    message: str


class RemoveResponse(BaseModel):
    """Result of removing a downloaded version."""

    status: str
    version: str
    message: str


class CreateInstanceRequest(BaseModel):
    """Request body for creating a server instance."""

    name: str
    version: str = "26.3"
    port: int = 25565
    java_args: str = ""


class UpdateInstanceRequest(BaseModel):
    """Partial update for a server instance.

    Fields left as ``None`` are not modified."""

    name: str | None = None
    version: str | None = None
    port: int | None = None
    enabled: bool | None = None
    auto_start: bool | None = None
    java_args: str | None = None


# ── Endpoints ───────────────────────────────────────────────────────


@router.get("/servers", response_model=ServersListResponse)
async def list_servers():
    """Return installed versions, configured instances and the active version."""
    installed = _list_installed_versions()

    try:
        cfg = _get_service().read_config()
        current_version = cfg.get("mc_version", "26.3")
    except Exception as exc:  # config unreadable — fall back to default version
        log.warning("Config unreadable (%s) — reporting default mc_version", exc)
        current_version = "26.3"

    raw_instances = _load_instances()
    instances: list[InstanceInfo] = []
    for inst_id, inst_data in raw_instances.items():
        version = inst_data.get("version", "26.3")
        instances.append(
            InstanceInfo(
                id=inst_id,
                name=inst_data.get("name", inst_id),
                version=version,
                port=inst_data.get("port", 25565),
                enabled=inst_data.get("enabled", True),
                auto_start=inst_data.get("auto_start", False),
                java_args=inst_data.get("java_args", ""),
                status=_get_server_status(inst_id),
                path=str(_get_instance_dir(inst_id).relative_to(get_root_dir())),
                hasJar=_instance_has_jar(inst_id),
            )
        )

    return ServersListResponse(
        instances=instances,
        installed=[ServerVersionInfo(**v) for v in installed],
        safe_versions=sorted(SAFE_VERSIONS),
        current_version=current_version,
    )


# ── Instance CRUD ───────────────────────────────────────────────────


def _new_instance_id(name: str, existing: dict) -> str:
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


@router.post("/servers/instances")
async def create_instance(body: CreateInstanceRequest):
    """Create a server instance from a downloaded version.

    Rejects duplicate display names and ports (409) and versions that are not
    installed (400). The instance directory receives a copy of the version jar,
    a ``server.properties`` with the instance port and RCON enabled, an accepted
    EULA, and the default server's datapack and required plugins."""

    log.info(
        "CREATE_INSTANCE request: name='%s' version='%s' port=%d java_args='%s'",
        body.name,
        body.version,
        body.port,
        body.java_args,
    )
    instances = _load_instances()

    # Validate name uniqueness
    existing_names = {
        data.get("name", "").strip().lower() for data in instances.values()
    }
    if body.name.strip().lower() in existing_names:
        raise HTTPException(
            status_code=409,
            detail=f"A server instance named '{body.name}' already exists.",
        )

    # Validate port uniqueness
    existing_ports = {data.get("port", 25565) for data in instances.values()}
    if body.port in existing_ports:
        conflicting = [
            iid
            for iid, data in instances.items()
            if data.get("port", 25565) == body.port
        ]
        raise HTTPException(
            status_code=409,
            detail=f"Port {body.port} is already in use by instance(s): {', '.join(conflicting)}.",
        )

    # Validate version is installed
    version = body.version.strip()
    if not version:
        raise HTTPException(status_code=400, detail="Version is required.")

    source_jar = _resolve_version_jar(version)
    if source_jar is None:
        checked_path = str(_get_versions_dir() / version / "server.jar")
        log.warning(
            "Version '%s' not found. Checked: %s",
            version,
            checked_path,
        )
        raise HTTPException(
            status_code=400,
            detail=f"Version '{version}' is not installed. Download it first.",
        )

    inst_id = _new_instance_id(body.name, instances)

    # Create instance directory and copy server.jar
    instance_dir = _ensure_instance_dir(inst_id)
    target_jar = instance_dir / "server.jar"
    try:
        shutil.copy2(source_jar, target_jar)
        log.info("Copied %s -> %s for instance '%s'", source_jar, target_jar, inst_id)
    except OSError as e:
        log.exception("Failed to copy server.jar for instance '%s'", inst_id)
        raise HTTPException(status_code=500, detail=f"Failed to copy server.jar: {e}")

    # Write server.properties with instance port
    props_file = instance_dir / "server.properties"
    try:
        _set_server_property(props_file, "server-port", str(body.port))
        _set_server_property(props_file, "enable-rcon", "true")
    except OSError as e:
        log.warning(
            "Failed to write server.properties for instance '%s': %s", inst_id, e
        )

    # Accept EULA
    eula_file = instance_dir / "eula.txt"
    try:
        eula_file.write_text("eula=true\n", encoding="utf-8")
    except OSError as e:
        log.warning("Failed to write eula.txt for instance '%s': %s", inst_id, e)

    # Sync datapack from default server to the new instance
    _sync_datapack_to_instance(inst_id)

    # Copy required MC server plugins (MinecraftServerAPI, DelayedTNT)
    _sync_plugins_to_instance(inst_id)

    instances[inst_id] = {
        "name": body.name,
        "version": version,
        "port": body.port,
        "enabled": True,
        "auto_start": False,
        "java_args": body.java_args,
    }
    _save_instances(instances)
    return {
        "status": "ok",
        "id": inst_id,
        "message": f"Server instance '{body.name}' created",
    }


def _set_server_property(file_path: Path, key: str, value: str) -> None:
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


@router.get("/servers/instances")
async def list_instances():
    """Return all configured instances with their live status."""
    raw = _load_instances()
    result = []
    for inst_id, data in raw.items():
        result.append(
            {
                "id": inst_id,
                "name": data.get("name", inst_id),
                "version": data.get("version", "26.3"),
                "port": data.get("port", 25565),
                "enabled": data.get("enabled", True),
                "auto_start": data.get("auto_start", False),
                "java_args": data.get("java_args", ""),
                "status": _get_server_status(inst_id),
                "hasJar": _instance_has_jar(inst_id),
            }
        )
    return {"instances": result}


@router.get("/servers/instances/{instance_id}")
async def get_instance(instance_id: str):
    """Return one configured instance with its live status.

    Raises:
        HTTPException: With status 404 when the instance is unknown."""

    data = _get_instance(instance_id)
    if data is None:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' not found"
        )
    return {
        "id": instance_id,
        "name": data.get("name", instance_id),
        "version": data.get("version", "26.3"),
        "port": data.get("port", 25565),
        "enabled": data.get("enabled", True),
        "auto_start": data.get("auto_start", False),
        "java_args": data.get("java_args", ""),
        "status": _get_server_status(instance_id),
        "hasJar": _instance_has_jar(instance_id),
    }


@router.put("/servers/instances/{instance_id}")
async def update_instance(instance_id: str, body: UpdateInstanceRequest):
    """Apply the provided fields to an existing instance.

    Only fields set on the request body are changed."""

    instances = _load_instances()
    if instance_id not in instances:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' not found"
        )
    data = instances[instance_id]
    if body.name is not None:
        data["name"] = body.name
    if body.version is not None:
        data["version"] = body.version
    if body.port is not None:
        data["port"] = body.port
    if body.enabled is not None:
        data["enabled"] = body.enabled
    if body.auto_start is not None:
        data["auto_start"] = body.auto_start
    if body.java_args is not None:
        data["java_args"] = body.java_args
    _save_instances(instances)
    return {"status": "ok", "message": f"Server instance '{instance_id}' updated"}


@router.delete("/servers/instances/{instance_id}")
async def delete_instance(instance_id: str):
    """Remove an instance from the config and delete its data directory.

    The default instance cannot be deleted. Config removal happens first; a
    failure to delete the directory is logged but does not fail the request."""

    if instance_id == "default":
        raise HTTPException(
            status_code=400, detail="Cannot delete the default server instance"
        )
    instances = _load_instances()
    if instance_id not in instances:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' not found"
        )

    # Remove from configuration first
    del instances[instance_id]
    _save_instances(instances)

    # Delete instance directory
    instance_dir = _get_instance_dir(instance_id)
    if instance_dir.exists():
        try:
            shutil.rmtree(instance_dir)
            log.info("Deleted instance directory: %s", instance_dir)
        except OSError as e:
            log.warning("Failed to delete instance directory %s: %s", instance_dir, e)

    return {"status": "ok", "message": f"Server instance '{instance_id}' deleted"}


async def _open_with_check(cmd: list[str]) -> bool:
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


_LINUX_FILE_MANAGERS = [
    "nautilus",
    "dolphin",
    "thunar",
    "nemo",
    "pcmanfm",
    "caja",
    "konqueror",
]


async def _open_folder_linux(target: Path) -> tuple[bool, str]:
    """Open *target* in a Linux file manager, trying several fallbacks.

    Returns ``(success, hint)`` where *hint* is a short reason when it could
    not be opened. ``xdg-open`` is preferred (uses the default file manager);
    if it fails we fall back to known file-manager binaries so the window
    actually opens instead of silently doing nothing.
    """
    xdg = shutil.which("xdg-open")
    if xdg and await _open_with_check([xdg, str(target)]):
        return True, ""
    # xdg-open failed — fall through to direct file-manager binaries.
    for fm in _LINUX_FILE_MANAGERS:
        fm_path = shutil.which(fm)
        if not fm_path:
            continue
        if await _open_with_check([fm_path, str(target)]):
            return True, ""
    if xdg:
        return False, "No file manager could be started (xdg-open failed)."
    return False, "No file manager (xdg-utils) is installed."


@router.get("/servers/instances/{instance_id}/path")
async def get_instance_folder_path(instance_id: str):
    """Return the absolute on-disk folder path of a server instance.

    The GUI uses this to resolve the instance folder and then opens it in the
    OS file manager *from the GUI process*, which has the display context (the
    backend may run elevated without one on Linux).
    """
    instances = _load_instances()
    if instance_id not in instances:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' not found"
        )
    target_path = _get_instance_dir(instance_id)
    if not target_path.exists():
        raise HTTPException(
            status_code=404, detail=f"Directory does not exist: {target_path}"
        )
    return {"path": str(target_path)}


@router.post("/servers/instances/{instance_id}/open")
async def open_instance_folder(instance_id: str):
    """Open an instance folder in the operating system's file manager.

    Failure to open the folder is reported in the response instead of raising,
    because the API may run without a desktop session."""

    instances = _load_instances()
    if instance_id not in instances:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' not found"
        )
    target_path = _get_instance_dir(instance_id)
    if not target_path.exists():
        raise HTTPException(
            status_code=404, detail=f"Directory does not exist: {target_path}"
        )

    # Open the folder in the OS file explorer
    opened = False
    error = ""
    system = platform.system()
    try:
        if system == "Windows":
            os.startfile(str(target_path))
            opened = True
        elif system == "Darwin":
            opened = await _open_with_check(["open", str(target_path)])
            if not opened:
                error = "The 'open' command failed."
        else:
            opened, error = await _open_folder_linux(target_path)
    except OSError as e:
        log.warning("Failed to open folder %s: %s", target_path, e)
        error = str(e)

    return {"path": str(target_path), "opened": opened, "error": error}


@router.put("/servers/instances/{instance_id}/version")
async def set_instance_version(instance_id: str, body: SwitchRequest):
    """Record a version for an instance without changing its jar.

    The jar itself is replaced by :func:`switch_version` or on the next launch."""

    version = body.version.strip()
    if not version:
        raise HTTPException(status_code=400, detail="Version cannot be empty")
    instances = _load_instances()
    if instance_id not in instances:
        raise HTTPException(
            status_code=404, detail=f"Server instance '{instance_id}' not found"
        )
    instances[instance_id]["version"] = version
    _save_instances(instances)
    return {
        "status": "ok",
        "version": version,
        "message": f"Instance '{instance_id}' version set to {version}",
    }


@router.post("/servers/download", response_model=DownloadResponse)
async def download_version(body: DownloadRequest):
    """Download a PaperMC server jar for *version*.

    The newest STABLE build is preferred over BETA and ALPHA. Downloads are
    retried three times; a partial jar is removed on failure. Successful
    downloads are copied into instances that use the version but lack a jar."""

    version = body.version.strip()
    if not version:
        raise HTTPException(status_code=400, detail="Version cannot be empty")
    if not _is_supported_version(version):
        raise HTTPException(
            status_code=400,
            detail=f"Version '{version}' is not supported. Minimum supported version is {_MIN_SUPPORTED_MAJOR}.{_MIN_SUPPORTED_MINOR}+.",
        )

    # Check if version is already installed (duplicate download guard)
    versions_dir = _ensure_versions_dir()
    target_dir = versions_dir / version
    target_jar = target_dir / "server.jar"
    already_installed = target_jar.exists()

    if already_installed:
        log.info("Version %s is already installed at %s", version, target_jar)
        return DownloadResponse(
            status="already_installed",
            version=version,
            path=str(target_dir.relative_to(get_root_dir())),
            message=f"Version '{version}' is already installed at {target_dir.name}",
        )

    # Verify version exists on PaperMC with a STABLE build
    try:
        builds = await asyncio.to_thread(
            _fetch_json, f"{PAPER_API}/versions/{version}/builds"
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

    _channel_priority = {"STABLE": 0, "BETA": 1, "ALPHA": 2}
    candidates = [
        b
        for b in builds
        if b.get("channel") in _channel_priority
        and b.get("downloads", {}).get("server:default")
    ]
    if not candidates:
        raise HTTPException(
            status_code=400,
            detail=f"No successful builds found for version '{version}'",
        )

    candidates.sort(
        key=lambda b: (_channel_priority.get(b.get("channel"), 99), -b.get("id", 0))
    )
    try:
        latest = candidates[0]
        build_num = latest["id"]
        download_obj = latest["downloads"]["server:default"]
        download_url = download_obj["url"]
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

    # Prepare target directory
    target_dir.mkdir(parents=True, exist_ok=True)

    # Download with detailed error reporting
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
        # Clean up partial download if any
        if target_jar.exists():
            try:
                target_jar.unlink()
            except OSError:
                pass
        raise HTTPException(status_code=500, detail=download_exc)

    # Auto-fill any instance that is missing its server.jar but uses this
    # version — no manual move needed after downloading a version.
    try:
        copied = copy_version_jar_to_instances(version)
        if copied:
            log.info("Copied %s server.jar into %d instance(s)", version, copied)
    except OSError as exc:
        log.warning("Failed to auto-copy %s into instances: %s", version, exc)

    # A stale .part file may exist if a previous failed download was cleaned up
    # late; remove it so a later download does not trip over it.
    try:
        target_dir.joinpath("server.jar.part").unlink(missing_ok=True)
    except OSError:
        pass

    return DownloadResponse(
        status="ok",
        version=version,
        path=str(target_dir.relative_to(get_root_dir())),
        message=f"Downloaded PaperMC {version} build {build_num} to {target_jar.name}",
    )


@router.post("/servers/switch", response_model=SwitchResponse)
async def switch_version(body: SwitchRequest):
    """Activate a downloaded version for the default instance.

    The previous jar is backed up under its version directory, ``mc_version``
    is updated, and a running default server is restarted to apply the change."""

    version = body.version.strip()
    if not version:
        raise HTTPException(status_code=400, detail="Version cannot be empty")
    if not _is_supported_version(version):
        raise HTTPException(
            status_code=400,
            detail=f"Version '{version}' is not supported. Minimum supported version is {_MIN_SUPPORTED_MAJOR}.{_MIN_SUPPORTED_MINOR}+.",
        )

    # Find the source jar
    source_jar = _resolve_version_jar(version)
    if source_jar is None:
        raise HTTPException(
            status_code=404,
            detail=f"Version '{version}' is not installed. Download it first.",
        )

    default_instance_dir = _get_instance_dir("default")
    legacy_jar = default_instance_dir / "server.jar"
    target_jar = legacy_jar
    default_instance_dir.mkdir(parents=True, exist_ok=True)

    # Backup existing jar if it exists and isn't from the same version
    svc = _get_service()
    try:
        cfg = svc.read_config()
        current_version = cfg.get("mc_version", "")
    except Exception:  # best-effort; defaults to no backup
        current_version = ""

    if target_jar.exists() and current_version and current_version != version:
        backup_dir = _get_versions_dir() / current_version
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_jar = backup_dir / "server.jar"
        if not backup_jar.exists():
            try:
                shutil.copy2(target_jar, backup_jar)
                log.info("Backed up existing jar to %s", backup_jar)
            except OSError as e:
                log.warning("Could not backup existing jar: %s", e)

    # Copy new jar into place (skip if source and target are the same file)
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

    # Update config
    try:
        cfg = svc.read_config()
        cfg["mc_version"] = version
        svc.write_config(cfg, backup=True)
    except (OSError, ValueError, YAMLError) as e:
        log.exception("Failed to update config")
        raise HTTPException(
            status_code=500, detail=f"Version switched but config update failed: {e}"
        )

    # Auto-restart the Minecraft Server if it is currently running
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
    except Exception as e:  # version switch succeeds even if auto-restart fails
        log.warning("Failed to auto-restart server after version switch: %s", e)

    is_safe = version in SAFE_VERSIONS
    msg = f"Switched to {version}."
    if restart_initiated:
        msg += " Server restarted to apply changes."
    elif not is_safe:
        msg += " WARNING: This version is untested."
    return SwitchResponse(
        status="ok",
        version=version,
        message=msg,
    )


@router.post("/servers/custom", response_model=CustomJarResponse)
async def upload_custom_jar(
    file: Annotated[UploadFile, File()],
    name: str = Form(...),
):
    """Store an uploaded jar as a custom server version.

    The version name is restricted to alphanumerics, dot, underscore and hyphen;
    ``..`` is rejected explicitly because it survives the character filter and
    would otherwise escape the versions directory."""

    if not file.filename or not file.filename.endswith(".jar"):
        raise HTTPException(status_code=400, detail="Only .jar files are accepted")

    version_name = name.strip() or file.filename.replace(".jar", "")
    if not version_name:
        raise HTTPException(status_code=400, detail="Version name is required")

    # Sanitize version name for filesystem
    version_name = "".join(c for c in version_name if c.isalnum() or c in "._-").strip()
    # ".." survives the character filter and would escape versions_dir
    # when used as a single path component.
    if not version_name or ".." in version_name:
        raise HTTPException(status_code=400, detail="Invalid version name")

    versions_dir = _ensure_versions_dir()
    target_dir = versions_dir / version_name
    target_dir.mkdir(parents=True, exist_ok=True)
    target_jar = target_dir / "server.jar"

    try:
        with target_jar.open("wb") as f:
            while chunk := file.file.read(8192):
                f.write(chunk)
        log.info(
            "Saved custom jar to %s (%s bytes)", target_jar, target_jar.stat().st_size
        )
        _write_meta(target_dir, {"origin": "custom", "originalName": file.filename})
    except OSError as e:
        log.exception("Failed to save custom jar")
        raise HTTPException(status_code=500, detail=f"Failed to save jar: {e}")
    finally:
        file.file.close()

    return CustomJarResponse(
        status="ok",
        version=version_name,
        path=str(target_dir.relative_to(get_root_dir())),
        message=f"Custom jar saved as '{version_name}'",
    )


@router.delete("/servers/{version}", response_model=RemoveResponse)
async def remove_version(version: str):
    """Delete a downloaded version directory.

    Only supported stable version identifiers are accepted, and the resolved
    path is checked to stay inside the versions directory."""

    version = version.strip()
    # Same semantic validation as download/switch: only supported PaperMC
    # version identifiers pass.  This rejects path fragments ("..", "\",
    # "/", pre-releases) before the path is ever joined.
    if not _is_supported_version(version):
        raise HTTPException(
            status_code=400,
            detail=f"Version '{version}' is not a valid supported version",
        )

    versions_dir = _get_versions_dir().resolve()
    target_dir = (versions_dir / version).resolve()
    # Defense in depth: the resolved target must stay inside versions/.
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

    return RemoveResponse(
        status="ok",
        version=version,
        message=f"Version '{version}' removed",
    )
