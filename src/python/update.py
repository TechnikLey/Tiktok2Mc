#!/usr/bin/env python3
"""Updater entry point implementing the signed, versioned update state machine."""

# ==================================================
# update.py - Auto-updater for the Streaming Tool (P3a)
# ==================================================
# Omaha-style state machine:
#
#   CHECK → FETCH → VERIFY_SIG → VERIFY_SHA → STAGE → FLIP → PRUNE → NOTIFY
#
# - CHECK      local install version vs. latest GitHub release tag
# - FETCH      download the platform installer (GitHub asset digest)
# - EXTRACT    unpack the installer payload (Windows silent mode /
#              Linux self-extracting shell script)
# - VERIFY_SIG verify the manifest + detached Ed25519 signature embedded
#              in the installer payload (fail closed)
# - VERIFY_SHA GitHub's SHA-256 asset digest, then per-file sha256 against
#              the manifest
# - STAGE      extracted ``app-<ver>/`` directory is verified and moved
#              into the install root (atomically via os.replace)
# - FLIP       atomically repoint ``current.json`` at the new version
#              (pointer carries tool + updater version; ``version.txt`` is
#              only a legacy read fallback, never written by new releases)
# - PRUNE      old ``app-<ver>/`` dirs survive one rollback generation,
#              older ones are removed
# - NOTIFY     progress file for the GUI launcher + ``--auto`` relaunch
#
# The updater never touches running processes (no kill choreography);
# a new version becomes active on the next tool restart through the
# ``current.json`` pointer. Launcher binaries (``start``/``update``) are
# swapped by the launcher on the next boot.
# ==================================================

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import requests
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from packaging import version

from core.checksum import compute_sha256, verify_checksum
from core.crash_manager import get_crash_manager
from core.error_codes import UPDATE_0001
from core.logger import (
    handle_unhandled_exception,
    initialize_logging,
    install_global_exception_hook,
)
from core.paths import get_base_dir, get_runtime_dir
from core.update_engine import manifest as manifest_mod
from core.update_engine import pointer as pointer_mod
from core.update_engine.launch_layout import ensure_launcher_runtime_link
from core.update_engine.migration import extract_version, parse_version_txt
from core.update_exit import (
    EXIT_API_ERROR,
    EXIT_CHECKSUM_MISMATCH,
    EXIT_DOWNLOAD_FAILED,
    EXIT_INSTALL_FAILED,
    EXIT_MISSING_CHECKSUM,
    EXIT_NO_ASSET,
    EXIT_NO_UPDATE,
    EXIT_OK,
    EXIT_SIGNATURE_MISMATCH,
    EXIT_UNEXPECTED,
)
from core.utils import load_config

# The updater verifies release manifests against the public key shipped with
# the code; CI replaces the key material at build time (see build.py). Tests
# override it via the T2M_SIGNING_PUBLIC_KEY environment variable.
try:
    from core.release_keys import RELEASE_SIGNING_PUBLIC_KEY
except ImportError:  # pragma: no cover - built binaries always bundle core
    RELEASE_SIGNING_PUBLIC_KEY = ""

log = initialize_logging(__name__)

if sys.stdout.encoding != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

SUFFIX = ".exe" if sys.platform == "win32" else ".bin"

# ---------------------------------------------------------------------------
# Exit codes — one code per failure class so ``start.py`` and the dashboard
# can report precisely *why* an update did not happen. ``5`` is deliberately
# kept as the benign "nothing to do" code (start.py treats it as "continue").
# Defined centrally in core.update_exit (shared with start.py).
# ---------------------------------------------------------------------------

# API request hardening: a transient DNS/network/HTTP blip must not abort
# an update run. Retry the version check a few times with backoff before
# giving up (403 rate-limit is handled immediately and never retried).
_MAX_API_ATTEMPTS = 3
_API_RETRY_DELAY_SECONDS = 2

