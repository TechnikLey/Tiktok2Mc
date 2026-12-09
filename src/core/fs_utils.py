"""Small filesystem helpers shared across the core services.

Only helpers that are needed by more than one module live here, so the
platform-specific workarounds (Windows sharing violations) are implemented
once instead of being copied next to each JSON registry.
"""

from __future__ import annotations

import sys
from pathlib import Path


def atomic_replace(src: Path, dst: Path) -> None:
    """Atomically replace *dst* with *src*.

    On Windows, ``Path.replace`` (``os.replace``) cannot overwrite a file
    that is currently open in another process.  A normal replace is attempted
    first; if Windows raises :class:`PermissionError` the destination is
    removed and the replace is retried once.

    Args:
        src: Existing file that should become *dst* (usually a temp file).
        dst: Destination path to replace.

    Raises:
        PermissionError: Re-raised on non-Windows platforms, or on Windows
            when the destination does not exist (nothing to unlink).
        OSError: Propagated from ``Path.replace`` / ``Path.unlink``.
    """
    try:
        src.replace(dst)
        return
    except PermissionError:
        if sys.platform != "win32" or not dst.exists():
            raise
    dst.unlink()
    src.replace(dst)
