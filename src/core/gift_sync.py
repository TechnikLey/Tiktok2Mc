"""Automatic gift catalog synchronization (TikTok gift ID → name database).

The gift catalog (``gifts.json``: ``name`` / ``coins`` / ``id`` entries)
powers the trigger editor's gift dropdown and the actions-parse context.
The shipped catalog is a static snapshot and drifts as TikTok adds or
renames gifts. This module keeps it current:

- **Primary source:** the official live-gift endpoint TikTok's own web
  client uses (``webcast.tiktok.com/webcast/gift/list/``) — the same
  endpoint the TikTokLive library hits. No auth or signature required;
  the full browser-like parameter set is needed (minimal requests may
  return an empty body on some edges).
- **Fallback source:** the ``antiops/tiktok-trending-data`` GitHub
  mirror of the same data (independent availability risk: a third-party
  scraper, freshness depends on its update schedule).

Update semantics (user decision, 2026-11-01): the fetched catalog
**overwrites** the runtime file completely (``core/gifts.json``) — the
factory template (``defaults/gifts.json``) is never touched, so the
shipped baseline always remains as fallback. A centralized backup of the
previous catalog is created before overwriting (best-effort).

Alongside the catalog, missing gift icons are downloaded from the CDN URLs
in the fetched entries into the gift-picture directory served by the API.
Release builds do not bundle gift pictures, so every icon is fetched on
first start (in the background via :mod:`core.api.gift_image_loader`).
Icon downloads are best-effort and never fail a catalog sync.

The catalog file is a *runtime artifact* by design: the actions route
already resolves ``core/gifts.json`` with a ``defaults/gifts.json``
fallback, so visuals/consumers need no changes.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from logging import Logger, getLogger
from pathlib import Path
from urllib.parse import urlparse

import requests

from core.degraded import report_degraded
from core.error_codes import CONFIG_0009

# NOTE: plain stdlib logger — no filesystem work at import time (tests).
log: Logger = getLogger(__name__)


class GiftSyncError(RuntimeError):
    """Raised when no configured source could provide a gift catalog."""


OFFICIAL_URL = "https://webcast.tiktok.com/webcast/gift/list/"
OFFICIAL_PARAMS = {
    "aid": "1988",
    "app_language": "en-US",
    "app_name": "tiktok_web",
    "browser_language": "en-US",
    "browser_name": "Mozilla",
    "browser_online": "true",
    "browser_platform": "Win32",
    "browser_version": "5.0 (Windows NT 10.0; Win64; x64)",
    "channel": "tiktok_web",
    "cookie_enabled": "true",
    "device_platform": "web_pc",
    "region": "US",
    "tz_name": "UTC",
    "webcast_language": "en-US",
}
OFFICIAL_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Encoding": "gzip",
    "Referer": "https://www.tiktok.com/",
}

FALLBACK_URL = (
    "https://raw.githubusercontent.com/antiops/tiktok-trending-data/"
    "main/live-gift-details.json"
)

_SYNC_ATTEMPTS = 3
_RETRY_DELAY_SECONDS = 2.0
_ALLOWED_IMAGE_HOSTS = ("tiktokcdn.com", "tiktokcdn-us.com")
_MAX_IMAGE_BYTES = 5 * 1024 * 1024
_IMAGE_WORKERS = 8


# ---------------------------------------------------------------------------
# Fetchers — each returns a raw list of gift entries or raises GiftSyncError.
# ---------------------------------------------------------------------------
def fetch_official_gifts(timeout: float = 20.0) -> list[dict]:
    """Fetch and unwrap the official ``webcast/gift/list`` response.

    Retries a few times: some TikTok edges return HTTP 200 with an empty
    body intermittently.
    """
    import time

    last_error = "unknown error"
    for attempt in range(1, _SYNC_ATTEMPTS + 1):
        try:
            response = requests.get(
                OFFICIAL_URL,
                params=OFFICIAL_PARAMS,
                headers=OFFICIAL_HEADERS,
                timeout=timeout,
            )
            response.raise_for_status()
            if not response.content:
                # Observed edge behavior: HTTP 200 with an empty body.
                last_error = "official endpoint returned an empty body"
                log.debug("Gift catalog fetch: %s (attempt %d)", last_error, attempt)
            else:
                payload = response.json()
                gifts = (payload.get("data") or {}).get("gifts")
                if isinstance(gifts, list) and gifts:
                    return gifts
                last_error = "official endpoint payload has no gift list"
        except (requests.RequestException, ValueError) as exc:
            last_error = str(exc)
            log.debug("Gift catalog fetch failed (attempt %d): %s", attempt, exc)
        if attempt < _SYNC_ATTEMPTS:
            time.sleep(_RETRY_DELAY_SECONDS)
    raise GiftSyncError(f"Official gift endpoint failed: {last_error}")


def fetch_fallback_gifts(timeout: float = 20.0) -> list[dict]:
    """Fetch the antiops GitHub mirror (same data, third-party source)."""
    try:
        response = requests.get(FALLBACK_URL, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise GiftSyncError(f"Fallback gift mirror failed: {exc}") from exc
    # The mirror has changed shape over time: current format is a
    # top-level list; accept the official ``data.gifts`` shape as well.
    if isinstance(payload, list):
        gifts = payload
    elif isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        gifts = payload["data"].get("gifts")
    else:
        gifts = None
    if not isinstance(gifts, list) or not gifts:
        raise GiftSyncError("Fallback gift mirror: unexpected / no gift list")
    return gifts


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------
def normalize_entries(raw_entries: list) -> list[dict]:
    """Convert source entries into catalog rows ``{name, coins, id}``.

    Skips entries without an integer id or a non-empty name; later
    duplicates of the same id win (sources keep the last definition).
    Output is deterministically sorted by ``(coins, name, id)``.
    """
    catalog: dict[int, dict] = {}
    for entry in raw_entries:
        if not isinstance(entry, dict):
            continue
        raw_id = entry.get("id")
        if not isinstance(raw_id, (int, float, str, bytes)):
            continue
        try:
            gift_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        try:
            coins = int(entry.get("diamond_count") or entry.get("coins") or 0)
        except (TypeError, ValueError):
            coins = 0
        catalog[gift_id] = {"name": name, "coins": coins, "id": gift_id}
    return sorted(
        catalog.values(), key=lambda g: (g["coins"], g["name"].lower(), g["id"])
    )


def normalize_gift_name(name: str) -> str:
    """Normalise a gift display name for image filename matching.

    Lowercases, treats underscores and punctuation as spaces, and collapses
    repeated whitespace. Shared with
    :func:`core.api.routes.actions._normalize_name` and kept identical to
    ``tools/check_gift_assets.py``.

    Args:
        name: Gift display name or image filename stem.

    Returns:
        The normalised name (empty string when no alphanumeric characters remain).
    """
    name = name.lower().strip()
    name = name.replace("_", " ")
    name = re.sub(r"[^a-z0-9\s]", " ", name)
    name = re.sub(r"\s+", " ", name)
    return name.strip()


def _is_allowed_image_url(url: str) -> bool:
    """Return ``True`` for HTTPS URLs on TikTok's gift-icon CDN hosts."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and any(
        host == domain or host.endswith(f".{domain}") for domain in _ALLOWED_IMAGE_HOSTS
    )


