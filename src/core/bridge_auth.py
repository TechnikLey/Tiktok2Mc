"""Shared secret that authenticates the bridge process against the API.

The bridge runs as a separate process and publishes reserved core event
families (``tiktok.*``, ``minecraft.*``) to the control plane.  A static
header such as ``X-T2M-Source: bridge`` is trivial to spoof by any local
process, so the API additionally requires a per-install random token that
is persisted in the runtime directory.

Both processes derive the token from :func:`read_bridge_secret` (the API
creates it during startup via :func:`ensure_bridge_secret`).  The file
lives next to the other runtime IPC files and is only readable by the
local user account that runs the application.
"""

from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path

from core.paths import fix_sudo_ownership, get_runtime_dir

log = logging.getLogger(__name__)

BRIDGE_TOKEN_HEADER = "X-T2M-Bridge-Token"
BRIDGE_SECRET_FILE = "bridge_secret"

# Tokens shorter than this are treated as corrupt and regenerated.
_MIN_TOKEN_LENGTH = 32


def _secret_path() -> Path:
    """Return the path of the persisted bridge token."""
    return get_runtime_dir() / BRIDGE_SECRET_FILE


def _restrict_permissions(path: Path) -> None:
    """Best-effort owner-only permissions for the token file (POSIX)."""
    if os.name == "posix":
        try:
            path.chmod(0o600)
        except OSError:
            pass


def ensure_bridge_secret() -> str:
    """Return the per-install bridge token, creating it when missing.

    The token is persisted in the runtime directory so that the separately
    spawned bridge process can read the exact same value.

    Returns:
        The existing or newly generated token.

    Side effects:
        Creates ``<runtime>/bridge_secret`` when it does not exist or is
        corrupt.  If the file cannot be written, a fresh ephemeral token is
        returned; in that case bridge events will be rejected until the
        runtime directory becomes writable.
    """
    path = _secret_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fix_sudo_ownership(path.parent)
    except OSError as exc:
        log.warning(
            "Could not prepare bridge secret dir (%s); using ephemeral token.", exc
        )
        return secrets.token_hex(32)

    try:
        existing = path.read_text(encoding="utf-8").strip()
        if len(existing) >= _MIN_TOKEN_LENGTH:
            _restrict_permissions(path)
            fix_sudo_ownership(path)
            return existing
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.warning("Could not read bridge secret (%s); using ephemeral token.", exc)
        return secrets.token_hex(32)

    token = secrets.token_hex(32)
    try:
        path.write_text(token, encoding="utf-8")
        _restrict_permissions(path)
        fix_sudo_ownership(path)
        return token
    except OSError as exc:
        log.warning(
            "Could not persist bridge secret (%s); bridge event publishing "
            "will be rejected until the runtime directory is writable.",
            exc,
        )
        return secrets.token_hex(32)


def read_bridge_secret() -> str | None:
    """Return the persisted bridge token, or ``None`` when unavailable."""
    try:
        token = _secret_path().read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if len(token) < _MIN_TOKEN_LENGTH:
        return None
    return token