# ---------------------------------------------------------------------------
# Sentinel globals — set by _init() when run as script, or patched by tests.
# ---------------------------------------------------------------------------
BASE_DIR = None
TEMP_DIR = None
START_FILE = None
UPDATE_STATUS_FILE = None
AUTO_MODE = False
cfg = {}
GITHUB_TOKEN = None
HEADERS_API = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "Streaming-Tool-Updater",
}
HEADERS_ASSET = {
    "Accept": "application/octet-stream",
    "User-Agent": "Streaming-Tool-Updater",
}
SIGNING_PUBLIC_KEY = ""


# ---------------------------------------------------------------------------
def wait_for_key(msg="Press Enter to exit..."):
    """Wait for Enter unless running in automatic (``--auto``) mode."""
    if not AUTO_MODE:
        try:
            input(msg)
        except EOFError:
            log.info("\nNo input available.")


def _init():
    """Initialize paths, config, HTTP headers and signing key for the updater.

    Exits with status 1 when the config cannot be loaded. On Linux without
    root, it either exits or warns depending on TTY availability and
    ``show_sudo_warning``. Test-only environment variables may override the
    update source and signing key."""

    global \
        BASE_DIR, \
        TEMP_DIR, \
        START_FILE, \
        UPDATE_STATUS_FILE, \
        AUTO_MODE, \
        cfg, \
        GITHUB_TOKEN, \
        HEADERS_API, \
        HEADERS_ASSET, \
        SIGNING_PUBLIC_KEY, \
        API_URL
    BASE_DIR = get_base_dir()
    TEMP_DIR = (BASE_DIR / "_update_tmp").resolve()
    START_FILE = (BASE_DIR / f"start{SUFFIX}").resolve()
    UPDATE_STATUS_FILE = (get_runtime_dir() / "update_status.json").resolve()
    AUTO_MODE = "--auto" in sys.argv
    try:
        cfg = load_config((BASE_DIR / "config" / "config.yaml").resolve())
    except (FileNotFoundError, ValueError, RuntimeError) as e:
        log.error("%s", e)
        wait_for_key()
        sys.exit(1)
    if sys.platform != "win32" and cfg.get("show_sudo_warning", True):
        if os.geteuid() != 0:
            if sys.stdin.isatty():
                log.error(
                    "The updater requires root privileges on Linux to replace\n"
                    "application files and set executable permissions.\n"
                    "\n"
                    "Start with: sudo ./update.bin\n"
                    "Or let the GUI handle updates (it elevates automatically)."
                )
                wait_for_key()
                sys.exit(1)
            else:
                log.warning(
                    "Not running as root (no TTY). Continuing anyway — "
                    "updates may fail if file replacement requires elevated "
                    "permissions. Set show_sudo_warning: false in config to "
                    "suppress this warning."
                )
    GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN") or cfg.get("github_token")
    HEADERS_API = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Streaming-Tool-Updater",
    }
    HEADERS_ASSET = {
        "Accept": "application/octet-stream",
        "User-Agent": "Streaming-Tool-Updater",
    }
    if GITHUB_TOKEN:
        HEADERS_API["Authorization"] = f"token {GITHUB_TOKEN}"
        HEADERS_ASSET["Authorization"] = f"token {GITHUB_TOKEN}"

    # Test-only hook: point the updater at a GitHub-compatible local mock
    # server (see tools/update_test/). Production never sets this variable,
    # so the default hardcoded GitHub URL is used unchanged.
    API_URL = os.environ.get("TIKTOK2MC_UPDATE_SOURCE") or API_URL

    # Test-only hook (mirrors TIKTOK2MC_UPDATE_SOURCE): test key for the
    # manifest signature. Production binaries verify against the public key
    # embedded below; the E2E harness runs the *compiled* updater and needs
    # its own per-test key.
    SIGNING_PUBLIC_KEY = (
        os.environ.get("T2M_SIGNING_PUBLIC_KEY") or RELEASE_SIGNING_PUBLIC_KEY
    )


# ---------------------------------------------------------------------------
# Release source (single source of truth: the GitHub repo coordinates).
# ---------------------------------------------------------------------------
GITHUB_USER = "TechnikLey"
GITHUB_REPO = "Tiktok2Mc"
API_URL = f"https://api.github.com/repos/{GITHUB_USER}/{GITHUB_REPO}/releases/latest"

