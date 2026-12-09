"""Read-only validation of plugin and hook manifests.

The plugin/hook loaders are intentionally forgiving at runtime: a broken
manifest is logged and the component is skipped so one bad plugin cannot
prevent the rest from starting. That behaviour makes misconfiguration hard
to see, so this module walks all manifests and reports *why* an entry would
be skipped (or why it may not behave as intended).

It never imports plugin/hook entry points and never writes files.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from core.api.models import PluginManifest
from core.hook_manifest import HookManifest, discover_hooks_dirs
from core.paths import get_plugins_dir, get_root_dir

log = logging.getLogger(__name__)


def validate_manifests() -> dict[str, Any]:
    """Validate every plugin and hook manifest in the installation.

    Returns a report with per-component results plus a flat ``issues`` list
    (``severity``: ``error`` blocks loading, ``warning`` is advisory).
    ``ok`` is true when no error-level issue was found.
    """
    root = get_root_dir()
    plugin_dirs = _plugin_directories()
    hook_dirs = _hook_directories()

    plugins: list[dict[str, Any]] = []
    hooks: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []

    seen_plugins: dict[str, Path] = {}
    for plugin_dir in plugin_dirs:
        result = _validate_plugin(plugin_dir, root, seen_plugins)
        plugins.append(result)
        issues.extend(result.pop("issues"))

    seen_hooks: dict[str, Path] = {}
    for hook_dir in hook_dirs:
        result = _validate_hook(hook_dir, seen_hooks)
        hooks.append(result)
        issues.extend(result.pop("issues"))

    plugin_names = {p["name"] for p in plugins if p.get("name")}
    for result in plugins:
        for dependency in result.pop("depends_on", []):
            if dependency not in plugin_names:
                issues.append(
                    _issue(
                        "warning",
                        "plugin",
                        result.get("name", ""),
                        result.get("path", ""),
                        f"depends_on '{dependency}' is not an installed plugin",
                    )
                )

    has_errors = any(issue["severity"] == "error" for issue in issues)
    return {
        "ok": not has_errors,
        "plugin_count": len(plugins),
        "hook_count": len(hooks),
        "plugins": plugins,
        "hooks": hooks,
        "issues": issues,
    }


def _plugin_directories() -> list[Path]:
    """Return candidate plugin directories (manifest or ``main.py`` present)."""
    base = get_plugins_dir()
    if not base.is_dir():
        return []
    return sorted(
        child
        for child in base.iterdir()
        if child.is_dir()
        and ((child / "plugin.json").is_file() or (child / "main.py").is_file())
    )


def _hook_directories() -> list[Path]:
    """Return candidate hook directories from all discovery roots."""
    found: list[Path] = []
    seen: set[Path] = set()
    for base in discover_hooks_dirs():
        for child in sorted(base.iterdir()):
            if not child.is_dir():
                continue
            if not ((child / "hook.json").is_file() or (child / "main.py").is_file()):
                continue
            resolved = child.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            found.append(child)
    return found


def _validate_plugin(
    plugin_dir: Path, root: Path, seen: dict[str, Path]
) -> dict[str, Any]:
    """Validate one plugin directory and collect its issues."""
    manifest_path = plugin_dir / "plugin.json"
    issues: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "kind": "plugin",
        "path": str(plugin_dir),
        "name": plugin_dir.name,
        "valid": False,
        "depends_on": [],
    }

    if not manifest_path.is_file():
        issues.append(
            _issue(
                "error",
                "plugin",
                plugin_dir.name,
                str(plugin_dir),
                "plugin.json is missing",
            )
        )
        result["issues"] = issues
        return result

    raw = _load_json(manifest_path, "plugin", plugin_dir.name, issues)
    if raw is None:
        result["issues"] = issues
        return result

    try:
        manifest = PluginManifest.model_validate(raw)
    except ValidationError as exc:
        for error in exc.errors()[:5]:
            location = ".".join(str(part) for part in error["loc"]) or "<root>"
            issues.append(
                _issue(
                    "error",
                    "plugin",
                    plugin_dir.name,
                    str(manifest_path),
                    f"{location}: {error['msg']}",
                )
            )
        result["issues"] = issues
        return result

    result.update(
        name=manifest.name,
        version=manifest.version,
        display_name=manifest.display_name,
        valid=True,
        depends_on=list(manifest.depends_on),
    )

    if manifest.name in seen:
        issues.append(
            _issue(
                "error",
                "plugin",
                manifest.name,
                str(manifest_path),
                f"duplicate plugin name (also used by {seen[manifest.name]})",
            )
        )
    else:
        seen[manifest.name] = plugin_dir

    entry = (root / manifest.entry_point).resolve()
    if not entry.is_file() or not entry.is_relative_to(root.resolve()):
        issues.append(
            _issue(
                "error",
                "plugin",
                manifest.name,
                str(manifest_path),
                f"entry_point '{manifest.entry_point}' does not resolve to a file "
                "inside the project",
            )
        )

    if manifest.name != plugin_dir.name:
        issues.append(
            _issue(
                "warning",
                "plugin",
                manifest.name,
                str(manifest_path),
                f"name does not match directory '{plugin_dir.name}'",
            )
        )

    if manifest.config_schema is None:
        issues.append(
            _issue(
                "warning",
                "plugin",
                manifest.name,
                str(manifest_path),
                "no config_schema declared; the GUI cannot render settings",
            )
        )

    result["issues"] = issues
    return result


def _validate_hook(hook_dir: Path, seen: dict[str, Path]) -> dict[str, Any]:
    """Validate one hook directory and collect its issues."""
    manifest_path = hook_dir / "hook.json"
    main_path = hook_dir / "main.py"
    issues: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "kind": "hook",
        "path": str(hook_dir),
        "name": hook_dir.name,
        "valid": False,
        "depends_on": [],
    }

    if not manifest_path.is_file():
        issues.append(
            _issue(
                "error", "hook", hook_dir.name, str(hook_dir), "hook.json is missing"
            )
        )
        result["issues"] = issues
        return result

    raw = _load_json(manifest_path, "hook", hook_dir.name, issues)
    if raw is None:
        result["issues"] = issues
        return result

    manifest = HookManifest(raw)
    if not manifest.valid:
        issues.append(
            _issue(
                "error",
                "hook",
                hook_dir.name,
                str(manifest_path),
                "manifest has no name",
            )
        )
        result["issues"] = issues
        return result

    result.update(
        name=manifest.name,
        version=manifest.version,
        display_name=manifest.display_name,
        valid=True,
        depends_on=list(manifest.depends_on),
    )

    if manifest.name in seen:
        issues.append(
            _issue(
                "error",
                "hook",
                manifest.name,
                str(manifest_path),
                f"duplicate hook name (also used by {seen[manifest.name]})",
            )
        )
    else:
        seen[manifest.name] = hook_dir

    if not main_path.is_file():
        issues.append(
            _issue("error", "hook", manifest.name, str(hook_dir), "main.py is missing")
        )
    else:
        try:
            source = main_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            issues.append(
                _issue(
                    "error",
                    "hook",
                    manifest.name,
                    str(main_path),
                    f"cannot read main.py: {exc}",
                )
            )
        else:
            if "register" not in source:
                issues.append(
                    _issue(
                        "error",
                        "hook",
                        manifest.name,
                        str(main_path),
                        "main.py does not define a register(api) function",
                    )
                )

    if manifest.name != hook_dir.name:
        issues.append(
            _issue(
                "warning",
                "hook",
                manifest.name,
                str(manifest_path),
                f"name does not match directory '{hook_dir.name}'",
            )
        )

    result["issues"] = issues
    return result


def _load_json(
    manifest_path: Path,
    kind: str,
    fallback_name: str,
    issues: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Read a manifest file, appending an error issue on failure."""
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        issues.append(
            _issue(
                "error",
                kind,
                fallback_name,
                str(manifest_path),
                f"invalid JSON: {exc}",
            )
        )
        return None
    if not isinstance(data, dict):
        issues.append(
            _issue(
                "error",
                kind,
                fallback_name,
                str(manifest_path),
                "manifest root must be a JSON object",
            )
        )
        return None
    return data


def _issue(
    severity: str, kind: str, name: str, path: str, message: str
) -> dict[str, Any]:
    """Build a single issue record for the API response."""
    return {
        "severity": severity,
        "kind": kind,
        "name": name,
        "path": path,
        "message": message,
    }
