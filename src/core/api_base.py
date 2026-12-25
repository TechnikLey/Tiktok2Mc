"""Shared resolution of the central API port and base URL.

The supervisor resolves ``api.port`` on startup (including port-conflict
auto-resolution) and exports ``RESOLVED_PORT_API_PORT`` to every child
process.  Callers must use :func:`get_api_port` or :func:`get_api_base_url`
instead of assuming the default port, so a custom ``api.port`` works in
bridges, plugins, hooks, overlays and utilities alike.

Precedence for :func:`get_api_base_url`:

1. ``API_BASE_URL`` — explicit override (also supported at runtime).
2. ``RESOLVED_PORT_API_PORT`` — port resolved by the supervisor.
3. :data:`DEFAULT_API_PORT` — fallback for standalone runs.
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)

DEFAULT_API_PORT = 29185
API_BASE_ENV = "API_BASE_URL"
RESOLVED_API_PORT_ENV = "RESOLVED_PORT_API_PORT"


def get_api_port() -> int:
    """Return the effective central API port.

    Reads ``RESOLVED_PORT_API_PORT`` and validates the TCP port range;
    falls back to :data:`DEFAULT_API_PORT` when unset or invalid.

    Returns:
        Port the central API is expected to listen on (1–65535).
    """
    raw = os.environ.get(RESOLVED_API_PORT_ENV)
    if raw:
        try:
            port = int(raw)
        except ValueError:
            log.warning(
                "Invalid %s=%r; using default port %d",
                RESOLVED_API_PORT_ENV,
                raw,
                DEFAULT_API_PORT,
            )
            return DEFAULT_API_PORT
        if 1 <= port <= 65535:
            return port
        log.warning(
            "Out-of-range %s=%r; using default port %d",
            RESOLVED_API_PORT_ENV,
            raw,
            DEFAULT_API_PORT,
        )
    return DEFAULT_API_PORT


def get_api_base_url() -> str:
    """Return the central API v1 base URL without a trailing slash.

    Honours ``API_BASE_URL`` when set (evaluated on every call so late
    environment overrides take effect); otherwise builds the URL from
    :func:`get_api_port`.

    Returns:
        Base URL such as ``http://127.0.0.1:29185/api/v1``.
    """
    override = os.environ.get(API_BASE_ENV)
    if override:
        return override.rstrip("/")
    return f"http://127.0.0.1:{get_api_port()}/api/v1"
