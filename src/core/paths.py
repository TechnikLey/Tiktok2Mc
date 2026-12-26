#!/usr/bin/env python3
"""Filesystem layout resolution for dev trees, legacy installs and versioned releases."""

import os
import sys
from pathlib import Path
from typing import Final

SUFFIX = ".exe" if sys.platform == "win32" else ".bin"

# User-data directories that identify "user data lives here" (P3a §3).
_USER_DATA_DIRS: Final[tuple[str, ...]] = ("config", "data", "server", "versions")

# Image formats accepted by the gift picture map and static mount.
GIFT_IMAGE_EXTENSIONS: Final[tuple[str, ...]] = (
    ".png",
    ".webp",
    ".jpg",
    ".jpeg",
    ".gif",
)


def get_base_dir() -> Path:
    """Return the directory of the running executable, or of this module when running from source."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_root_dir() -> Path:
    """Return the install root (dev repo root or release unpack root).

    Resolution walks up from ``get_base_dir()`` and stops at the first
    project marker: the dev marker ``src/core/paths.py`` or the release
    marker ``config/config.yaml``. Falls back to ``base.parent.parent``
    when no marker exists.
    """
    base = get_base_dir()
    # Walk up the directory tree looking for known project-root markers.
    #   Dev marker:   src/core/paths.py
    #   Rel marker:   config/config.yaml
    # This works regardless of exe nesting depth (start.exe → 1 level,
    # app.exe → 2 levels, plugins → 3 levels).
    for parent in [base] + list(base.parents):
        if (parent / "src" / "core" / "paths.py").exists():
            return parent.resolve()
        if (parent / "config" / "config.yaml").exists():
            return parent.resolve()
    return base.parent.parent.resolve()


def get_gifts_file() -> Path:
    """Return the runtime gift catalog (``core/gifts.json``).

    Resolution contract mirrors ``_load_gifts`` in the actions route:
    the synced file at ``<root>/core/gifts.json`` wins over the shipped
    factory template ``<root>/defaults/gifts.json``. In a versioned layout
    (P3a) the file ships inside the active app dir, so that location is
    checked first.
    """
    try:
        active = get_active_app_dir()
    except Exception:
        active = None
    candidates = []
    if active is not None:
        candidates.append(active / "core" / "gifts.json")
    root = get_root_dir().resolve()
    candidates.append(root / "core" / "gifts.json")
    for c in candidates:
        if c.exists():
            return c.resolve()
    # Fall back to the (possibly not-yet-synced) root location.
    return (root / "core" / "gifts.json").resolve()


def get_gift_pictures_dir() -> Path:
    """Return the persistent gift-picture directory used by the API.

    Release builds do not bundle gift images; they are downloaded at runtime.
    The directory must therefore live outside versioned ``app-<ver>/`` payloads
    so updates do not discard already-downloaded icons. Resolution prefers the
    existing dev layout (``assets/gifts_picture``) and the persistent release
    layout (``core/assets/gifts_picture`` under the install root). A legacy
    bundled location inside the active app directory is used only as a
    read-only fallback when no persistent directory exists yet.
    """
    try:
        active = get_active_app_dir()
    except Exception:
        active = None
    root = get_root_dir().resolve()
    persistent_release = root / "core" / "assets" / "gifts_picture"
    dev_layout = root / "assets" / "gifts_picture"
    legacy_app = (
        (active / "core" / "assets" / "gifts_picture").resolve()
        if active is not None
        else None
    )

    for candidate in (dev_layout, persistent_release):
        if candidate.exists():
            return candidate.resolve()
    if legacy_app is not None and legacy_app.exists():
        return legacy_app
    # Fresh release: use the persistent root location (survives updates).
    return persistent_release.resolve()


def get_base_file() -> Path:
    """Return the main executable location (P3a-aware).

    With a versioned layout, prefers the active ``app-<ver>/`` directory
    (checking both ``app-<ver>/main{SUFFIX}`` and the nested ``core/``);
    otherwise falls back to the historic base-dir behavior.
    """
    active = get_active_app_dir()
    if active is not None:
        top = active / f"main{SUFFIX}"
        if top.is_file():
            return top.resolve()
        nested = active / "core" / f"main{SUFFIX}"
        if nested.is_file():
            return nested.resolve()
    return (get_base_dir() / f"main{SUFFIX}").resolve()


def _alt_data_home() -> Path | None:
    """Return the platform-specific alternate data home, or ``None``.

    Windows: ``%LOCALAPPDATA%/Tiktok2Mc``; Linux/macOS:
    ``~/.local/share/Tiktok2Mc``. Only honored by :func:`get_data_home_base`
    when the directory actually carries user data.
    """
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            return None
        return Path(base) / "Tiktok2Mc"
    return (Path.home() / ".local" / "share" / "Tiktok2Mc").resolve()


def get_active_app_dir() -> Path | None:
    """Return the active versioned ``app-<ver>/`` directory, or ``None``.

    ``None`` means: legacy/install-flat layout or dev tree — callers must
    keep working unchanged in that case.
    """
    try:
        # Lazy import: ``core.update_engine`` imports ``core.logger`` which
        # imports ``core.paths`` — a module-level import here would cycle.
        from core.update_engine.pointer import resolve_active_app_dir

        return resolve_active_app_dir(get_root_dir())
    except ImportError:
        # Older release binaries may not ship ``update_engine`` yet;
        # degrade to the legacy layout instead of failing.
        return None


def get_data_home_base() -> Path:
    """Return the base directory that holds user data (P3a §3).

    Resolution order:

    1. ``T2M_DATA_HOME`` environment override (test-only hook, mirrors
       ``TIKTOK2MC_UPDATE_SOURCE`` — must win over every auto-detection).
    2. Versioned layout detected under the install root → the root itself.
    3. User data already lives at the install root (legacy/dev) → root.
    4. Alternate home (``%LOCALAPPDATA%/Tiktok2Mc`` / ``~/.local/share/...``)
       — only when it already exists there.
    5. Install root (fresh legacy install, nothing exists yet).
    """
    override = os.environ.get("T2M_DATA_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()

    root = get_root_dir()

    if get_active_app_dir() is not None:
        return root

    if (root / "config" / "config.yaml").is_file() or any(
        (root / name).is_dir() for name in _USER_DATA_DIRS
    ):
        return root

    alt = _alt_data_home()
    if alt is not None and any((alt / name).is_dir() for name in _USER_DATA_DIRS):
        return alt

    return root


def get_config_file() -> Path:
    """Return the user config file (config/config.yaml, data-home aware)."""
    root = get_data_home_base()
    return (root / "config" / "config.yaml").resolve()


def get_chatbot_config_file() -> Path:
    """Return the chatbot's own config file (config/chatbot.yaml)."""
    root = get_data_home_base()
    return (root / "config" / "chatbot.yaml").resolve()


