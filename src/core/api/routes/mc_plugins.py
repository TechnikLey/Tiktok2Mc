"""REST endpoints for managing server-side Minecraft plugins per server instance."""

import logging
import re
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi import Path as PathParam
from pydantic import BaseModel

from core.api.path_safety import (
    UnsafePathNameError,
    resolve_under,
    validate_path_segment,
)
from core.api.services import ApiService
from core.paths import get_servers_dir

log = logging.getLogger(__name__)

router = APIRouter(tags=["MC Plugins"])

# Server plugins are executable code for the Minecraft server.  Keep a
# generous but finite cap so a mistaken upload cannot fill the data drive.
_MAX_PLUGIN_UPLOAD_BYTES = 100 * 1024 * 1024

_service: ApiService | None = None


def _get_service() -> ApiService:
    """Return the lazily created module-level ``ApiService``."""
    global _service
    if _service is None:
        _service = ApiService()
    return _service


def _instance_dir(instance_id: str) -> Path:
    """Return the instance directory, validating the id as a safe segment.

    Raises:
        HTTPException: 400 when the id is not a safe single path segment or
            resolves outside the servers directory.
    """
    try:
        validated = validate_path_segment(instance_id, kind="instance id")
        return resolve_under(get_servers_dir(), validated)
    except UnsafePathNameError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _get_plugins_dir(instance_id: str) -> Path:
    """Return the resolved ``plugins`` directory for a server instance."""
    return _instance_dir(instance_id) / "plugins"


def _instance_has_jar(instance_id: str) -> bool:
    """Return whether the instance directory contains a ``server.jar``."""
    return (_instance_dir(instance_id) / "server.jar").is_file()


def _validate_instance_exists(instance_id: str) -> None:
    """Raise 404 unless the instance exists and has a server jar."""
    if not _instance_has_jar(instance_id):
        raise HTTPException(
            status_code=404,
            detail=f"Instance '{instance_id}' not found or server.jar missing",
        )


def _sanitize_plugin_name(name: str) -> str:
    """Normalise a plugin filename to a single safe path segment.

    Strips ``.jar``/``.disabled`` suffixes and removes everything outside
    ``A-Za-z0-9._-``.  Returns an empty string for names that would still
    denote the current/parent directory (``.``/``..``)."""

    name = re.sub(r"\.(jar|disabled)$", "", name, flags=re.IGNORECASE)
    sanitized = re.sub(r"[^A-Za-z0-9._-]", "", name)
    if sanitized in {"", ".", ".."} or ".." in sanitized:
        return ""
    return sanitized


# ── Models ──────────────────────────────────────────────────────────


class McPluginInfo(BaseModel):
    """Metadata for one server-side Minecraft plugin file."""

    name: str
    filename: str
    enabled: bool


class McPluginsListResponse(BaseModel):
    """Response listing the plugins installed for an instance."""

    plugins: list[McPluginInfo]


class McPluginActionResponse(BaseModel):
    """Response for enabling or disabling a server-side plugin."""

    status: str
    plugin: str
    enabled: bool
    message: str


class McPluginDeleteResponse(BaseModel):
    """Response for deleting a server-side plugin."""

    status: str
    plugin: str
    message: str


class McPluginUploadResponse(BaseModel):
    """Response for uploading a server-side plugin jar."""

    status: str
    plugin: str
    filename: str
    message: str


# ── Endpoints ───────────────────────────────────────────────────────


@router.get("/server/{instance_id}/mc-plugins", response_model=McPluginsListResponse)
async def list_mc_plugins(
    instance_id: Annotated[str, PathParam(description="Server instance ID")],
):
    """List installed plugins for a server instance (``GET .../mc-plugins``)."""
    _validate_instance_exists(instance_id)

    plugins_dir = _get_plugins_dir(instance_id)
    if not plugins_dir.is_dir():
        return McPluginsListResponse(plugins=[])

    plugins: list[McPluginInfo] = []

    for entry in sorted(plugins_dir.iterdir()):
        if entry.is_dir():
            continue
        if entry.suffix.lower() == ".disabled":
            name = entry.stem
            if name.lower().endswith(".jar"):
                name = name[:-4]
            plugins.append(
                McPluginInfo(
                    name=name,
                    filename=entry.name,
                    enabled=False,
                )
            )
        elif entry.suffix.lower() == ".jar":
            plugins.append(
                McPluginInfo(
                    name=entry.stem,
                    filename=entry.name,
                    enabled=True,
                )
            )

    return McPluginsListResponse(plugins=plugins)


@router.post(
    "/server/{instance_id}/mc-plugins/{plugin_name}/enable",
    response_model=McPluginActionResponse,
)
async def enable_mc_plugin(
    instance_id: Annotated[str, PathParam(description="Server instance ID")],
    plugin_name: Annotated[str, PathParam(description="Plugin name")],
):
    """Enable a plugin by removing its ``.disabled`` suffix."""
    _validate_instance_exists(instance_id)

    name = _sanitize_plugin_name(plugin_name)
    if not name:
        raise HTTPException(status_code=400, detail="Invalid plugin name")

    plugins_dir = _get_plugins_dir(instance_id)
    disabled_file = plugins_dir / f"{name}.jar.disabled"
    enabled_file = plugins_dir / f"{name}.jar"

    if enabled_file.exists():
        return McPluginActionResponse(
            status="already_enabled",
            plugin=name,
            enabled=True,
            message=f"Plugin '{name}' is already enabled",
        )

    if not disabled_file.exists():
        raise HTTPException(status_code=404, detail=f"Plugin '{name}' not found")

    try:
        disabled_file.rename(enabled_file)
        log.info("[MC-PLUGINS] Enabled '%s' in instance '%s'", name, instance_id)
    except OSError as e:
        log.warning("[MC-PLUGINS] Failed to enable '%s': %s", name, e)
        raise HTTPException(status_code=500, detail=f"Failed to enable plugin: {e}")

    return McPluginActionResponse(
        status="enabled",
        plugin=name,
        enabled=True,
        message=f"Plugin '{name}' enabled. Restart the server for changes to take effect.",
    )