MANIFEST_ASSET = "manifest.json"
SIG_ASSET = "manifest.json.sig"


# =========================
# Helper functions
# =========================
def get_local_tool_version(root: Path) -> str:
    """Return the locally installed tool version.

    Resolution: ``current.json`` ``tool_version`` (versioned layout) →
    ``version.txt`` (legacy/migrated layouts) → ``0.0.0``.
    """
    pointer = pointer_mod.read_pointer(root)
    if pointer is not None:
        return pointer.tool_version
    versions = parse_version_txt(root / "version.txt")
    return versions["tool"]


def download_with_progress(url, target):
    """Stream ``url`` to ``target`` while reporting download progress.

    Progress is written to stdout and, best effort, to the GUI status file.
    Raises the underlying request or filesystem error on failure."""

    target = Path(target) if isinstance(target, str) else target
    with requests.get(url, headers=HEADERS_ASSET, stream=True) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length", 0) or 0)
        done = 0
        with target.open("wb") as f:
            for chunk in r.iter_content(8192):
                if chunk:
                    f.write(chunk)
                    done += len(chunk)
                    if total:
                        percent = done / total * 100
                        sys.stdout.write(f"\r>> Downloading: {percent:5.1f}%")
                        sys.stdout.flush()
                        _write_update_status("downloading", progress=round(percent, 1))
                    else:
                        _write_update_status("downloading", message="Downloading")
    log.info("\nDownload complete.")


def _safe_extract_tar_stream(t: tarfile.TarFile, dest: Path) -> None:
    """Extract a tar stream after rejecting entries outside ``dest``.

    Raises:
        ValueError: If an archive member would escape the destination
            (path traversal protection)."""

    resolved_dest = dest.resolve()
    for member in t.getmembers():
        target = (dest / member.name).resolve()
        if not target.is_relative_to(resolved_dest):
            raise ValueError(f"Path traversal attempt: {member.name}")
    t.extractall(dest)


def safe_extract_tar(tar_path: Path, dest: Path) -> None:
    """Extract a gzipped tar after rejecting entries outside ``dest``.

    Kept for callers that have a standalone archive; the updater itself
    opens the payload embedded in the Linux installer as a stream.

    Raises:
        ValueError: If an archive member would escape the destination
            (path traversal protection)."""

    with tarfile.open(tar_path, "r:gz") as t:
        _safe_extract_tar_stream(t, dest)


# =========================
# Update progress reporting (GUI launcher feedback)
# =========================
def _write_update_status(phase, progress=None, message=""):
    """Best-effort progress report for the GUI launcher.

    Writes JSON to ``core/runtime/update_status.json`` which ``gui.py``
    exposes to the launcher page via ``LauncherAPI.get_update_status()``.
    All failures are swallowed — progress reporting must never break an
    update in progress.
    """
    if UPDATE_STATUS_FILE is None:
        return
    try:
        UPDATE_STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        data = {"phase": phase, "progress": progress, "message": message}
        UPDATE_STATUS_FILE.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def _clear_update_status():
    """Remove any stale progress file (best-effort)."""
    if UPDATE_STATUS_FILE is None:
        return
    try:
        if UPDATE_STATUS_FILE.exists():
            UPDATE_STATUS_FILE.unlink()
    except OSError:
        pass


def _relaunch_tool_after_update() -> bool:
    """Relaunch ``start.exe`` after a successful update.

    With the P3a pointer design the running processes are never touched, so
    a relaunch is purely a convenience for ``--auto`` mode: the launcher
    boots into the version the pointer now names. No-op outside ``--auto``
    mode (manual runs keep the interactive prompt).  Returns ``True`` when
    the relaunch was launched successfully.
    """
    if not AUTO_MODE:
        return True
    try:
        cmd = [str(START_FILE)]
        if sys.platform == "win32":
            subprocess.Popen(
                cmd,
                creationflags=subprocess.CREATE_NO_WINDOW,
                close_fds=True,
            )
        else:
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        log.info("[OK] Application relaunched.")
        return True
    except OSError as exc:
        log.warning("[WARN] Could not relaunch the application: %s", exc)
        return False


