"""Plugin update checking and installation.

Checks each registered plugin's ``update_url`` for newer versions,
downloads and installs updates, and reports status.

Supports GitHub Releases API (``https://api.github.com/repos/...``)
and direct download URLs with a ``version`` query parameter.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import stat
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from packaging import version as version_parse

from core.api.path_safety import (
    UnsafePathNameError,
    resolve_under,
    validate_path_segment,
)
from core.checksum import (
    fetch_checksum,
    find_checksum_asset_url,
    verify_checksum,
)

log = logging.getLogger(__name__)

_TIMEOUT = 10
_USER_AGENT = "Tiktok2Mc-Updater/1.0"

# Package archives are small; a bigger payload is treated as hostile.
_MAX_EXTRACT_BYTES = 512 * 1024 * 1024


def _safe_extract_zip(zip_path: Path, dest: Path) -> None:
    """Extract *zip_path* into *dest*, rejecting unsafe members.

    Zip slip protection, mirrors src/python/update.py — a crafted archive
    must never be able to write outside the extraction directory.  Absolute
    paths, drive letters, ``..`` segments, symlinks and archives that expand
    beyond :data:`_MAX_EXTRACT_BYTES` are rejected.

    Raises:
        ValueError: If any member is unsafe or the expanded size is too large.
    """
    import zipfile

    with zipfile.ZipFile(zip_path, "r") as zf:
        dest_resolved = dest.resolve()
        total_size = 0
        for member in zf.infolist():
            member_path = Path(member.filename)
            if member_path.is_absolute() or member_path.drive:
                raise ValueError(f"Zip slip attempt: {member.filename}")
            target = (dest / member.filename).resolve()
            if not target.is_relative_to(dest_resolved):
                raise ValueError(f"Zip slip attempt: {member.filename}")
            mode = member.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ValueError(f"Zip symlink rejected: {member.filename}")
            total_size += max(0, member.file_size)
            if total_size > _MAX_EXTRACT_BYTES:
                raise ValueError("Zip archive expands beyond the size limit")
        zf.extractall(dest)


def _extract_version(text: str) -> str:
    """Extract the first semver-like version from a string."""
    if not text:
        return ""
    m = re.search(r"(\d+\.\d+(?:\.\d+)?(?:[-+][\w.]+)?)", str(text))
    return m.group(1) if m else ""


def _parse_remote_version(url: str) -> str | None:
    """Fetch a URL and extract the remote version string.

    Supports:
    - GitHub Releases API (``api.github.com/repos/``) — reads ``tag_name``
    - Direct JSON with ``version`` key
    - Plain-text version string
    """
    headers = {"User-Agent": _USER_AGENT}
    if "api.github.com" in url:
        headers["Accept"] = "application/vnd.github+json"

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            body = resp.read().decode("utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        log.debug("Failed to fetch %s: %s", url, exc)
        return None

    # Try JSON
    if body.startswith("{"):
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            pass
        else:
            # GitHub Releases API
            tag = data.get("tag_name")
            if tag:
                return _extract_version(tag)
            # Generic JSON with version field
            ver = data.get("version")
            if ver:
                return _extract_version(str(ver))
            # tag without v prefix
            tag = data.get("tag")
            if tag:
                return _extract_version(str(tag))

    # Plain text — try to extract a version
    extracted = _extract_version(body)
    if extracted:
        return extracted

    return None


def _download_update(url: str, target: Path) -> bool:
    """Download a file from ``url`` to ``target``.

    Returns ``True`` on success.
    """
    headers = {"User-Agent": _USER_AGENT}
    if "api.github.com" in url:
        headers["Accept"] = "application/octet-stream"

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT * 3) as resp:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as fh:
                shutil.copyfileobj(resp, fh)
        return True
    except OSError as exc:
        log.error("Download failed from %s: %s", url, exc)
        return False


def _resolve_release_asset(
    update_url: str, name: str
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, str] | None:
    """Resolve the download URL for a GitHub release or a direct URL.

    Args:
        update_url: Manifest ``update_url`` (GitHub API endpoint or direct link).
        name: Package name used to prefer artifacts that mention it.

    Returns:
        ``(assets, target_asset, download_url)`` or ``None`` when the release
        cannot be fetched or contains no zip asset. ``target_asset`` is
        ``None`` for direct URLs.
    """
    assets: list[dict[str, Any]] = []
    headers = {"User-Agent": _USER_AGENT}
    if "api.github.com" not in update_url:
        return assets, None, update_url

    headers["Accept"] = "application/vnd.github+json"
    try:
        req = urllib.request.Request(update_url, headers=headers)
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            release = json.loads(resp.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        log.error("Failed to fetch release info for '%s': %s", name, exc)
        return None

    assets = release.get("assets", [])
    if not isinstance(assets, list):
        assets = []

    target_asset = next(
        (
            asset
            for asset in assets
            if "plugin" in asset.get("name", "").lower()
            and asset.get("name", "").endswith(".zip")
            and name.lower() in asset.get("name", "").lower()
        ),
        None,
    )
    if target_asset is None:
        # Fallback: first zip asset, regardless of its name.
        target_asset = next(
            (a for a in assets if a.get("name", "").endswith(".zip")),
            None,
        )
    if target_asset is None:
        log.error("No downloadable asset found for '%s'", name)
        return None
    return assets, target_asset, str(target_asset["url"])


def _fetch_expected_checksum(
    update_url: str,
    name: str,
    assets: list[dict[str, Any]],
    target_asset: dict[str, Any] | None,
    download_url: str,
) -> str | None:
    """Return the expected SHA-256 for the update archive, if available.

    GitHub releases are expected to publish a companion ``.sha256`` asset;
    direct URLs are probed via :func:`fetch_checksum`.
    """
    if "api.github.com" not in update_url or target_asset is None:
        return fetch_checksum(download_url)

    checksum_url = find_checksum_asset_url(assets, str(target_asset.get("name", "")))
    if not checksum_url:
        return None
    try:
        req = urllib.request.Request(
            checksum_url,
            headers={
                "User-Agent": _USER_AGENT,
                "Accept": "application/octet-stream",
            },
        )
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            body = resp.read().decode("utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        log.debug("Could not fetch checksum asset for '%s': %s", name, exc)
        return None

    for line in body.splitlines():
        parts = line.strip().split()
        if not parts:
            continue
        candidate = parts[0].lower()
        if len(candidate) == 64 and all(c in "0123456789abcdef" for c in candidate):
            return candidate
    return None


def _download_and_extract(
    update_url: str,
    name: str,
    pkg_dir: Path,
    assets: list[dict[str, Any]],
    target_asset: dict[str, Any] | None,
    download_url: str,
) -> tuple[Path, Path] | None:
    """Download, verify and extract an update archive into a temp directory.

    Returns ``(tmp_dir, extract_dir)`` on success. On any failure the temp
    directory is removed again and ``None`` is returned.
    """
    tmp_dir = pkg_dir.parent / f".update_{name}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    archive_path = tmp_dir / f"{name}.zip"
    if not _download_update(download_url, archive_path):
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return None

    expected_hash = _fetch_expected_checksum(
        update_url, name, assets, target_asset, download_url
    )
    if not expected_hash:
        log.error(
            "Aborting update for '%s' — the update source provides no "
            "checksum; refusing to install an unverified archive",
            name,
        )
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return None
    if not verify_checksum(archive_path, expected_hash):
        log.error("Aborting update for '%s' — checksum verification failed", name)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return None

    import zipfile

    extract_dir = tmp_dir / "extracted"
    try:
        _safe_extract_zip(archive_path, extract_dir)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        log.error("Extraction failed for '%s': %s", name, exc)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return None
    return tmp_dir, extract_dir


def _replace_package_dir(name: str, pkg_dir: Path, extract_dir: Path) -> bool:
    """Swap *pkg_dir* for the extracted content, keeping the user config.

    The previous package directory is renamed to ``.bak_<name>`` first so a
    failed move can be rolled back. Returns ``True`` when the replacement
    succeeded; the caller still owns temp-directory cleanup.
    """
    backup_dir = pkg_dir.parent / f".bak_{name}"
    if backup_dir.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)

    # Preserve the user's config.yaml — an update archive must never
    # overwrite it (mirrors the tool updater, which skips user config).
    preserved_config: bytes | None = None
    config_file = pkg_dir / "config.yaml"
    if config_file.is_file():
        try:
            preserved_config = config_file.read_bytes()
        except OSError as exc:
            log.warning("Could not read current config.yaml of '%s': %s", name, exc)

    try:
        if pkg_dir.exists():
            pkg_dir.rename(backup_dir)
        # Recreate the destination directory — the rename above removed it
        # and ``shutil.move`` needs its target parent.
        pkg_dir.mkdir(parents=True, exist_ok=True)

        extracted_items = list(extract_dir.iterdir())
        if len(extracted_items) == 1 and extracted_items[0].is_dir():
            # Single root folder — move its contents directly.
            source_dir = extracted_items[0]
            for item in source_dir.iterdir():
                shutil.move(str(item), str(pkg_dir / item.name))
        else:
            for item in extracted_items:
                shutil.move(str(item), str(pkg_dir / item.name))

        if preserved_config is not None:
            try:
                (pkg_dir / "config.yaml").write_bytes(preserved_config)
            except OSError as exc:
                log.warning("Could not restore config.yaml for '%s': %s", name, exc)

        shutil.rmtree(backup_dir, ignore_errors=True)
        log.info("Updated '%s' successfully", name)
        return True
    except OSError as exc:
        log.error("Failed to install update for '%s': %s", name, exc)
        if backup_dir.exists():
            if pkg_dir.exists():
                shutil.rmtree(pkg_dir, ignore_errors=True)
            backup_dir.rename(pkg_dir)
        return False


def _bump_manifest_version(pkg_dir: Path, latest_version: str) -> None:
    """Write *latest_version* into the package's ``plugin.json``/``hook.json``."""
    if not latest_version:
        return
    manifest_file = next(
        (
            pkg_dir / fname
            for fname in ("plugin.json", "hook.json")
            if (pkg_dir / fname).is_file()
        ),
        None,
    )
    if manifest_file is None:
        return
    try:
        with manifest_file.open("r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        manifest["version"] = latest_version
        with manifest_file.open("w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2, ensure_ascii=False)
    except (json.JSONDecodeError, OSError, TypeError) as exc:
        log.warning("Could not update version in manifest: %s", exc)


# ── Tool update check ─────────────────────────────────────────────────

_GITHUB_REPO = "TechnikLey/Tiktok2Mc"
_TOOL_API_URL = f"https://api.github.com/repos/{_GITHUB_REPO}/releases/latest"


def check_tool_update(current_version: str) -> dict[str, Any]:
    """Check the main GitHub repo for a newer tool release.

    ``current_version`` is the local tool version, either a plain semver
    string like ``"1.0.0"`` or with a leading ``v`` (``"v1.0.0"``, matching
    ``core.version.TOOL_VERSION``).  GitHub tags (``v1.0.0``) are stripped
    of the leading ``v`` before comparison.

    Returns a dict with keys matching ``ToolUpdateCheckResponse``.
    """
    current = current_version.lstrip("v")

    result: dict[str, Any] = {
        "current_version": current,
        "latest_version": None,
        "update_available": False,
        "release_url": "",
        "published_at": "",
        "error": None,
    }

    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "application/vnd.github+json",
    }
    req = urllib.request.Request(_TOOL_API_URL, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            release = json.loads(resp.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        result["error"] = str(exc)
        return result

    tag_name = release.get("tag_name", "")
    latest = _extract_version(tag_name)
    if not latest:
        result["error"] = "Could not extract version from release tag"
        return result

    result["latest_version"] = latest
    result["release_url"] = release.get("html_url", "")
    result["published_at"] = release.get("published_at", "")

    try:
        result["update_available"] = version_parse.parse(latest) > version_parse.parse(
            current_version
        )
    except version_parse.InvalidVersion as exc:
        result["error"] = f"Version comparison failed: {exc}"

    return result


# ── Last tool-update result (in-memory) ──────────────────────────────
# ``start.py`` records how the updater process exited here before the
# API is reachable; the GUI reads it afterwards via ``/updates/result``.


_last_update_result: dict[str, Any] | None = None


def set_last_update_result(
    exit_code: int | None,
    *,
    ok: bool,
    message: str | None = None,
    source: str = "startup",
) -> None:
    """Record the outcome of the most recent tool-update run."""
    global _last_update_result
    _last_update_result = {
        "exit_code": exit_code,
        "ok": ok,
        "message": message,
        "source": source,
        "timestamp": time.time(),
    }


def get_last_update_result() -> dict[str, Any] | None:
    """Return the last recorded tool-update result, or ``None``."""
    return _last_update_result


class PackageUpdateChecker:
    """Check and report package update status for plugins and hooks.

    The checker reads registered packages from a registry, queries each
    package's ``update_url``, and compares versions.  The same class
    serves plugins and hooks — both are plain directories with a
    manifest and an ``update_url``.
    """

    def __init__(self) -> None:
        self._last_check: dict[str, dict[str, Any]] = {}

    def check_updates(self, plugins: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Check all plugins that have an ``update_url``.

        ``plugins`` should be a list of ``PluginRegistration`` dicts
        (e.g. from ``registry.list()``).

        Returns a list of dicts suitable for ``PluginUpdateStatus``.
        """
        results: list[dict[str, Any]] = []
        now = time.time()

        for plugin in plugins:
            name = plugin.get("name", "")
            display_name = plugin.get("display_name", name)
            current_version = plugin.get("version", "0.0.0")
            update_url = plugin.get("update_url", "")

            if not update_url:
                continue

            latest_version = _parse_remote_version(update_url)
            update_available = False
            error = None

            if latest_version is None:
                error = "Could not fetch remote version"
            else:
                try:
                    update_available = version_parse.parse(
                        latest_version
                    ) > version_parse.parse(current_version)
                except version_parse.InvalidVersion as exc:
                    error = f"Version comparison failed: {exc}"

            status = {
                "name": name,
                "display_name": display_name,
                "current_version": current_version,
                "latest_version": latest_version,
                "update_available": update_available,
                "update_url": update_url,
                "checked_at": now,
                "error": error,
            }
            self._last_check[name] = dict(status)
            results.append(status)

        return results

    def get_cached_status(self, name: str) -> dict[str, Any] | None:
        """Return the last check result for a package, or ``None``."""
        return self._last_check.get(name)

    def install_update(
        self,
        pkg: dict[str, Any],
        base_dir: Path,
    ) -> bool:
        """Download and install a package (plugin or hook) update.

        Fetches ``update_url``, resolves the download asset, and
        extracts/replaces the package directory under *base_dir*.

        The user's ``config.yaml`` inside the package directory is
        preserved across the update — an archive never overwrites it.
        New/changed schema keys are merged at load time via the
        manifest's ``config_schema`` defaults.

        Returns ``True`` on success.
        """
        name = pkg.get("name", "")
        update_url = pkg.get("update_url", "")

        try:
            name = validate_path_segment(name, kind="package name")
        except UnsafePathNameError as exc:
            log.warning("Refusing package update: %s", exc)
            return False

        if not isinstance(update_url, str) or not update_url.strip():
            log.warning("No valid update_url for '%s'", name)
            return False
        update_url = update_url.strip()

        # The package lives directly under *base_dir*.
        try:
            pkg_dir = resolve_under(base_dir, name)
        except UnsafePathNameError as exc:
            log.warning("Refusing package update: %s", exc)
            return False

        resolved = _resolve_release_asset(update_url, name)
        if resolved is None:
            return False
        assets, target_asset, download_url = resolved

        prepared = _download_and_extract(
            update_url, name, pkg_dir, assets, target_asset, download_url
        )
        if prepared is None:
            return False
        tmp_dir, extract_dir = prepared

        try:
            installed = _replace_package_dir(name, pkg_dir, extract_dir)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        if not installed:
            return False

        _bump_manifest_version(pkg_dir, str(pkg.get("latest_version", "")))
        return True


# Backward-compatible alias — the checker serves plugins and hooks alike.
PluginUpdateChecker = PackageUpdateChecker