def extract_image_urls(entry: dict) -> list[str]:
    """Collect allowed CDN icon URLs from a raw gift entry.

    Prefers ``icon``, then ``image``, then ``preview_image``; duplicate URLs
    are removed while preserving order. Non-CDN and non-HTTPS URLs are ignored.

    Args:
        entry: A raw gift dict from the official or fallback source.

    Returns:
        Ordered list of downloadable image URLs (possibly empty).
    """
    urls: list[str] = []
    seen: set[str] = set()
    for key in ("icon", "image", "preview_image"):
        media = entry.get(key)
        if not isinstance(media, dict):
            continue
        candidates = media.get("url_list")
        if not isinstance(candidates, list):
            continue
        for url in candidates:
            if isinstance(url, str) and url not in seen and _is_allowed_image_url(url):
                seen.add(url)
                urls.append(url)
    return urls


def _detect_image_extension(content: bytes) -> str | None:
    """Return the file extension matching the image's magic bytes, or ``None``."""
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return ".webp"
    if content.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    return None


def _existing_image_stems(pictures_dir: Path) -> dict[str, Path]:
    """Map normalised stems of existing picture files to their paths.

    PNG files take precedence when several extensions share a normalised stem.
    """
    from core.paths import GIFT_IMAGE_EXTENSIONS

    existing: dict[str, Path] = {}
    for path in sorted(
        pictures_dir.iterdir(),
        key=lambda p: (p.suffix.lower() != ".png", p.name),
    ):
        if not path.is_file() or path.suffix.lower() not in GIFT_IMAGE_EXTENSIONS:
            continue
        stem = normalize_gift_name(path.stem)
        if stem:
            existing.setdefault(stem, path)
    return existing