# =========================
# Steps
# =========================
def _step_check(root: Path) -> tuple[str, dict]:
    """CHECK: fetch the latest release info and compare versions."""
    log.info("[..] Checking for new version via GitHub...")
    release = None
    api_error: requests.exceptions.RequestException | None = None
    for attempt in range(1, _MAX_API_ATTEMPTS + 1):
        try:
            response = requests.get(API_URL, headers=HEADERS_API, timeout=10)
            if response.status_code == 403:
                if "rate limit" in response.text.lower():
                    log.error("[FAIL] GitHub API rate limit exceeded.")
                    log.info("To increase the limit, set a GitHub token:")
                    log.info("  - Environment variable: set GITHUB_TOKEN=your_token")
                    log.info("  - Or in config.yaml: github_token: your_token")
                    log.info("Create a token at: https://github.com/settings/tokens")
                else:
                    log.error("[FAIL] API error: 403 Forbidden")
                wait_for_key()
                _write_update_status(
                    "error",
                    message="Update server rejected the request (HTTP 403).",
                )
                sys.exit(EXIT_API_ERROR)
            response.raise_for_status()
            release = response.json()
            break
        except requests.exceptions.RequestException as e:
            api_error = e
            if attempt < _MAX_API_ATTEMPTS:
                log.warning(
                    "[..] Update server unreachable (attempt %d/%d): %s — retrying...",
                    attempt,
                    _MAX_API_ATTEMPTS,
                    e,
                )
                time.sleep(_API_RETRY_DELAY_SECONDS * attempt)
    if release is None:
        log.error("[FAIL] API error: %s", api_error)
        wait_for_key()
        _write_update_status("error", message="Could not reach the update server.")
        sys.exit(EXIT_API_ERROR)

    online_tag = release["tag_name"]
    online_tool_v = extract_version(online_tag)
    local_tool_v = get_local_tool_version(root)

    if not (version.parse(online_tool_v) > version.parse(local_tool_v)):
        log.info("Tool is up to date (%s).", local_tool_v)
        wait_for_key()
        _clear_update_status()
        sys.exit(EXIT_NO_UPDATE)

    if "beta" in online_tag.lower():
        if AUTO_MODE:
            _clear_update_status()
            sys.exit(EXIT_NO_UPDATE)  # skip beta in auto mode
        try:
            choice = input(
                f"[!] Beta version {online_tag} available. Install? (y/N): "
            ).lower()
        except EOFError:
            choice = "n"
        if choice != "y":
            _clear_update_status()
            sys.exit(EXIT_NO_UPDATE)
    return online_tool_v, release


def _select_asset(release: dict) -> tuple[dict | None, str]:
    """Pick the platform installer asset and its local file name.

    Windows releases publish an ``.exe`` setup, Linux releases a
    self-extracting ``.sh`` script. The installer carries the signed
    release manifest and payload, so no separate assets are selected.
    """
    if sys.platform == "win32":
        suffix = ".exe"
        platform = "windows"
        local_name = "installer.exe"
    else:
        suffix = ".sh"
        platform = "linux"
        local_name = "installer.sh"

    candidates = [
        a
        for a in release.get("assets", [])
        if str(a.get("name", "")).lower().endswith(suffix)
        and platform in str(a.get("name", "")).lower()
    ]
    asset = next(
        (a for a in candidates if "setup" in a["name"].lower()),
        candidates[0] if candidates else None,
    )
    return asset, local_name


def _step_fetch(release: dict) -> tuple[Path, dict]:
    """FETCH: download the platform installer.

    Returns ``(installer_path, installer_asset)``. The signed manifest and
    payload are extracted from the installer afterwards; the asset's
    ``digest`` field supplies GitHub's SHA-256 check.
    """
    _write_update_status("downloading", progress=0)
    log.info("[>>] Downloading installer...")
    asset, local_name = _select_asset(release)
    if not asset:
        log.error("[FAIL] No matching installer asset found for this platform.")
        _write_update_status("error", message="No update file found for this platform.")
        sys.exit(EXIT_NO_ASSET)

    if TEMP_DIR.exists():
        shutil.rmtree(TEMP_DIR, ignore_errors=True)
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    installer_path = TEMP_DIR / local_name
    try:
        download_with_progress(asset["url"], installer_path)
    except requests.exceptions.RequestException as e:
        log.error("[FAIL] Download failed: %s", e)
        if TEMP_DIR.exists():
            shutil.rmtree(TEMP_DIR, ignore_errors=True)
        wait_for_key()
        _write_update_status("error", message="Download failed.")
        sys.exit(EXIT_DOWNLOAD_FAILED)

    return installer_path, asset


