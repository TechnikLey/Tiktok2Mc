"""RCON console endpoints for direct command execution and log streaming."""

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from core.api.services import ApiService
from core.api.services.console_capture import (
    start_instance_capture,
    stop_instance_capture,
)
from core.api.services.rcon import get_rcon_service
from core.error_codes import MC_0012
from core.paths import get_root_dir

log = logging.getLogger(__name__)

router = APIRouter(prefix="/rcon", tags=["RCON"])

_api_service: ApiService | None = None


def _get_api_service() -> ApiService:
    """Return the lazily created module-level ``ApiService``."""
    global _api_service
    if _api_service is None:
        _api_service = ApiService()
    return _api_service


def _command_api_enabled() -> bool:
    """Whether the direct RCON HTTP endpoint may execute commands.

    Gated by ``rcon.http_command_api`` (default ``false`` for security and
    stability — the endpoint bypasses the bridge's RCON queue and
    throttling). The dashboard Console needs it enabled; the queue path
    used by actions/hooks keeps working either way.
    """
    config = _get_api_service().read_config()
    return bool(config.get("rcon", {}).get("http_command_api", False))


def _configure_from_config():
    """Copy host, port and password from the current config into the RCON service."""
    svc = get_rcon_service()
    config = _get_api_service().read_config()
    rcon_cfg = config.get("rcon", {})
    svc.configure(
        host=rcon_cfg.get("host", "localhost"),
        port=rcon_cfg.get("port", 25575),
        password=rcon_cfg.get("password", ""),
    )


def _config_error() -> HTTPException:
    """Return a JSON 500 for RCON config loading failures.

    Prevents unhandled exceptions from reaching FastAPI's default handler,
    which returns a plain-text ``Internal Server Error`` body that the GUI
    can't parse as JSON.
    """
    return HTTPException(
        status_code=500,
        detail="Failed to load RCON configuration. Check the config file.",
    )


class CommandRequest(BaseModel):
    """Request body containing one RCON command."""

    command: str


class CommandResponse(BaseModel):
    """Response containing the RCON command output."""

    response: str


class StatusResponse(BaseModel):
    """Response describing the current RCON connection state."""

    connected: bool
    host: str
    port: int


@router.get("/status", response_model=StatusResponse)
async def get_status():
    """Return the current RCON connection state (``GET /rcon/status``)."""
    svc = get_rcon_service()
    try:
        _configure_from_config()
    except Exception as exc:
        log.error("Failed to load RCON config: %s", exc)
        raise _config_error() from exc
    return StatusResponse(
        connected=svc.connected,
        host=svc.host,
        port=svc.port,
    )


@router.post("/connect")
async def connect():
    """Connect using the configured RCON settings (``POST /rcon/connect``)."""
    svc = get_rcon_service()
    try:
        _configure_from_config()
    except Exception as exc:
        log.error("Failed to load RCON config: %s", exc)
        raise _config_error() from exc
    ok = await svc.connect()
    if not ok:
        raise HTTPException(
            status_code=502,
            detail=svc.last_error or "RCON connection failed",
        )
    # Start console log capture so server.console events flow to the GUI
    server_dir = get_root_dir() / "server" / "default"
    start_instance_capture("default", server_dir)
    return {"status": "connected"}


@router.post("/disconnect")
async def disconnect():
    """Disconnect RCON and stop console capture for the default instance."""
    svc = get_rcon_service()
    await svc.disconnect()
    stop_instance_capture("default")
    return {"status": "disconnected"}


@router.post("/command", response_model=CommandResponse)
async def send_command(req: CommandRequest):
    """Execute a command when the HTTP command API is enabled (``POST /rcon/command``).

    Raises 403 when ``rcon.http_command_api`` is disabled."""

    if not _command_api_enabled():
        log.warning(
            "%s rejected direct RCON command (rcon.http_command_api=false)",
            MC_0012.code,
        )
        raise HTTPException(
            status_code=403,
            detail=f"{MC_0012.code} {MC_0012.message}",
        )
    svc = get_rcon_service()
    if not svc.connected:
        try:
            _configure_from_config()
        except Exception as exc:
            log.error("Failed to load RCON config: %s", exc)
            raise _config_error() from exc
        ok = await svc.connect()
        if not ok:
            raise HTTPException(
                status_code=502,
                detail=svc.last_error or "RCON not connected",
            )
    try:
        resp = await svc.command(req.command)
        return CommandResponse(response=resp)
    except ConnectionError as e:
        raise HTTPException(status_code=502, detail=str(e))
