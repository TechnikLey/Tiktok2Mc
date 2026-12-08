#!/usr/bin/env python3
"""ActionsService — parse, validate, and serialize actions.mca.

Provides the bridge between the raw file format and the structured
JSON representation used by the visual editor.
"""

import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from core.mca_parser import (
    TRIGGER_TYPE_MAP,  # noqa: F401
    ParsedCommand,
    ParsedTrigger,
    _detect_prefix,  # noqa: F401
    _strip_prefix,  # noqa: F401
    parse_mca,
    serialize_mca,
)
from core.validator import validate_text

log = logging.getLogger(__name__)


class ActionsService:
    """Read, write, parse, and serialize actions.mca."""

    def __init__(self) -> None:
        """Create the service; the actions path is resolved on first access."""
        self._actions_path: Path | None = None
        # Serialise writes so two concurrent requests cannot interleave their
        # backups and temp files.
        self._write_lock = threading.Lock()

    # ── File path resolution ──────────────────────────────────────────

    @property
    def actions_path(self) -> Path:
        """Return the resolved ``actions.mca`` path, resolving it once.

        The lookup prefers the active data home, then the bundled defaults file,
        and finally an as-yet-uncreated path under ``data/`` for the first save."""

        if self._actions_path is None:
            self._actions_path = self._resolve_path()
        return self._actions_path

    @staticmethod
    def _resolve_path() -> Path:
        """Resolve the actions file for the current installation layout.

        Returns:
            The active ``data/actions.mca`` when it exists, otherwise the
            defaults template, otherwise a data path suitable for creating
            the file on save.
        """

        from core.paths import get_data_home_base, get_root_dir

        root = get_root_dir()
        data_home = get_data_home_base()

        # Try active data file first
        data_path = data_home / "data" / "actions.mca"
        if data_path.exists():
            return data_path.resolve()

        # Fall back to defaults template
        defaults_path = root / "defaults" / "actions.mca"
        if defaults_path.exists():
            return defaults_path.resolve()

        # Neither exists — return data path for creation on save
        return (root / "data" / "actions.mca").resolve()

    @property
    def file_exists(self) -> bool:
        """Return whether the resolved actions file exists."""
        return self.actions_path.exists()

    # ── Raw file I/O ──────────────────────────────────────────────────

    def read_raw(self) -> str:
        """Read the raw text of actions.mca."""
        if not self.file_exists:
            return ""
        return self.actions_path.read_text(encoding="utf-8")

    def write_raw(self, text: str, backup: bool = True) -> None:
        """Write raw text to actions.mca, with optional backup.

        The write is serialised with a lock and goes through a unique temp
        file in the target directory followed by :func:`os.replace`, so a
        crash or a concurrent request never leaves a partially written file.
        """
        path = self.actions_path
        path.parent.mkdir(parents=True, exist_ok=True)

        with self._write_lock:
            if backup and path.exists():
                from core.backup import get_backup_manager

                mgr = get_backup_manager()
                mgr.create_backup(path, category="actions")

            tmp_name: str | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    "w",
                    encoding="utf-8",
                    dir=path.parent,
                    prefix=f".{path.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as tmp:
                    tmp.write(text)
                    tmp_name = tmp.name
                os.replace(tmp_name, path)
            except OSError:
                if tmp_name:
                    try:
                        os.unlink(tmp_name)
                    except OSError:  # cleanup is best effort
                        pass
                raise
        log.info("Actions written: %s", path)

    # ── Validation ─────────────────────────────────────────────────────

    def validate(self, text: str | None = None) -> list[dict[str, Any]]:
        """Validate actions text and return diagnostics as dicts."""
        if text is None:
            text = self.read_raw()
        diags = validate_text(text)
        return [
            {
                "line": d.line,
                "start_char": d.start_char,
                "end_char": d.end_char,
                "message": d.message,
                "severity": d.severity.value,
                "code": d.code,
            }
            for d in diags
        ]

    # ── Parse (raw → structured) ──────────────────────────────────────

    def parse(
        self, text: str | None = None, gifts: list[dict] | None = None
    ) -> list[dict[str, Any]]:
        """Parse actions.mca text into a list of trigger dicts.

        Delegates to the unified parser in core.mca_parser.
        """
        if text is None:
            text = self.read_raw()

        result = parse_mca(text, gifts=gifts)
        return result.to_editor_format(gifts)

    # ── Script/Overlay validation ──────────────────────────────────────

    def _get_registered_scripts(self) -> set[str]:
        """Get the set of registered script names from hooks and builtins.

        Includes live hook-registered actions (when available in this process)
        and statically known built-in actions so GUI/API validation does not
        warn about valid builtins like ``$random``.
        """
        names: set[str] = set()
        try:
            from core.hook_api import HOOK_ACTIONS

            names.update(HOOK_ACTIONS.keys())
        except (
            Exception
        ) as e:  # script validation must not fail because hooks are unavailable
            log.warning(f"Failed to get registered hook scripts: {e}")

        try:
            from core.builtin_actions import list_builtins

            names.update(
                str(item.get("name", "")).strip()
                for item in list_builtins()
                if str(item.get("name", "")).strip()
            )
        except Exception as e:  # builtins are static but keep validation resilient
            log.warning(f"Failed to get built-in scripts: {e}")
        return names

    def validate_triggers(self, triggers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Validate trigger configuration and return diagnostics.

        Checks:
        - Script commands must reference registered scripts only
        - Overlay actions must not have invalid data
        - Duplicate enabled triggers
        """
        registered_scripts = self._get_registered_scripts()
        diagnostics: list[dict[str, Any]] = []

        # Check for duplicate enabled trigger names (case-insensitive)
        seen: dict[str, int] = {}
        for ti, trigger in enumerate(triggers):
            if not trigger.get("enabled", True):
                continue
            name = str(trigger.get("name", "")).strip().lower()
            if not name:
                continue
            if name in seen:
                diagnostics.append(
                    {
                        "line": ti,
                        "message": f"Duplicate trigger: '{trigger.get('name', '')}' defined multiple times.",
                        "severity": "ERROR",
                        "code": "DUPLICATE_TRIGGER",
                    }
                )
            else:
                seen[name] = ti

        for ti, trigger in enumerate(triggers):
            for ci, cmd in enumerate(trigger.get("commands", [])):
                cmd_type = cmd.get("type", "vanilla")

                # Validate script commands
                if cmd_type == "script":
                    script_name = cmd.get("command", "").strip()
                    if not script_name:
                        diagnostics.append(
                            {
                                "line": ti,
                                "message": "Script action has empty script name",
                                "severity": "ERROR",
                                "code": "INVALID_SCRIPT",
                            }
                        )
                    elif script_name not in registered_scripts:
                        diagnostics.append(
                            {
                                "line": ti,
                                "message": f"Script '{script_name}' is not registered. Available: {', '.join(sorted(registered_scripts)) if registered_scripts else 'none'}",
                                "severity": "WARNING",
                                "code": "UNREGISTERED_SCRIPT",
                            }
                        )

                # Validate overlay actions
                elif cmd_type in ("overlay", "named_overlay"):
                    title = cmd.get("title", "").strip()
                    if not title:
                        diagnostics.append(
                            {
                                "line": ti,
                                "message": f"{cmd_type} action must have a title",
                                "severity": "WARNING",
                                "code": "MISSING_OVERLAY_TITLE",
                            }
                        )

                # Validate vanilla commands: warn if {user} used without !rc
                elif cmd_type == "vanilla":
                    body = cmd.get("command", "")
                    dynamic = cmd.get("dynamic_vanilla", False)
                    if "{user}" in body and not dynamic:
                        diagnostics.append(
                            {
                                "line": ti,
                                "message": "Vanilla command uses {user} but lacks !rc suffix — {user} will NOT be substituted. Add ' !rc' to send via RCON for dynamic substitution.",
                                "severity": "WARNING",
                                "code": "USER_PLACEHOLDER_NEEDS_RC",
                            }
                        )

                trigger_name = str(trigger.get("name", "")).strip().lower()

                # {comment} is only substituted on the comment trigger
                if (
                    "{comment}" in cmd.get("command", "")
                ) and trigger_name != "comment":
                    diagnostics.append(
                        {
                            "line": ti,
                            "message": "Command uses {comment} but this is not the 'comment' trigger — {comment} will NOT be substituted.",
                            "severity": "ERROR",
                            "code": "COMMENT_PLACEHOLDER_WRONG_TRIGGER",
                        }
                    )

                # Shell commands do not substitute {user}/{comment}
                if cmd_type == "shell" and (
                    "{user}" in cmd.get("command", "")
                    or "{comment}" in cmd.get("command", "")
                ):
                    diagnostics.append(
                        {
                            "line": ti,
                            "message": "Shell command uses a placeholder ({user}/{comment}) — shell commands are sent with a static payload and placeholders are NOT substituted.",
                            "severity": "WARNING",
                            "code": "PLACEHOLDER_IN_SHELL",
                        }
                    )

        return diagnostics

    # ── Serialize (structured → raw) ──────────────────────────────────

    def serialize(self, triggers: list[dict[str, Any]]) -> str:
        """Serialize a list of trigger dicts back to actions.mca text.

        Delegates to the unified serializer in core.mca_parser.
        """
        # Convert editor format to ParsedTrigger objects
        parsed_triggers: list[ParsedTrigger] = []
        for t in triggers:
            name = t.get("name", "unnamed")
            enabled = t.get("enabled", True)
            # raw_name = unquoted name used for matching
            raw_name = name
            if name.startswith("'") and name.endswith("'"):
                raw_name = name[1:-1].strip()
            commands = []
            for cmd in t.get("commands", []):
                commands.append(ParsedCommand.from_dict(cmd))
            parsed_triggers.append(
                ParsedTrigger(
                    name=name, raw_name=raw_name, enabled=enabled, commands=commands
                )
            )
        return serialize_mca(parsed_triggers)