def _verify_signature(manifest_raw: bytes, sig_raw: bytes) -> dict:
    """VERIFY_SIG: fail closed unless the manifest is validly signed."""
    try:
        public_key = Ed25519PublicKey.from_public_bytes(
            bytes.fromhex(SIGNING_PUBLIC_KEY)
        )
    except ValueError:
        log.error("[FAIL] No valid signing public key configured; cannot update.")
        wait_for_key()
        _write_update_status("error", message="Updater is missing its signing key.")
        sys.exit(EXIT_SIGNATURE_MISMATCH)

    if not manifest_mod.verify_signature(manifest_raw, sig_raw, public_key):
        log.error("[FAIL] Manifest signature verification failed — rejecting update.")
        if TEMP_DIR.exists():
            shutil.rmtree(TEMP_DIR, ignore_errors=True)
        wait_for_key()
        _write_update_status(
            "error",
            message="Manifest signature verification failed — update rejected.",
        )
        sys.exit(EXIT_SIGNATURE_MISMATCH)

    try:
        manifest = manifest_mod.parse_manifest_bytes(manifest_raw)
    except manifest_mod.ManifestError as exc:
        log.error("[FAIL] Manifest payload invalid: %s", exc)
        wait_for_key()
        _write_update_status("error", message="Release manifest is invalid.")
        sys.exit(EXIT_SIGNATURE_MISMATCH)
    log.info(
        "[OK] Manifest signature verified (tool %s, %d files)",
        manifest.tool_version,
        len(manifest.files),
    )
    return manifest.to_dict()


def _verify_installer_checksum(installer_path: Path, asset: dict) -> None:
    """Transport integrity: verify GitHub's SHA-256 digest for the asset.

    GitHub computes an immutable ``digest`` for every release asset and
    exposes it as ``sha256:<hex>`` in the release API. Older GitHub
    Enterprise versions may omit it; updates then fail closed with
    ``EXIT_MISSING_CHECKSUM`` instead of accepting an unverified installer.
    """
    raw_digest = str(asset.get("digest") or "").strip()
    digest = raw_digest[7:] if raw_digest.lower().startswith("sha256:") else raw_digest
    digest = digest.lower()
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        log.error("[FAIL] Release asset has no valid SHA-256 digest. Aborting update.")
        if TEMP_DIR.exists():
            shutil.rmtree(TEMP_DIR, ignore_errors=True)
        _write_update_status(
            "error", message="The release does not provide a SHA-256 digest."
        )
        sys.exit(EXIT_MISSING_CHECKSUM)

    if not verify_checksum(installer_path, digest):
        log.error("[FAIL] Downloaded installer checksum does not match expected value.")
        if TEMP_DIR.exists():
            shutil.rmtree(TEMP_DIR, ignore_errors=True)
        _write_update_status(
            "error", message="Checksum verification failed - file may be corrupted."
        )
        sys.exit(EXIT_CHECKSUM_MISMATCH)
    log.info("[OK] Installer SHA-256 digest verified.")


def _extract_windows_installer(installer_path: Path, dest: Path) -> None:
    """Run the NSIS installer in extract-only mode into ``dest``.

    The installer honours ``T2M_EXTRACT_DIR`` and skips shortcuts, registry
    writes and the uninstaller in that mode. It runs at the current user's
    privilege level (the production installer is per-user), so no UAC
    prompt appears during an update.
    """
    env = os.environ.copy()
    env["T2M_EXTRACT_DIR"] = str(dest)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [str(installer_path), "/S"],
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
            creationflags=creationflags,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Could not run the installer: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise ValueError(
            f"Installer exited with code {proc.returncode}"
            + (f": {detail}" if detail else "")
        )


