"""REST endpoints for listing and downloading Minecraft server versions."""

import asyncio
import json
import logging
import urllib.request

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from core.api.services import ApiService

log = logging.getLogger(__name__)

router = APIRouter(tags=["Versions"])

PAPER_API = "https://fill.papermc.io/v3/projects/paper"

_MIN_SUPPORTED_MAJOR = 1
_MIN_SUPPORTED_MINOR = 13

# GUI support classification:
# < 1.21 -> broken (incompatible), 1.21..26.4.1 -> supported, > 26.4.1 -> untested (future).
SUPPORTED_MIN_VERSION = "1.21"
SUPPORTED_MAX_VERSION = "26.4.1"


def _version_tuple(version: str) -> tuple[int, ...]:
    parts: list[int] = []
    for raw in version.split("."):
        digits = "".join(ch for ch in raw if ch.isdigit())
        if digits:
            parts.append(int(digits))
    return tuple(parts) or (0,)


def _classify_version(version: str) -> str:
    vt = _version_tuple(version)
    if vt < _version_tuple(SUPPORTED_MIN_VERSION):
        return "broken"
    if vt > _version_tuple(SUPPORTED_MAX_VERSION):
        return "untested"
    return "supported"


def _is_stable_version(version: str) -> bool:
    """Return whether ``version`` has no pre-release suffix."""
    return "-" not in version


def _is_supported_version(version: str) -> bool:
    """Return whether ``version`` is stable and at least the minimum supported version."""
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


def _flatten_versions(nested: dict) -> list[str]:
    """Flatten PaperMC's grouped version dictionary into a single list."""
    result = []
    for versions in nested.values():
        if isinstance(versions, list):
            result.extend(versions)
    return result


def _semver_sort_key(v: str) -> tuple[int, ...]:
    """Build a numeric sort key for dotted versions; non-numeric parts sort as 0."""
    return tuple(int(p) if p.isdigit() else 0 for p in v.split("."))


_service: ApiService | None = None


def _get_service() -> ApiService:
    """Return the lazily created module-level ``ApiService``."""
    global _service
    if _service is None:
        _service = ApiService()
    return _service


def _fetch_json(url: str, timeout: int = 15) -> dict | list:
    """Fetch and decode JSON from ``url``.

    Raises:
        HTTPException: With status 502 when the request or decoding fails."""

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "TikTok2Mc/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        log.warning("Failed to fetch %s: %s", url, e)
        raise HTTPException(
            status_code=502, detail=f"Failed to fetch PaperMC versions: {e}"
        )


class VersionInfo(BaseModel):
    """One Minecraft server version offered by PaperMC."""

    version: str
    type: str = "untested"  # supported | broken | untested
    build: int | None = None
    download_url: str | None = None


class VersionsResponse(BaseModel):
    """Response listing available server versions and the configured default."""

    versions: list[VersionInfo]
    current_version: str
    supported_versions: list[str] = []


class SetVersionRequest(BaseModel):
    """Request body selecting a Minecraft server version."""

    version: str


class SetVersionResponse(BaseModel):
    """Response describing the result of a version change."""

    status: str
    version: str
    type: str = "untested"
    message: str


@router.get("/versions", response_model=VersionsResponse)
async def list_versions():
    """List supported PaperMC versions and the configured default (``GET /versions``).

    Only stable versions at or above the minimum supported release are returned,
    sorted newest first."""

    svc = _get_service()
    cfg = svc.read_config()
    current_version = cfg.get("mc_version", "1.21.11")

    data = await asyncio.to_thread(_fetch_json, PAPER_API)
    raw_versions = (
        _flatten_versions(data.get("versions", {})) if isinstance(data, dict) else []
    )
    supported = [v for v in raw_versions if _is_supported_version(v)]
    supported.sort(key=_semver_sort_key, reverse=True)

    versions: list[VersionInfo] = []
    supported_versions: list[str] = []
    for v in supported:
        vtype = _classify_version(v)
        if vtype == "supported":
            supported_versions.append(v)
        versions.append(
            VersionInfo(
                version=v,
                type=vtype,
            )
        )

    return VersionsResponse(
        versions=versions,
        current_version=current_version,
        supported_versions=sorted(supported_versions),
    )


@router.post("/versions/set", response_model=SetVersionResponse)
async def set_version(body: SetVersionRequest):
    """Validate and persist the selected server version (``POST /versions/set``).

    Rejects unavailable/too-old versions with 400. Non-supported versions are
    saved but reported with a ``warning`` status."""

    svc = _get_service()
    cfg = svc.read_config()

    requested = body.version.strip()
    if not requested:
        raise HTTPException(status_code=400, detail="Version cannot be empty")

    if not _is_supported_version(requested):
        raise HTTPException(
            status_code=400,
            detail=f"Version '{requested}' is not supported. Minimum supported version is {_MIN_SUPPORTED_MAJOR}.{_MIN_SUPPORTED_MINOR}+.",
        )

    data = await asyncio.to_thread(_fetch_json, PAPER_API)
    raw_versions = (
        _flatten_versions(data.get("versions", {})) if isinstance(data, dict) else []
    )
    if requested not in raw_versions:
        raise HTTPException(
            status_code=400,
            detail=f"Version '{requested}' is not available on PaperMC",
        )

    cfg["mc_version"] = requested
    svc.write_config(cfg, backup=True)

    vtype = _classify_version(requested)
    is_supported = vtype == "supported"
    if is_supported:
        message = f"Version {requested} set successfully."
    elif vtype == "broken":
        message = (
            f"WARNING: Version {requested} is marked as incompatible (< {SUPPORTED_MIN_VERSION}). "
            "It may not work with this project."
        )
    else:
        message = (
            f"WARNING: Version {requested} is untested (newer than {SUPPORTED_MAX_VERSION}). "
            "Switching versions may break functionality, plugins, or server behavior."
        )

    return SetVersionResponse(
        status="ok" if is_supported else "warning",
        version=requested,
        type=vtype,
        message=message,
    )
