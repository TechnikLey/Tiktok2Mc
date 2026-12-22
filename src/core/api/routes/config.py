"""REST endpoints for reading and writing ``config/config.yaml``."""

import logging

from fastapi import APIRouter, HTTPException

from core import config_schema
from core.api.models import ConfigResponse, ConfigUpdateRequest
from core.api.services import ApiService

log = logging.getLogger(__name__)

router = APIRouter(tags=["Config"])

_service: ApiService | None = None


def _get_service() -> ApiService:
    """Return the lazily created module-level `ApiService` instance."""
    global _service
    if _service is None:
        _service = ApiService()
    return _service


@router.get("/config/schema")
def get_config_schema():
    """Return the declarative main configuration schema.

    The payload contains sections, field defaults, types, constraints,
    localized help texts, widget IDs and secret paths. It is the same source
    used to generate ``defaults/config.yaml`` and the GUI schema module.
    """
    return config_schema.get_config_schema_payload()


@router.get("/config", response_model=ConfigResponse)
def get_config():
    """Return the effective configuration with secrets redacted.

    Raises:
        HTTPException: 404 if no configuration file exists, 500 on any other
            read error."""

    svc = _get_service()
    try:
        # Secrets are replaced with a placeholder; write_config strips it
        # again so GUI round-trips never overwrite the stored values.
        cfg = svc.get_config_redacted()
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:  # any unexpected error becomes an HTTP 500
        log.exception("Failed to read config")
        raise HTTPException(status_code=500, detail=str(e))
    return ConfigResponse(path=str(svc.config_path), config=cfg)


@router.put("/config", response_model=ConfigResponse)
def update_config(body: ConfigUpdateRequest):
    """Persist a configuration update and return the stored result.

    Secrets sent back as placeholders are preserved by `write_config`. The
    response reflects the persisted state rather than the request body.

    Raises:
        HTTPException: 500 if the configuration cannot be written."""

    svc = _get_service()
    try:
        replace_keys = (
            body.replace_keys
            if body.replace_keys is not None
            else list(body.config.keys())
        )
        svc.write_config(body.config, backup=body.backup, replace_keys=replace_keys)
    except Exception as e:  # any unexpected error becomes an HTTP 500
        log.exception("Failed to write config")
        raise HTTPException(status_code=500, detail=str(e))
    # Return the persisted state (normalised version, secrets redacted)
    # instead of echoing the request body.
    return ConfigResponse(path=str(svc.config_path), config=svc.get_config_redacted())