def _extract_linux_installer(installer_path: Path, dest: Path) -> None:
    """Extract the tar payload embedded after ``__ARCHIVE_BELOW__``."""
    marker = b"__ARCHIVE_BELOW__"
    with open(installer_path, "rb") as script:
        for line in script:
            if line.strip() == marker:
                break
        else:
            raise ValueError("Linux installer payload marker is missing")
        with tarfile.open(fileobj=script, mode="r:gz") as archive:
            _safe_extract_tar_stream(archive, dest)


def _extract_installer(installer_path: Path) -> Path:
    """Extract the installer payload and locate its content root."""
    log.info("[..] Extracting installer payload...")
    _write_update_status("installing", message="Extracting package")
    content_root = TEMP_DIR / "payload"
    if content_root.exists():
        shutil.rmtree(content_root, ignore_errors=True)
    content_root.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "win32":
            _extract_windows_installer(installer_path, content_root)
        else:
            _extract_linux_installer(installer_path, content_root)
    except (ValueError, OSError, tarfile.TarError) as exc:
        log.error("[FAIL] Extraction failed: %s", exc)
        if TEMP_DIR.exists():
            shutil.rmtree(TEMP_DIR, ignore_errors=True)
        wait_for_key()
        _write_update_status(
            "error", message="Extraction failed - installer may be corrupted."
        )
        sys.exit(EXIT_INSTALL_FAILED)

    # The installer may carry its content directly or inside one wrapper
    # directory; the pointer file at the content root identifies it.
    if (content_root / "current.json").exists() or (
        content_root / "version.txt"
    ).exists():
        return content_root
    for child in sorted(content_root.iterdir()):
        if child.is_dir() and (
            (child / "current.json").exists() or (child / "version.txt").exists()
        ):
            return child
    return content_root


def _load_payload_manifest(content_root: Path) -> tuple[bytes, bytes]:
    """Read the signed manifest and detached signature from the payload."""
    manifest_path = content_root / MANIFEST_ASSET
    sig_path = content_root / SIG_ASSET
    if not manifest_path.is_file():
        log.error("[FAIL] Installer payload does not contain %s.", MANIFEST_ASSET)
        _write_update_status("error", message="Release manifest is missing.")
        sys.exit(EXIT_NO_ASSET)
    if not sig_path.is_file():
        log.error("[FAIL] Installer payload does not contain %s.", SIG_ASSET)
        _write_update_status("error", message="Manifest signature is missing.")
        sys.exit(EXIT_SIGNATURE_MISMATCH)
    return manifest_path.read_bytes(), sig_path.read_bytes()


def _verify_files(content_root: Path, manifest: dict) -> None:
    """Per-file sha256 verification against the (signed) manifest."""
    try:
        manifest_obj = manifest_mod.Manifest.from_dict(manifest)
    except (
        manifest_mod.ManifestError
    ) as exc:  # pragma: no cover - _verify_signature parsed it already
        log.error("[FAIL] Manifest payload invalid: %s", exc)
        wait_for_key()
        _write_update_status("error", message="Release manifest is invalid.")
        sys.exit(EXIT_SIGNATURE_MISMATCH)

    failing = manifest_mod.verify_files(content_root, manifest_obj)
    if failing:
        log.error(
            "[FAIL] %d packaged file(s) failed checksum verification: %s",
            len(failing),
            ", ".join(failing[:8]),
        )
        if TEMP_DIR.exists():
            shutil.rmtree(TEMP_DIR, ignore_errors=True)
        wait_for_key()
        _write_update_status(
            "error", message="Verification failed — packaged files are corrupted."
        )
        sys.exit(EXIT_CHECKSUM_MISMATCH)


