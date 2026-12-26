"""REST endpoints for managing Minecraft server instances, files and settings.

The route layer only validates request bodies and translates service payloads
into response models; filesystem, config and PaperMC logic lives in
:mod:`core.api.services.server_files`.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from core.api.services.server_files import (
    create_instance_payload,
    delete_instance_payload,
    download_version_payload,
    ensure_versions_dir,
    get_instance_dir,
    get_instance_payload,
    instance_folder_path,
    list_instances_payload,
    list_servers_payload,
    open_instance_folder_payload,
    remove_version_payload,
    set_instance_version_payload,
    switch_version_payload,
    update_instance_payload,
    validate_custom_version_name,
    write_meta,
)
from core.paths import get_root_dir

log = logging.getLogger(__name__)

router = APIRouter(tags=["Servers"])


# ── Response models ──────────────────────────────────────────────────


class ServerVersionInfo(BaseModel):
    """Description of a downloaded server version available for instances."""

    version: str
    path: str
    type: str  # supported | untested | broken | custom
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
    supported_versions: list[str]
    supported_min_version: str = "1.21"
    supported_max_version: str = "26.4.1"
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
    version: str = "26.4"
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
    """Return installed versions, all server instances and the active version."""
    payload = list_servers_payload()
    instances: list[InstanceInfo] = []
    for item in payload["instances"]:
        item = dict(item)
        item["path"] = str(get_instance_dir(item["id"]).relative_to(get_root_dir()))
        instances.append(InstanceInfo(**item))
    return ServersListResponse(
        instances=instances,
        installed=[ServerVersionInfo(**v) for v in payload["installed"]],
        supported_versions=payload.get("supported_versions", []),
        supported_min_version=payload.get("supported_min_version", "1.21"),
        supported_max_version=payload.get("supported_max_version", "26.4.1"),
        current_version=payload["current_version"],
    )


@router.post("/servers/instances")
async def create_instance(body: CreateInstanceRequest):
    """Create a new server instance directory and persist its configuration."""
    return create_instance_payload(body.name, body.version, body.port, body.java_args)


@router.get("/servers/instances")
async def list_instances():
    """Return all configured server instances with their live status."""
    return list_instances_payload()


@router.get("/servers/instances/{instance_id}")
async def get_instance(instance_id: str):
    """Return one configured server instance."""
    return get_instance_payload(instance_id)


@router.put("/servers/instances/{instance_id}")
async def update_instance(instance_id: str, body: UpdateInstanceRequest):
    """Apply a partial update to a server instance."""
    return update_instance_payload(instance_id, body.model_dump(exclude_none=True))


@router.delete("/servers/instances/{instance_id}")
async def delete_instance(instance_id: str):
    """Delete a server instance and its data directory (default is protected)."""
    return delete_instance_payload(instance_id)


@router.get("/servers/instances/{instance_id}/path")
async def get_instance_folder_path(instance_id: str):
    """Return the absolute folder path of an instance."""
    return {"path": instance_folder_path(instance_id)}


@router.post("/servers/instances/{instance_id}/open")
async def open_instance_folder(instance_id: str):
    """Open an instance folder in the operating system's file manager."""
    return await open_instance_folder_payload(instance_id)


@router.put("/servers/instances/{instance_id}/version")
async def set_instance_version(instance_id: str, body: SwitchRequest):
    """Record the version associated with an instance."""
    return set_instance_version_payload(instance_id, body.version)


@router.post("/servers/download", response_model=DownloadResponse)
async def download_version(body: DownloadRequest):
    """Download a PaperMC server jar for the requested version."""
    return DownloadResponse(**await download_version_payload(body.version))


@router.post("/servers/switch", response_model=SwitchResponse)
async def switch_version(body: SwitchRequest):
    """Activate a downloaded version for the default instance."""
    return SwitchResponse(**await switch_version_payload(body.version))


@router.post("/servers/custom", response_model=CustomJarResponse)
async def upload_custom_jar(
    file: Annotated[UploadFile, File()],
    name: str = Form(...),
):
    """Store an uploaded jar as a custom server version.

    The version name is restricted to alphanumerics, dot, underscore and hyphen;
    ``..`` is rejected explicitly because it survives the character filter and
    would otherwise escape the versions directory."""
    version_name = validate_custom_version_name(name, file.filename)

    versions_dir = ensure_versions_dir()
    target_dir = versions_dir / version_name
    target_dir.mkdir(parents=True, exist_ok=True)
    target_jar = target_dir / "server.jar"

    try:
        with target_jar.open("wb") as f:
            while chunk := file.file.read(8192):
                f.write(chunk)
        log.info(
            "Saved custom jar to %s (%s bytes)",
            target_jar,
            target_jar.stat().st_size,
        )
        write_meta(target_dir, {"origin": "custom", "originalName": file.filename})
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
    """Delete a downloaded version directory."""
    return RemoveResponse(**remove_version_payload(version))