def _seed_legacy_gift_images(pictures_dir: Path) -> int:
    """Copy images from legacy bundled locations into the persistent dir.

    Avoids a one-time full re-download when updating from a release that
    bundled ``gifts_picture`` inside ``app-<ver>/`` or shipped them in the
    versioned assets payload.

    Args:
        pictures_dir: Persistent target directory.

    Returns:
        Number of files copied.
    """
    from core.paths import GIFT_IMAGE_EXTENSIONS, get_active_app_dir, get_root_dir

    target = pictures_dir.resolve()
    candidates: list[Path] = []
    try:
        active = get_active_app_dir()
    except Exception:  # noqa: BLE001 - path resolution is best-effort
        active = None
    if active is not None:
        candidates.append((active / "core" / "assets" / "gifts_picture").resolve())
    root = get_root_dir().resolve()
    # Older versioned installs may still have images in non-active app dirs.
    for app_dir in sorted(root.glob("app-*/core/assets/gifts_picture")):
        candidates.append(app_dir.resolve())

    copied = 0
    for legacy in candidates:
        if legacy == target or not legacy.is_dir():
            continue
        try:
            target.mkdir(parents=True, exist_ok=True)
            existing_names = {p.name.lower() for p in target.iterdir() if p.is_file()}
        except OSError:
            return copied
        for src in legacy.iterdir():
            if (
                not src.is_file()
                or src.suffix.lower() not in GIFT_IMAGE_EXTENSIONS
                or src.name.lower() in existing_names
            ):
                continue
            dst = target / src.name
            try:
                with open(src, "rb") as fh:
                    data = fh.read()
                with open(dst, "xb") as out:
                    out.write(data)
                existing_names.add(src.name.lower())
                copied += 1
            except FileExistsError:
                continue
            except OSError:
                continue
        if copied:
            log.info("Seeded %d legacy gift images from %s", copied, legacy)
            return copied
    return copied


def _download_gift_image(urls: list[str], timeout: float) -> tuple[bytes, str] | None:
    """Fetch the first valid image from *urls*, trying each URL in order."""
    for url in urls[:2]:
        try:
            response = requests.get(url, timeout=timeout)
            response.raise_for_status()
            content = response.content
        except (requests.RequestException, OSError) as exc:
            log.debug("Gift image download failed (%s): %s", url, exc)
            continue
        if not (16 <= len(content) <= _MAX_IMAGE_BYTES):
            log.debug("Gift image size rejected (%s): %d bytes", url, len(content))
            continue
        ext = _detect_image_extension(content)
        if ext is None:
            log.debug("Gift image content is not a known image (%s)", url)
            continue
        return content, ext
    return None


def _write_image_file(pictures_dir: Path, stem: str, content: bytes, ext: str) -> bool:
    """Atomically write an image as ``<stem><ext>``; ``False`` if already present."""
    target = pictures_dir / f"{stem}{ext}"
    if target.exists():
        return False
    tmp_file = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp_file.open("wb") as fh:
            fh.write(content)
        os.replace(tmp_file, target)
    finally:
        if tmp_file.exists():
            try:
                tmp_file.unlink()
            except OSError:  # pragma: no cover - best-effort cleanup
                pass
    return True


