"""ConfigBundleService — export/import a full configuration bundle.

The bundle is a ZIP archive containing the user's configuration files:

* ``config/config.yaml`` — main configuration
* ``data/actions.mca`` — event actions
* ``data/event_commands.yaml`` — chat command mapping
* ``plugins/<name>/config.yaml`` — one entry per plugin with a config
* ``hooks/<name>/config.yaml`` — one entry per standalone hook with a config
* ``bundle.json`` — manifest (format version, tool version, file list)

Export collects the *active* files (the ``defaults/`` templates are only
shipped as a fallback and are never exported).  Import validates the
archive (traversal-safe, allow-listed names, content validation) and
applies every file with a safety backup via ``BackupManager`` first.
"""

from __future__ import annotations

import io
import json
import logging
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ruamel.yaml.error import YAMLError

import core.paths
from core.api.services import (
    REDACTED_PLACEHOLDER,
    _is_secret_key,
)
from core.api.services.actions import ActionsService
from core.backup import get_backup_manager
from core.diagnostics import Severity
from core.plugin_config import discover_plugins_dir, get_plugin_config_path
from core.validation_framework import validate_config_schema
from core.version import EXPECTED_CONFIG_VERSION, TOOL_VERSION
from core.yaml_utils import create_yaml_rt

log = logging.getLogger(__name__)

BUNDLE_FORMAT_VERSION = 1
BUNDLE_MANIFEST = "bundle.json"

# Bundle-internal names are matched against these allow-listed patterns.
_PLUGIN_RE = re.compile(r"^plugins/([A-Za-z0-9_-]+)/config\.yaml$")
_HOOK_RE = re.compile(r"^hooks/([A-Za-z0-9_-]+)/config\.yaml$")


def _redact_in_place(value: Any) -> None:
    """Replace secret leaves with the placeholder, preserving YAML comments."""
    if isinstance(value, dict):
        for key, val in list(value.items()):
            if _is_secret_key(key) and isinstance(val, str) and val:
                value[key] = REDACTED_PLACEHOLDER
            else:
                _redact_in_place(val)
    elif isinstance(value, list):
        for item in value:
            _redact_in_place(item)


def _restore_secrets_in_place(incoming: Any, stored: Any) -> bool:
    """Copy real secret values from *stored* into placeholder leaves.

    Returns ``True`` when at least one placeholder was replaced.
    """
    replaced = False
    if isinstance(incoming, dict):
        for key in list(incoming.keys()):
            val = incoming[key]
            if (
                _is_secret_key(key)
                and val == REDACTED_PLACEHOLDER
                and isinstance(stored, dict)
                and stored.get(key) != REDACTED_PLACEHOLDER
                and stored.get(key) is not None
            ):
                incoming[key] = stored[key]
                replaced = True
            else:
                sub = stored.get(key) if isinstance(stored, dict) else None
                replaced = _restore_secrets_in_place(val, sub) or replaced
    elif isinstance(incoming, list):
        for idx, item in enumerate(incoming):
            sub = (
                stored[idx] if isinstance(stored, list) and idx < len(stored) else None
            )
            replaced = _restore_secrets_in_place(item, sub) or replaced
    return replaced


def _standalone_hooks_dir() -> Path | None:
    """Return the standalone hooks directory (dev, app, or release layout)."""
    from core.paths import get_active_app_dir

    root = core.paths.get_root_dir()
    dev_hooks = root / "src" / "hooks"
    if dev_hooks.is_dir():
        return dev_hooks
    active = get_active_app_dir()
    if active is not None and (active / "hooks").is_dir():
        return active / "hooks"
    rel_hooks = root / "hooks"
    return rel_hooks if rel_hooks.is_dir() else None