def _step_stage(
    content_root: Path, manifest: dict
) -> tuple[Path, pointer_mod.AppPointer | None]:
    """STAGE: move the verified app dir into the install root.

    Args:
        content_root: Extracted package root containing ``app-<version>/``.
        manifest: Verified release manifest (uses ``tool_version``).

    Returns:
        ``(app_dir, old_pointer)`` where ``old_pointer`` is the pointer that
        was active before staging, or ``None`` on a first install.

    Raises:
        SystemExit: With an ``EXIT_*`` code when the package layout is invalid
            or the staged directory cannot be moved into place.
    """
    app_dir_name = f"app-{manifest['tool_version']}"
    staged_app_dir = content_root / app_dir_name
    if not staged_app_dir.is_dir():
        log.error(
            "[FAIL] Staged content is missing its app directory (%s).", app_dir_name
        )
        wait_for_key()
        _write_update_status(
            "error", message="Package layout is unexpected — no app directory."
        )
        sys.exit(EXIT_INSTALL_FAILED)

    old_pointer = pointer_mod.read_pointer(BASE_DIR)
    if old_pointer is not None and old_pointer.active_app_dir == app_dir_name:
        # Guard: never stage the currently active version over itself.
        log.info("[..] Version %s is already active — nothing to do.", app_dir_name)
        _clear_update_status()
        sys.exit(EXIT_OK)

    final_app_dir = BASE_DIR / app_dir_name
    if final_app_dir.exists():
        # Leftover from an interrupted previous run (or a re-download of the
        # same version after a crash) — it is not active, wipe it.
        log.warning("Removing stale app dir before staging: %s", final_app_dir.name)
        shutil.rmtree(final_app_dir, ignore_errors=True)

    log.info("[>>] Staging %s...", app_dir_name)
    last_exc: OSError | None = None
    for attempt in range(5):
        try:
            os.replace(staged_app_dir, final_app_dir)
            last_exc = None
            break
        except OSError as exc:
            # Antivirus/indexers can briefly hold freshly extracted files on
            # Windows. Retry a few times before declaring the install failed.
            last_exc = exc
            if attempt < 4:
                time.sleep(0.5)
    if last_exc is not None:
        log.error("[FAIL] Could not move staged app dir: %s", last_exc)
        wait_for_key()
        _write_update_status(
            "error",
            message="Could not install the update (files locked or read-only?).",
        )
        sys.exit(EXIT_INSTALL_FAILED)
    return final_app_dir, old_pointer


def _flip_pointer(
    app_dir: Path,
    old_pointer: pointer_mod.AppPointer | None,
    manifest: dict,
    manifest_sha256: str,
) -> None:
    """FLIP: atomically point ``current.json`` at the new version."""
    previous = None
    if old_pointer is not None and old_pointer.active_app_dir != app_dir.name:
        previous = old_pointer.active_app_dir
    pointer_mod.write_pointer(
        BASE_DIR,
        pointer_mod.AppPointer(
            active_app_dir=app_dir.name,
            tool_version=manifest["tool_version"],
            updater_version=manifest.get("updater_version") or None,
            installed_at_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            manifest_sha256=manifest_sha256,
            previous_app_dir=previous,
        ),
    )
    log.info("[OK] Pointer now active: %s", app_dir.name)


def _remove_legacy_version_file() -> None:
    """Drop the stale ``version.txt`` once the pointer owns version state.

    Old flat installs may still carry the file; leaving it behind would keep
    contradictory version data at the install root. Failures are non-fatal:
    readers prefer ``current.json`` and the file is harmless when unreadable.
    """
    legacy = BASE_DIR / "version.txt"
    try:
        legacy.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("Could not remove legacy version.txt: %s", exc)


def _swap_launcher_binaries(content_root: Path) -> None:
    """Stage updated root launcher binaries next to their installed ones.

    ``start``/``update`` stay at the install root across version flips and
    are swapped by the launcher at the next boot, so they are written to
    ``<name>_new`` and never override a running binary.
    """
    for name in (f"start{SUFFIX}", f"update{SUFFIX}"):
        source = content_root / name
        if not source.is_file():
            continue
        target = BASE_DIR / name
        pending = BASE_DIR / (name[: -len(SUFFIX)] + f"_new{SUFFIX}")
        if target.is_file() and compute_sha256(source) == compute_sha256(target):
            if pending.is_file():
                try:
                    pending.unlink()
                except OSError:
                    pass  # next run re-checks
            continue
        try:
            shutil.copy2(source, pending)
            if sys.platform != "win32":
                os.chmod(pending, 0o755)
            log.info("[>>] Queued launcher update: %s", pending.name)
        except OSError as exc:
            # A refusal to overwrite the launcher must not abort the app
            # update; the pointer already names the new program version.
            log.warning("Could not queue %s: %s", pending.name, exc)


