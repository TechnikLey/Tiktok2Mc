"""BackupService — API-facing facade over the centralized ``BackupManager``.

Bridges the raw backup files under ``data/backups/`` to the GUI:

* ``list_backups`` — enumerate categories and entries with timestamps,
  sizes, and restorability.
* ``restore`` — copy a backup back to its target file (with a safety
  snapshot of the current state first).
* ``create_now`` — trigger backups of known targets on demand.
"""

from __future__ import annotations

import difflib
import io
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import core.paths
from core.backup import get_backup_manager

log = logging.getLogger(__name__)

# Matches the version tag inside backup file names:
#   config.v20260529_143021_123456.yaml.bak
_TIMESTAMP_RE = re.compile(r"\.v(\d{8})_(\d{6})_(\d{6})")

# One path segment of a backup category (``config``, ``plugins/timer``).
_CATEGORY_PART_RE = re.compile(r"[A-Za-z0-9_-]+")

# Absolute URLs inside text files (actions.mca shell commands, configs).
_URL_RE = re.compile(r"https?://[^\s\"'<>]+")

# Diffs are meant for a human in a modal, not for exporting a whole file.
_MAX_DIFF_CHARS = 200_000


def _fixed_target(category: str) -> Path | None:
    """Return the fixed restore target for *category*, if any."""
    if category in ("config", "migration"):
        return core.paths.get_config_file()
    if category == "plugin_registry":
        return core.paths.get_root_dir() / "data" / "api_plugin_registry.json"
    return None


def _actions_path() -> Path:
    from core.api.services.actions import ActionsService

    return ActionsService().actions_path


def _redacted_text(raw: bytes, suffix: str) -> str:
    """Decode and redact secrets before a backup diff is shown.

    YAML/JSON documents are parsed and run through the same redaction used
    by the config API; other text files only get URL credential masking.
    Parsing failures raise ``ValueError`` instead of returning the raw
    content, so a corrupt config cannot leak secrets through the diff view.
    """
    text = raw.decode("utf-8", errors="replace")
    lowered = suffix.lower()
    if lowered in (".yaml", ".yml"):
        from core.api.services import _redact
        from core.yaml_utils import create_yaml_rt

        try:
            data = create_yaml_rt().load(text)
        except Exception as exc:  # malformed backup/config — do not leak it
            raise ValueError(f"Cannot redact YAML content: {exc}") from exc
        data = _redact(data)
        stream = io.StringIO()
        create_yaml_rt().dump(data, stream)
        return stream.getvalue()
    if lowered == ".json":
        from core.api.services import _redact

        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Cannot redact JSON content: {exc}") from exc
        return json.dumps(_redact(data), indent=2, ensure_ascii=False) + "\n"
    return _redact_urls(text)


def _redact_urls(text: str) -> str:
    """Mask credentials in absolute URLs embedded in plain text."""
    from core.api.services import _redact_url

    return _URL_RE.sub(lambda m: _redact_url(m.group(0)), text)