def get_chatbot_session_file() -> Path:
    """Return the encrypted chatbot session store (data/chatbot_session.json)."""
    root = get_data_home_base()
    return (root / "data" / "chatbot_session.json").resolve()


def get_event_commands_file() -> Path:
    """Return the event-command mapping (data/event_commands.yaml)."""
    root = get_data_home_base()
    return (root / "data" / "event_commands.yaml").resolve()


def get_comment_commands_file() -> Path:
    """Return the comment-command mapping (data/comment_commands.yaml)."""
    root = get_data_home_base()
    return (root / "data" / "comment_commands.yaml").resolve()


def get_runtime_dir() -> Path:
    """Return the runtime IPC directory (core/runtime, data-home aware)."""
    root = get_data_home_base()
    return (root / "core" / "runtime").resolve()


def fix_sudo_ownership(path: Path) -> None:
    """Give runtime-owned files back to the invoking sudo user when needed.

    When the app is started via ``sudo``, files/dirs created by root become
    inaccessible to the normal desktop user (for example the GUI reading the
    shutdown secret or writing the shutdown signal). If the process runs as
    root and ``SUDO_UID``/``SUDO_GID`` are available, ownership is transferred
    to that invoking user. No-op on non-POSIX systems, when not running as
    root, or when sudo user information is unavailable.

    Args:
        path: Existing file or directory whose ownership should be adjusted.

    Returns:
        ``None``. Errors are swallowed because this is a best-effort
        compatibility fix and must not break startup/shutdown.
    """
    if os.name != "posix" or not hasattr(os, "geteuid"):
        return
    try:
        if os.geteuid() != 0:
            return
    except OSError:
        return
    sudo_uid = os.environ.get("SUDO_UID")
    sudo_gid = os.environ.get("SUDO_GID")
    if not sudo_uid:
        return
    try:
        uid = int(sudo_uid)
        gid = int(sudo_gid) if sudo_gid and sudo_gid.isdigit() else -1
    except ValueError:
        return
    try:
        os.chown(path, uid, gid)
    except OSError:
        return


def get_plugin_data_dir() -> Path:
    """Return the namespaced per-plugin/hook storage directory.

    Each extension gets its own ``<namespace>.json`` file inside this
    directory (see ``core.api.services.persistence_service``).
    """
    root = get_data_home_base()
    return (root / "data" / "plugin_data").resolve()


def get_plugin_dir() -> Path:
    """Return the directory of the currently loaded plugin or hook entry point.

    Frozen builds use the executable directory; source runs inspect ``__main__``
    and fall back to the interpreter directory when no file path is available."""

    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    try:
        import __main__

        return Path(__main__.__file__).resolve().parent
    except (AttributeError, ImportError):
        return Path(sys.executable).resolve().parent


def get_plugin_config_file() -> Path:
    """Return the plugin-local ``config.yaml`` next to the current entry point."""
    return get_plugin_dir() / "config.yaml"


def get_plugins_dir() -> Path:
    """Return the resolved plugins directory.

    Community plugins live in the data root (``root/plugins``) so they
    persist across tool updates; dev mode uses ``src/plugins``.
    """
    root = get_root_dir()
    dev_dir = root / "src" / "plugins"
    if dev_dir.is_dir():
        return dev_dir
    rel_dir = root / "plugins"
    if rel_dir.is_dir():
        return rel_dir
    # Fall back to creating/returning the root location even if absent.
    return rel_dir


def get_versions_dir() -> Path:
    """Return the resolved versions directory (template repository)."""
    return (get_data_home_base() / "versions").resolve()


def get_servers_dir() -> Path:
    """Return the resolved server instances directory (server/<instance>/)."""
    return (get_data_home_base() / "server").resolve()