def prune_unused_gift_images(
    catalog_entries: list[dict],
    *,
    pictures_dir: Path | None = None,
) -> dict[str, int]:
    """Delete local gift images that no longer belong to the catalog.

    Only files with known gift-image extensions are considered. Files whose
    normalised stem matches a current catalog gift name are kept. The
    operation is skipped for an empty catalog to avoid deleting the whole
    cache on a bad/empty sync result.

    Args:
        catalog_entries: Normalised catalog rows.
        pictures_dir: Explicit directory; defaults to
            :func:`core.paths.get_gift_pictures_dir`.

    Returns:
        Summary dict with ``removed`` and ``kept`` counts.
    """
    from core.paths import GIFT_IMAGE_EXTENSIONS, get_gift_pictures_dir

    pictures_dir = (
        Path(pictures_dir) if pictures_dir is not None else get_gift_pictures_dir()
    )
    wanted = {
        normalize_gift_name(str(gift.get("name") or ""))
        for gift in catalog_entries
        if isinstance(gift, dict)
    }
    wanted.discard("")
    if not wanted or not pictures_dir.is_dir():
        return {"removed": 0, "kept": 0}

    removed = 0
    kept = 0
    for path in pictures_dir.iterdir():
        if not path.is_file() or path.suffix.lower() not in GIFT_IMAGE_EXTENSIONS:
            continue
        stem = normalize_gift_name(path.stem)
        if stem and stem in wanted:
            kept += 1
            continue
        try:
            path.unlink()
            removed += 1
            log.info("Removed unused gift image: %s", path.name)
        except OSError as exc:
            log.debug("Could not remove unused gift image %s: %s", path, exc)
            kept += 1
    return {"removed": removed, "kept": kept}


def download_missing_gift_images(
    raw_entries: list[dict],
    catalog_entries: list[dict],
    *,
    pictures_dir: Path | None = None,
    timeout: float = 20.0,
    max_downloads: int | None = None,
    workers: int = _IMAGE_WORKERS,
    on_progress: Callable[[int, int, int], None] | None = None,
) -> dict[str, int]:
    """Download icons for catalog gifts that have no local picture.

    Files are named ``<normalised gift name>.<ext>`` (extension derived from
    the image's magic bytes, e.g. ``.webp`` or ``.png``) inside the same
    directory used by ``GET /gifts`` and ``/gifts-pictures``. Existing files
    are never overwritten; individual download or write errors are logged
    and counted so a partial failure cannot break the catalog sync. There is
    no download cap by default: a fresh release fetches every missing icon.

    Args:
        raw_entries: Raw gift entries from the fetcher (carrying icon URLs).
        catalog_entries: Normalised catalog rows to match against pictures.
        pictures_dir: Explicit target directory; defaults to
            :func:`core.paths.get_gift_pictures_dir`.
        timeout: Per-request HTTP timeout in seconds.
        max_downloads: Optional maximum number of new images in one call;
            ``None`` means unlimited.
        workers: Maximum number of concurrent download threads.
        on_progress: Optional callback invoked after each completed image
            with ``(downloaded, failed, total)``; errors are ignored so a
            broken progress listener cannot abort the downloads.

    Returns:
        Summary dict with ``downloaded``, ``skipped`` and ``failed`` counts.

    Raises:
        OSError: If the existing picture directory cannot be listed.
    """
    from core.paths import get_gift_pictures_dir

    pictures_dir = (
        Path(pictures_dir) if pictures_dir is not None else get_gift_pictures_dir()
    )
    try:
        pictures_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    _seed_legacy_gift_images(pictures_dir)
    raw_by_id: dict[int, dict] = {}
    raw_by_name: dict[str, dict] = {}
    for entry in raw_entries:
        if not isinstance(entry, dict):
            continue
        try:
            raw_by_id[int(entry.get("id"))] = entry
        except (TypeError, ValueError):
            pass
        name = normalize_gift_name(str(entry.get("name") or ""))
        if name:
            raw_by_name[name] = entry

    existing = _existing_image_stems(pictures_dir) if pictures_dir.is_dir() else {}
    skipped = 0
    tasks: list[tuple[str, list[str]]] = []
    seen_stems: set[str] = set()
    for gift in catalog_entries:
        if not isinstance(gift, dict) or (
            max_downloads is not None and len(tasks) >= max_downloads
        ):
            continue
        stem = normalize_gift_name(str(gift.get("name") or ""))
        if not stem or stem in existing or stem in seen_stems:
            skipped += 1
            continue
        seen_stems.add(stem)
        try:
            raw = raw_by_id.get(int(gift.get("id"))) or raw_by_name.get(stem)
        except (TypeError, ValueError):
            raw = raw_by_name.get(stem)
        urls = extract_image_urls(raw or {})
        if not urls:
            skipped += 1
            continue
        tasks.append((stem, urls))

    if not tasks:
        return {"downloaded": 0, "skipped": skipped, "failed": 0}

    try:
        pictures_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log.warning("Gift picture directory unavailable (%s): %s", pictures_dir, exc)
        return {"downloaded": 0, "skipped": skipped, "failed": len(tasks)}

    downloaded = 0
    failed = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {
            pool.submit(_download_gift_image, urls, timeout): stem
            for stem, urls in tasks
        }
        for future in as_completed(futures):
            stem = futures[future]
            try:
                result = future.result()
            except Exception as exc:  # noqa: BLE001 - one bad gift must not break sync
                log.debug("Gift image worker failed for %s: %s", stem, exc)
                result = None
            if result is None:
                failed += 1
                continue
            content, ext = result
            try:
                if _write_image_file(pictures_dir, stem, content, ext):
                    downloaded += 1
                else:
                    skipped += 1
            except OSError as exc:
                log.debug("Gift image write failed for %s: %s", stem, exc)
                failed += 1
            if on_progress is not None:
                try:
                    on_progress(downloaded, failed, len(tasks))
                except Exception as exc:  # noqa: BLE001 - progress is best-effort
                    log.debug("Gift image progress callback failed: %s", exc)

    log.info(
        "Gift images: %d downloaded, %d skipped, %d failed → %s",
        downloaded,
        skipped,
        failed,
        pictures_dir,
    )
    return {"downloaded": downloaded, "skipped": skipped, "failed": failed}