@router.post(
    "/server/{instance_id}/mc-plugins/{plugin_name}/disable",
    response_model=McPluginActionResponse,
)
async def disable_mc_plugin(
    instance_id: Annotated[str, PathParam(description="Server instance ID")],
    plugin_name: Annotated[str, PathParam(description="Plugin name")],
):
    """Disable a plugin by appending the ``.disabled`` suffix."""
    _validate_instance_exists(instance_id)

    name = _sanitize_plugin_name(plugin_name)
    if not name:
        raise HTTPException(status_code=400, detail="Invalid plugin name")

    plugins_dir = _get_plugins_dir(instance_id)
    enabled_file = plugins_dir / f"{name}.jar"
    disabled_file = plugins_dir / f"{name}.jar.disabled"

    if disabled_file.exists():
        return McPluginActionResponse(
            status="already_disabled",
            plugin=name,
            enabled=False,
            message=f"Plugin '{name}' is already disabled",
        )

    if not enabled_file.exists():
        raise HTTPException(status_code=404, detail=f"Plugin '{name}' not found")

    try:
        enabled_file.rename(disabled_file)
        log.info("[MC-PLUGINS] Disabled '%s' in instance '%s'", name, instance_id)
    except OSError as e:
        log.warning("[MC-PLUGINS] Failed to disable '%s': %s", name, e)
        raise HTTPException(status_code=500, detail=f"Failed to disable plugin: {e}")

    return McPluginActionResponse(
        status="disabled",
        plugin=name,
        enabled=False,
        message=f"Plugin '{name}' disabled. Restart the server for changes to take effect.",
    )


@router.delete(
    "/server/{instance_id}/mc-plugins/{plugin_name}",
    response_model=McPluginDeleteResponse,
)
async def delete_mc_plugin(
    instance_id: Annotated[str, PathParam(description="Server instance ID")],
    plugin_name: Annotated[str, PathParam(description="Plugin name")],
):
    """Delete a plugin jar (or its disabled variant) from an instance."""
    _validate_instance_exists(instance_id)

    name = _sanitize_plugin_name(plugin_name)
    if not name:
        raise HTTPException(status_code=400, detail="Invalid plugin name")

    plugins_dir = _get_plugins_dir(instance_id)
    enabled_file = plugins_dir / f"{name}.jar"
    disabled_file = plugins_dir / f"{name}.jar.disabled"

    target = (
        enabled_file
        if enabled_file.exists()
        else disabled_file
        if disabled_file.exists()
        else None
    )

    if target is None:
        raise HTTPException(status_code=404, detail=f"Plugin '{name}' not found")

    try:
        target.unlink()
        log.info("[MC-PLUGINS] Deleted '%s' from instance '%s'", name, instance_id)
    except OSError as e:
        log.warning("[MC-PLUGINS] Failed to delete '%s': %s", name, e)
        raise HTTPException(status_code=500, detail=f"Failed to delete plugin: {e}")

    return McPluginDeleteResponse(
        status="deleted",
        plugin=name,
        message=f"Plugin '{name}' deleted",
    )


@router.post(
    "/server/{instance_id}/mc-plugins/upload",
    response_model=McPluginUploadResponse,
)
async def upload_mc_plugin(
    instance_id: Annotated[str, PathParam(description="Server instance ID")],
    file: Annotated[UploadFile, File(description="Plugin .jar file")],
):
    """Stream an uploaded ``.jar`` into the instance's plugins directory.

    Only the filename extension is checked; the file is written directly to its
    target name and the server must be restarted to pick it up.  Uploads larger
    than :data:`_MAX_PLUGIN_UPLOAD_BYTES` are rejected with 413 and the partial
    file is removed."""

    _validate_instance_exists(instance_id)

    if not file.filename or not file.filename.lower().endswith(".jar"):
        raise HTTPException(status_code=400, detail="Only .jar files are accepted")

    if file.size is not None and file.size > _MAX_PLUGIN_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Plugin file is too large")

    name = _sanitize_plugin_name(file.filename)
    if not name:
        raise HTTPException(status_code=400, detail="Invalid plugin filename")

    plugins_dir = _get_plugins_dir(instance_id)
    plugins_dir.mkdir(parents=True, exist_ok=True)
    target = plugins_dir / f"{name}.jar"

    written = 0
    try:
        with target.open("wb") as f:
            while chunk := await file.read(8192):
                written += len(chunk)
                if written > _MAX_PLUGIN_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413, detail="Plugin file is too large"
                    )
                f.write(chunk)
        log.info(
            "[MC-PLUGINS] Uploaded '%s' to instance '%s' (%s bytes)",
            name,
            instance_id,
            target.stat().st_size,
        )
    except HTTPException:
        target.unlink(missing_ok=True)
        raise
    except OSError as e:
        target.unlink(missing_ok=True)
        log.warning("[MC-PLUGINS] Failed to upload '%s': %s", name, e)
        raise HTTPException(status_code=500, detail=f"Failed to save plugin: {e}")
    finally:
        await file.close()

    return McPluginUploadResponse(
        status="uploaded",
        plugin=name,
        filename=target.name,
        message=f"Plugin '{name}' uploaded. Restart the server for changes to take effect.",
    )