class ConfigBundleService:
    """High-level config bundle operations for the API layer."""

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def collect_files(self) -> dict[str, Path]:
        """Map bundle-internal names to their active runtime source files."""
        files: dict[str, Path] = {}

        config_file = core.paths.get_config_file()
        if config_file.exists():
            files["config/config.yaml"] = config_file

        actions_path = ActionsService().actions_path
        if actions_path.exists():
            files["data/actions.mca"] = actions_path

        event_commands = core.paths.get_event_commands_file()
        if event_commands.exists():
            files["data/event_commands.yaml"] = event_commands

        comment_commands = core.paths.get_comment_commands_file()
        if comment_commands.exists():
            files["data/comment_commands.yaml"] = comment_commands

        plugins_dir = discover_plugins_dir()
        if plugins_dir.is_dir():
            for child in sorted(plugins_dir.iterdir()):
                cfg = get_plugin_config_path(child)
                if cfg.is_file():
                    files[f"plugins/{child.name}/config.yaml"] = cfg

        hooks_dir = _standalone_hooks_dir()
        if hooks_dir and hooks_dir.is_dir():
            for child in sorted(hooks_dir.iterdir()):
                cfg = child / "config.yaml"
                if cfg.is_file():
                    files[f"hooks/{child.name}/config.yaml"] = cfg

        return files

    def create_bundle(self) -> bytes:
        """Build the ZIP bundle in memory and return it as bytes."""
        files = self.collect_files()
        manifest = {
            "format_version": BUNDLE_FORMAT_VERSION,
            "tool_version": TOOL_VERSION,
            "config_version": EXPECTED_CONFIG_VERSION,
            "created": datetime.now(UTC).isoformat(timespec="seconds"),
            "files": sorted(files.keys()),
        }
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(BUNDLE_MANIFEST, json.dumps(manifest, indent=2))
            for name, path in sorted(files.items()):
                try:
                    if name == "config/config.yaml":
                        # Never ship raw secrets: redact placeholder-style so
                        # an import can restore the values from the target.
                        zf.writestr(name, self._redacted_config_yaml(path))
                    else:
                        zf.write(path, arcname=name)
                except OSError as exc:
                    log.warning("Skipping %s in bundle: %s", path, exc)
        return buffer.getvalue()

    @staticmethod
    def _redacted_config_yaml(path: Path) -> str:
        """Return *path*'s YAML with secret values replaced by placeholders."""
        data = create_yaml_rt().load(path.read_text(encoding="utf-8"))
        _redact_in_place(data)
        stream = io.StringIO()
        create_yaml_rt().dump(data, stream)
        return stream.getvalue()

    # ------------------------------------------------------------------
    # Import
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_manifest(raw: bytes) -> None:
        """Validate the ``bundle.json`` manifest format version.

        Legacy bundles without a manifest, or without a ``format_version``,
        are treated as format 1 so existing exports keep importing. Bundles
        from a newer, unsupported format are rejected instead of being
        applied partially.
        """
        try:
            manifest = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid {BUNDLE_MANIFEST}: {exc}") from exc
        if not isinstance(manifest, dict):
            # Malformed bundle content, not a caller type error: keep
            # ValueError so the import route maps it to HTTP 422.
            raise ValueError(  # noqa: TRY004
                f"Invalid {BUNDLE_MANIFEST}: expected a JSON object"
            )
        version = manifest.get("format_version", 1)
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValueError(f"Invalid {BUNDLE_MANIFEST} format_version: {version!r}")
        if version > BUNDLE_FORMAT_VERSION:
            raise ValueError(
                f"Bundle format {version} is newer than supported "
                f"format {BUNDLE_FORMAT_VERSION}; update the tool first"
            )

    def import_bundle(self, content: bytes) -> dict[str, Any]:
        """Validate *content* and apply it with safety backups.

        Raises ``ValueError`` for invalid bundles (unreadable archive,
        unsupported file names, failing content validation).
        """
        try:
            archive = zipfile.ZipFile(io.BytesIO(content), "r")
        except (zipfile.BadZipFile, OSError) as exc:
            raise ValueError(f"Not a valid config bundle: {exc}") from exc

        with archive:
            entries: dict[str, bytes] = {}
            for info in archive.infolist():
                if info.is_dir():
                    continue
                name = info.filename
                if name == BUNDLE_MANIFEST:
                    try:
                        raw_manifest = archive.read(name)
                    except (zipfile.BadZipFile, OSError) as exc:
                        raise ValueError(
                            f"Cannot read {BUNDLE_MANIFEST}: {exc}"
                        ) from exc
                    self._validate_manifest(raw_manifest)
                    continue
                if self._target_for(name) is None:
                    raise ValueError(f"Unsupported file in bundle: {name}")
                if name in entries:
                    raise ValueError(f"Duplicate file in bundle: {name}")
                try:
                    entries[name] = archive.read(name)
                except (zipfile.BadZipFile, OSError) as exc:
                    raise ValueError(f"Cannot read {name}: {exc}") from exc

            if not entries:
                raise ValueError("Bundle contains no configuration files")

            # Validate every file before applying anything.
            for name, data in sorted(entries.items()):
                self._validate_entry(name, data)

            # Apply with a safety snapshot per target.  The whole import is
            # rolled back when one file cannot be written, so a bundle can
            # never leave the installation in a half-imported state.
            originals: dict[Path, bytes | None] = {}
            applied: list[str] = []
            try:
                for name, data in sorted(entries.items()):
                    target = self._target_for(name)
                    assert target is not None
                    category = self._category_for(name)
                    if name == "config/config.yaml" and target.exists():
                        # Exported bundles carry placeholders instead of secrets —
                        # restore the values already stored on the target machine.
                        data = self._restore_stored_secrets(target, data)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if target not in originals:
                        originals[target] = (
                            target.read_bytes() if target.exists() else None
                        )
                    try:
                        get_backup_manager().create_backup(target, category=category)
                    except OSError as exc:
                        log.warning("Safety backup failed for %s: %s", target, exc)
                    self._atomic_write_bytes(target, data)
                    applied.append(name)
            except OSError as exc:
                log.error("Config bundle import failed, rolling back: %s", exc)
                self._rollback(originals)
                raise

        return {"applied": applied, "count": len(applied)}

    @staticmethod
    def _rollback(originals: dict[Path, bytes | None]) -> None:
        """Restore every target touched by a failed import.

        ``None`` means the file did not exist before the import and is
        removed again.  Rollback failures are logged but not raised so the
        original write error stays visible to the caller.
        """
        for target, previous in originals.items():
            try:
                if previous is None:
                    target.unlink(missing_ok=True)
                else:
                    ConfigBundleService._atomic_write_bytes(target, previous)
            except OSError as exc:
                log.error("Rollback failed for %s: %s", target, exc)

    # ------------------------------------------------------------------
    # Path mapping
    # ------------------------------------------------------------------

    @staticmethod
    def _target_for(name: str) -> Path | None:
        """Map a bundle-internal name to its runtime target path."""
        if name == "config/config.yaml":
            return core.paths.get_config_file()
        if name == "data/actions.mca":
            return ActionsService().actions_path
        if name == "data/event_commands.yaml":
            return core.paths.get_event_commands_file()
        if name == "data/comment_commands.yaml":
            return core.paths.get_comment_commands_file()

        m = _PLUGIN_RE.fullmatch(name)
        if m:
            return discover_plugins_dir() / m.group(1) / "config.yaml"

        m = _HOOK_RE.fullmatch(name)
        if m:
            hooks_dir = _standalone_hooks_dir()
            if hooks_dir is None:
                return None
            return hooks_dir / m.group(1) / "config.yaml"

        return None

    @staticmethod
    def _category_for(name: str) -> str | None:
        """Map a bundle-internal name to its backup category."""
        if name == "config/config.yaml":
            return "config"
        if name == "data/actions.mca":
            return "actions"
        if name == "data/event_commands.yaml":
            return "event_commands"
        if name == "data/comment_commands.yaml":
            return "comment_commands"

        m = _PLUGIN_RE.fullmatch(name)
        if m:
            return f"plugins/{m.group(1)}"

        return None

    # ------------------------------------------------------------------
    # Validation & writing
    # ------------------------------------------------------------------

    @staticmethod
    def _load_yaml_text(text: str) -> Any:
        """Parse YAML from a string (round-trip).

        Raises ``ValueError`` on malformed YAML or an empty result.
        """
        try:
            data = create_yaml_rt().load(text)
        except YAMLError as exc:
            raise ValueError(f"invalid YAML: {exc}") from exc
        return data if data is not None else {}

    @staticmethod
    def _validate_entry(name: str, data: bytes) -> None:
        """Reject content that would leave the tool in a broken state."""
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"{name}: not valid UTF-8") from exc

        if name == "config/config.yaml":
            try:
                cfg = ConfigBundleService._load_yaml_text(text)
                validate_config_schema(cfg)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{name}: invalid config: {exc}") from exc
        elif name == "data/actions.mca":
            diags = ActionsService().validate(text)
            errors = [d for d in diags if d.get("severity") == Severity.ERROR.value]
            if errors:
                first = errors[0].get("message", "invalid actions")
                raise ValueError(f"{name}: {first}")
        elif (
            name == "data/event_commands.yaml"
            or name == "data/comment_commands.yaml"
            or _PLUGIN_RE.fullmatch(name)
            or _HOOK_RE.fullmatch(name)
        ):
            try:
                ConfigBundleService._load_yaml_text(text)
            except ValueError as exc:
                raise ValueError(f"{name}: invalid YAML: {exc}") from exc

    @staticmethod
    def _restore_stored_secrets(target: Path, data: bytes) -> bytes:
        """Replace placeholder secrets in *data* with values stored in *target*.

        Exported bundles never contain real secrets (see
        :meth:`_redacted_config_yaml`); importing such a bundle must not
        wipe the machine's stored credentials.
        """
        try:
            incoming = create_yaml_rt().load(data.decode("utf-8"))
            stored = create_yaml_rt().load(target.read_text(encoding="utf-8"))
        except (YAMLError, UnicodeDecodeError, OSError) as exc:
            log.warning("Cannot restore stored secrets for %s: %s", target, exc)
            return data

        if not _restore_secrets_in_place(incoming, stored):
            return data

        stream = io.StringIO()
        create_yaml_rt().dump(incoming, stream)
        return stream.getvalue().encode("utf-8")

    @staticmethod
    def _atomic_write_bytes(path: Path, data: bytes) -> None:
        """Write bytes atomically (temp file + replace)."""
        tmp = path.with_name(path.name + ".import.tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
        log.info("Config bundle applied: %s", path)