def read_catalog(catalog_file: Path) -> list[dict]:
    """Read a local gifts.json catalog; invalid/missing files read as ``[]``.

    A *missing* file is a normal bootstrap state and stays silent. An
    *unreadable* file (JSON syntax error, I/O problem) applies the ``[]``
    fallback **visibly** via :meth:`core.degraded.report_degraded`, so the
    loss of gift reactions is surfaced instead of hidden in log noise."""
    try:
        data = json.loads(catalog_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        report_degraded(
            CONFIG_0009,
            "gift_catalog",
            f"Could not read gift catalog {catalog_file}: {exc} — an empty "
            "gift catalog is used until the file is repaired.",
            path=str(catalog_file),
        )
        return []
    return data if isinstance(data, list) else []


def diff_catalogs(old_entries: list[dict], new_entries: list[dict]) -> dict[str, int]:
    """Compare two catalogs by gift id for the sync summary."""
    old_ids = {g.get("id") for g in old_entries if isinstance(g, dict)}
    new_ids = {g.get("id") for g in new_entries if isinstance(g, dict)}
    old_names = {
        g.get("id"): g.get("name")
        for g in old_entries
        if isinstance(g, dict) and g.get("id") is not None
    }
    renamed = sum(
        1
        for g in new_entries
        if isinstance(g, dict)
        and old_names.get(g.get("id")) not in (None, g.get("name"))
    )
    return {
        "added": len(new_ids - old_ids),
        "removed": len(old_ids - new_ids),
        "renamed": renamed,
    }


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------
def write_catalog(catalog_file: Path, entries: list[dict]) -> None:
    """Atomically replace the catalog file (tmp sibling + ``os.replace``)."""
    catalog_file = Path(catalog_file)
    catalog_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = catalog_file.with_name(f".{catalog_file.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp_file.open("w", encoding="utf-8") as fh:
            json.dump(entries, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_file, catalog_file)
    finally:
        if tmp_file.exists():
            try:
                tmp_file.unlink()
            except OSError:  # pragma: no cover - best-effort cleanup
                pass


def _backup_existing(catalog_file: Path) -> None:
    """Centralized backup of the previous catalog (best-effort, tolerated)."""
    try:
        from core.backup import get_backup_manager

        manager = get_backup_manager()
        if manager is not None:
            path = manager.create_backup(catalog_file, category="gifts")
            if path:
                log.info("Previous gift catalog backed up: %s", path)
    except Exception as exc:  # noqa: BLE001 - backup must never block a sync
        log.warning("Gift catalog backup skipped: %s", exc)


def sync_gifts(
    target_file: Path | None = None,
    *,
    source: str = "auto",
    timeout: float = 20.0,
    download_images: bool = True,
    image_progress: Callable[[int, int, int], None] | None = None,
) -> dict:
    """Refresh the gift catalog from the configured source chain.

    ``source``: ``auto`` (official → fallback), ``official`` or
    ``fallback``. The fetched catalog fully replaces the file at
    *target_file* (default: :func:`core.paths.get_gifts_file`); the
    factory template is never modified. A backup of the previous file is
    created through the centralized BackupManager (best-effort). Unless
    *download_images* is ``False``, missing gift icons are downloaded into
    the served gift-picture directory (best-effort, never fails the sync).

    Args:
        target_file: Optional explicit catalog path (defaults to runtime path).
        source: Fetcher chain: ``auto``, ``official`` or ``fallback``.
        timeout: Per-request HTTP timeout in seconds.
        download_images: Whether to download missing gift icons.
        image_progress: Optional callback receiving ``(downloaded, failed,
            total)`` as icon downloads complete.

    Returns:
        Summary dict: ``ok / source / total / added / removed / renamed /
        target`` plus ``images_downloaded`` and ``images_failed`` on success.
    """
    if target_file is None:
        from core.paths import get_gifts_file

        target_file = get_gifts_file()

    if source == "fallback":
        fetchers = [fetch_fallback_gifts]
    elif source == "official":
        fetchers = [fetch_official_gifts]
    else:
        fetchers = [fetch_official_gifts, fetch_fallback_gifts]

    used_source = None
    raw_entries = None
    errors: list[str] = []
    for fetcher, name in zip(fetchers, ("official", "fallback"), strict=False):
        try:
            raw_entries = fetcher(timeout=timeout)
            used_source = name
            break
        except GiftSyncError as exc:
            errors.append(str(exc))
            log.warning("Gift sync: %s", exc)
    if raw_entries is None:
        return {
            "ok": False,
            "error": " | ".join(errors),
            "source": source,
            "target": str(target_file),
        }

    new_entries = normalize_entries(raw_entries)
    if not new_entries:
        return {
            "ok": False,
            "error": "fetched payload contained no usable gift entries",
            "source": used_source,
            "target": str(target_file),
        }

    old_entries = read_catalog(target_file)
    diff = diff_catalogs(old_entries, new_entries)

    if target_file.exists():
        _backup_existing(target_file)
    write_catalog(target_file, new_entries)
    try:
        prune_stats = prune_unused_gift_images(new_entries)
    except Exception as exc:  # noqa: BLE001 - pruning must never block sync
        log.warning("Gift image prune skipped: %s", exc)
        prune_stats = {"removed": 0, "kept": 0}
    if download_images:
        try:
            image_stats = download_missing_gift_images(
                raw_entries, new_entries, timeout=timeout, on_progress=image_progress
            )
        except Exception as exc:  # noqa: BLE001 - images must never block sync
            log.warning("Gift image download skipped: %s", exc)
            image_stats = {"downloaded": 0, "skipped": 0, "failed": 0}
    else:
        image_stats = {"downloaded": 0, "skipped": 0, "failed": 0}
    log.info(
        "Gift catalog synced from %s: %d gifts (+%d/-%d, %d renamed, %d images, -%d stale) → %s",
        used_source,
        len(new_entries),
        diff["added"],
        diff["removed"],
        diff["renamed"],
        image_stats["downloaded"],
        prune_stats["removed"],
        target_file,
    )
    return {
        "ok": True,
        "source": used_source,
        "total": len(new_entries),
        "added": diff["added"],
        "removed": diff["removed"],
        "renamed": diff["renamed"],
        "images_downloaded": image_stats["downloaded"],
        "images_failed": image_stats["failed"],
        "images_removed": prune_stats["removed"],
        "target": str(target_file),
    }