class BackupService:
    """High-level backup operations for the API layer."""

    @property
    def _manager(self):
        # Resolve lazily so path patching (tests, runtime root) always
        # picks up the current project root.
        return get_backup_manager()

    # ------------------------------------------------------------------
    # Listing
    # ------------------------------------------------------------------

    def list_backups(self) -> dict[str, Any]:
        """Return backup categories with their entries, newest first."""
        root = self._manager.backup_root
        categories: list[dict[str, Any]] = []
        if not root.is_dir():
            return {"root": str(root), "categories": categories, "total": 0}

        for child in sorted(root.iterdir()):
            if child.is_dir() and child.name == "plugins":
                # Per-plugin backups live one level deeper: plugins/<name>/...
                for sub in sorted(child.iterdir()):
                    if sub.is_dir():
                        self._collect_category(f"plugins/{sub.name}", categories)
            elif child.is_dir():
                self._collect_category(child.name, categories)

        return {
            "root": str(root),
            "categories": categories,
            "total": sum(c["count"] for c in categories),
        }

    def _collect_category(
        self, category: str, categories: list[dict[str, Any]]
    ) -> None:
        """Append *category* to *categories* if it contains any backups."""
        child = self._manager.backup_root / category
        restorable = self._restore_target(category) is not None
        entries = [
            self._entry(category, f, restorable)
            for f in sorted(child.iterdir(), reverse=True)
            if f.is_file() and f.name.endswith(".bak")
        ]
        if not entries:
            return
        categories.append(
            {
                "category": category,
                "label": category,
                "count": len(entries),
                "entries": entries,
            }
        )

    @staticmethod
    def _entry(category: str, path: Path, restorable: bool) -> dict[str, Any]:
        """Describe a single backup file for the GUI."""
        label = ""
        created = None
        m = _TIMESTAMP_RE.search(path.name)
        if m:
            ymd, hms = m.group(1), m.group(2)
            label = f"{ymd[0:4]}-{ymd[4:6]}-{ymd[6:8]} {hms[0:2]}:{hms[2:4]}:{hms[4:6]}"
            try:
                dt = datetime(
                    int(ymd[0:4]),
                    int(ymd[4:6]),
                    int(ymd[6:8]),
                    int(hms[0:2]),
                    int(hms[2:4]),
                    int(hms[4:6]),
                    tzinfo=UTC,
                )
                created = dt.timestamp()
            except ValueError:
                created = None
        try:
            stat = path.stat()
            size = stat.st_size
            modified = stat.st_mtime
        except OSError:
            size = 0
            modified = None
        return {
            "category": category,
            "filename": path.name,
            "label": label,
            "size": size,
            "modified": modified,
            "created": created,
            "restorable": restorable,
            "checksum": path.with_name(path.name + ".sha256").is_file(),
        }

    # ------------------------------------------------------------------
    # Restore
    # ------------------------------------------------------------------

    def restore(
        self, category: str, filename: str, *, target: str | None = None
    ) -> dict[str, Any]:
        """Restore *filename* from *category* back to its target file.

        A safety snapshot of the current target is created first, so a
        restore itself can be undone.  Raises ``ValueError`` for unknown
        categories or unsafe file names, and ``RuntimeError`` when the
        safety snapshot cannot be written (the restore is then aborted
        rather than overwriting the live file without a fallback).

        *target* is an optional custom restore path (relative to the
        project root).  Required for categories without a fixed target
        (e.g. ``_other``, ``hook_registry``).
        """
        resolved_target = self._resolve_restore_target(category, target)

        backup_path = self._resolve_backup(category, filename)
        resolved_target.parent.mkdir(parents=True, exist_ok=True)

        try:
            self._manager.create_backup(resolved_target, category=category)
        except OSError as exc:
            # Without a snapshot the restore cannot be undone; overwriting the
            # live file anyway would trade one recoverable mistake for another.
            log.error("Pre-restore snapshot failed for %s: %s", resolved_target, exc)
            raise RuntimeError(
                f"Cannot restore '{filename}': safety snapshot failed: {exc}"
            ) from exc

        self._manager.restore_backup(backup_path, resolved_target)
        return {
            "status": "ok",
            "category": category,
            "filename": filename,
            "target": str(resolved_target),
        }

    def verify(self, category: str, filename: str) -> dict[str, Any]:
        """Check a backup against its recorded SHA-256 checksum.

        Returns a status of ``ok``, ``mismatch`` (file was modified or
        corrupted after creation) or ``unverified`` (no checksum sidecar,
        e.g. a backup created before checksums were introduced).  Raises
        ``ValueError`` for unknown categories or unsafe file names.
        """
        backup_path = self._resolve_backup(category, filename)
        result = self._manager.verify_backup(backup_path)
        status = "unverified" if result is None else ("ok" if result else "mismatch")
        if status == "mismatch":
            log.warning("Backup checksum mismatch: %s", backup_path)
        return {
            "status": status,
            "category": category,
            "filename": filename,
            "checksum": result is not None,
        }

    def diff(
        self,
        category: str,
        filename: str,
        *,
        target: str | None = None,
    ) -> dict[str, Any]:
        """Return a redacted unified diff between a backup and its target.

        The current target file is diffed against the backup, so a negative
        line means "would be removed by restoring".  Config/YAML/JSON content
        is parsed and redacted; URLs in plain-text actions are masked too.
        Raises ``ValueError`` for unsafe paths or content that cannot be
        parsed for redaction.
        """
        backup_path = self._resolve_backup(category, filename)
        resolved_target = self._resolve_restore_target(category, target)

        # Backups end in ``.bak``; the document type comes from the target so
        # both sides are parsed and re-serialised the same way. Otherwise an
        # unchanged YAML config would always differ (raw vs. dumped form).
        document_suffix = resolved_target.suffix
        backup_text = _redacted_text(backup_path.read_bytes(), document_suffix)
        if resolved_target.is_file():
            current_text = _redacted_text(resolved_target.read_bytes(), document_suffix)
        else:
            current_text = ""

        backup_lines = backup_text.splitlines(keepends=True)
        current_lines = current_text.splitlines(keepends=True)
        diff_lines = list(
            difflib.unified_diff(
                current_lines,
                backup_lines,
                fromfile=f"current:{resolved_target.name}",
                tofile=f"backup:{filename}",
            )
        )
        diff_text = "".join(diff_lines)
        truncated = len(diff_text) > _MAX_DIFF_CHARS
        if truncated:
            diff_text = diff_text[:_MAX_DIFF_CHARS] + "\n... diff truncated ...\n"
        return {
            "category": category,
            "filename": filename,
            "target": str(resolved_target),
            "identical": not diff_lines,
            "diff": diff_text,
            "truncated": truncated,
        }

    # ------------------------------------------------------------------
    # Create on demand
    # ------------------------------------------------------------------

    def create_now(self, targets: list[str]) -> dict[str, Any]:
        """Create backups of the requested targets immediately.

        Supported targets: ``config``, ``actions``, ``plugin_registry``.
        Returns the created backups and the targets that were skipped
        (missing source or content unchanged / coalesced).
        """
        created: list[dict[str, str]] = []
        skipped: list[str] = []
        for target in targets:
            source = self._target_source(target)
            category = self._target_category(target)
            if source is None or category is None or not source.exists():
                skipped.append(target)
                continue
            try:
                bak = self._manager.create_backup(source, category=category)
            except OSError as exc:
                log.warning("Backup failed for %s: %s", source, exc)
                skipped.append(target)
                continue
            if bak is None:
                skipped.append(target)
            else:
                created.append(
                    {"target": target, "category": category, "path": str(bak)}
                )
        return {"created": created, "skipped": skipped}

    # ------------------------------------------------------------------
    # Path resolution
    # ------------------------------------------------------------------

    @staticmethod
    def _target_source(target: str) -> Path | None:
        """Return the source file for a ``create_now`` target."""
        if target == "config":
            return core.paths.get_config_file()
        if target == "actions":
            return _actions_path()
        if target == "plugin_registry":
            return core.paths.get_root_dir() / "data" / "api_plugin_registry.json"
        return None

    @staticmethod
    def _target_category(target: str) -> str | None:
        """Return the backup category used for a ``create_now`` target."""
        if target in ("config", "actions", "plugin_registry"):
            return target
        return None

    def _restore_target(self, category: str) -> Path | None:
        """Map a backup category to its restore target (or ``None``)."""
        fixed = _fixed_target(category)
        if fixed is not None:
            return fixed
        if category == "actions":
            return _actions_path()
        if category == "event_commands":
            return core.paths.get_event_commands_file()
        if category == "comment_commands":
            return core.paths.get_comment_commands_file()
        if category.startswith("plugins/"):
            name = category[len("plugins/") :]
            if not name or not name.isidentifier():
                return None
            return core.paths.get_plugins_dir() / name / "config.yaml"
        return None

    def _resolve_restore_target(self, category: str, custom_target: str | None) -> Path:
        """Return the restore target, using *custom_target* if no fixed one exists.

        Raises ``ValueError`` if there is no way to determine a target.
        """
        fixed = self._restore_target(category)
        if fixed is not None:
            return fixed
        if not custom_target:
            raise ValueError(
                f"Category '{category}' has no default restore target. "
                "Please provide a target path."
            )
        root = core.paths.get_root_dir().resolve()
        resolved = (root / custom_target).resolve()
        if resolved == root or not resolved.is_relative_to(root):
            raise ValueError("Target path must not escape the project root")
        return resolved

    def _resolve_backup(self, category: str, filename: str) -> Path:
        """Resolve a backup file inside *category*, rejecting traversal."""
        if not filename or Path(filename).name != filename:
            raise ValueError("Invalid backup file name")
        if not self._is_safe_category(category):
            raise ValueError(f"Invalid backup category: {category}")
        cat_dir = (self._manager.backup_root / category).resolve()
        candidate = (cat_dir / filename).resolve()
        if candidate.parent != cat_dir or not candidate.is_file():
            raise ValueError(f"Backup file not found: {filename}")
        return candidate

    @staticmethod
    def _is_safe_category(category: object) -> bool:
        """Whether *category* is a plain name or ``plugins/<name>`` form.

        Rejects anything that could escape ``data/backups/`` (``..``,
        absolute paths, separators other than the single allowed one).
        """
        if not isinstance(category, str) or not category:
            return False
        parts = category.split("/")
        if len(parts) > 2:
            return False
        return all(_CATEGORY_PART_RE.fullmatch(part) for part in parts)