def _step_prune(app_dir_name: str) -> list[str]:
    """PRUNE: keep the newest rollback generation, drop older dirs."""
    keep_previous = pointer_mod.read_pointer(BASE_DIR)
    previous = keep_previous.previous_app_dir if keep_previous is not None else None
    removed = pointer_mod.prune_versions(BASE_DIR, app_dir_name, previous)
    if removed:
        log.info("[OK] Pruned old version dirs: %s", ", ".join(removed))
    return removed


def _cleanup_temp() -> None:
    """Remove the updater's temporary directory, ignoring errors."""
    if TEMP_DIR and TEMP_DIR.exists():
        shutil.rmtree(TEMP_DIR, ignore_errors=True)


# =========================
# Main update process
# =========================
def run_update():
    # Clear any stale progress report from a previous run, then report a
    # fresh "checking" status so the GUI launcher can show progress.
    """Run the complete update flow from version check to relaunch.

    Steps: check, fetch, verify signature and checksums, stage, atomically flip
    the version pointer, prune old versions, swap launcher binaries, update the
    legacy version file and notify the GUI. A legacy ``--resume`` argument is
    accepted and ignored because the flow is idempotent."""

    _clear_update_status()
    _write_update_status("checking")

    # Legacy argument from the pre-P3a self-update chain — the new flow has
    # no resume; the full state machine is idempotent, just run it.
    if "--resume" in sys.argv:
        log.info("[>] Legacy --resume argument ignored; running full update flow.")

    root = BASE_DIR

    # 1) CHECK
    _online_tool_v, release = _step_check(root)

    _write_update_status("downloading", progress=0)
    # 2) FETCH
    installer_path, installer_asset = _step_fetch(release)

    # 3) VERIFY_SHA (transport) + extract the embedded payload
    _verify_installer_checksum(installer_path, installer_asset)
    content_root = _extract_installer(installer_path)
    manifest_raw, sig_raw = _load_payload_manifest(content_root)
    manifest_sha256 = hashlib.sha256(manifest_raw).hexdigest()

    # 4) VERIFY_SIG + per-file content checks
    manifest = _verify_signature(manifest_raw, sig_raw)
    _verify_files(content_root, manifest)

    # 5) STAGE
    _write_update_status("installing", message="Installing update")
    app_dir, old_pointer = _step_stage(content_root, manifest)

    # 6) FLIP
    _flip_pointer(app_dir, old_pointer, manifest, manifest_sha256)
    # Root launcher binaries must find the newly active version's _internal.
    ensure_launcher_runtime_link(root, app_dir)
    _remove_legacy_version_file()

    # 7) PRUNE
    _step_prune(app_dir.name)

    # Launcher binaries ride along in the same package (swapped next boot).
    _swap_launcher_binaries(content_root)

    # Installed version state lives only in ``current.json`` now; the
    # pointer was written above with tool + updater version from the manifest.

    # 8) NOTIFY
    _cleanup_temp()
    relaunched = _relaunch_tool_after_update()
    if relaunched:
        _write_update_status("done")
    else:
        _write_update_status(
            "error",
            message="Update installed, but the system could not be restarted automatically.",
        )

    log.info("\nUpdate complete.")
    wait_for_key()

    sys.exit(EXIT_OK)


if __name__ == "__main__":
    install_global_exception_hook("update")
    crash_mgr = get_crash_manager()
    try:
        _init()
        run_update()
    except KeyboardInterrupt:
        log.info("Update interrupted by user.")
    except Exception as exc:  # top-level boundary: report via crash manager and exit
        _write_update_status("error", message="Unexpected error while updating.")
        crash_mgr.report_exception(
            UPDATE_0001, exc=exc, context_info={"detail": "Update process failed"}
        )
        handle_unhandled_exception("update")
        sys.exit(EXIT_UNEXPECTED)
