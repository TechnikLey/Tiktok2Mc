"""Helpers for turning untrusted identifiers into safe filesystem paths.

Several API endpoints accept a plugin, hook or server-instance name and
use it as a path segment below a trusted base directory.  Names originate
from manifests, URLs or uploads, so they must never be able to escape the
intended directory (``..``, separators, absolute paths, drive letters).
"""

from __future__ import annotations

import re
from pathlib import Path

# Single path segment: starts alphanumeric, then letters, digits, ``.``,
# ``_`` or ``-``.  Also matches common plugin/hook/server names.
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class UnsafePathNameError(ValueError):
    """Raised when an identifier cannot be used as a safe path segment."""


def validate_path_segment(value: object, *, kind: str = "name") -> str:
    """Return *value* when it is a safe single path segment.

    Args:
        value: The untrusted identifier (plugin name, instance id, ...).
        kind: Human-readable description used in the error message.

    Returns:
        The validated string.

    Raises:
        UnsafePathNameError: If the value is not a string, is empty, is
            ``.``/``..``, contains ``..`` or path separators, or exceeds the
            allowed length/character set.
    """
    if not isinstance(value, str) or not value:
        raise UnsafePathNameError(f"Invalid {kind}: expected a non-empty string")
    if value in {".", ".."} or ".." in value:
        raise UnsafePathNameError(f"Invalid {kind}: '{value}'")
    if not _SEGMENT_RE.fullmatch(value):
        raise UnsafePathNameError(
            f"Invalid {kind}: '{value}' (allowed: letters, digits, '.', '_', '-')"
        )
    return value


def resolve_under(base: Path, *parts: str) -> Path:
    """Resolve ``base / *parts`` and ensure the result stays below *base*.

    Args:
        base: Trusted base directory.
        *parts: Path segments.  They are validated with
            :func:`validate_path_segment` when they are meant to be single
            names; callers may pass already-validated nested parts.

    Returns:
        The resolved path.

    Raises:
        UnsafePathNameError: If the resolved path escapes *base*.
    """
    base_resolved = base.resolve()
    candidate = base_resolved.joinpath(*parts).resolve()
    if not candidate.is_relative_to(base_resolved):
        raise UnsafePathNameError(
            f"Resolved path escapes '{base_resolved}': '{candidate}'"
        )
    return candidate
