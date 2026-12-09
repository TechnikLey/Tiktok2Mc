"""Tests for plugin/hook manifest validation."""

from __future__ import annotations

import json
from pathlib import Path


def _write_plugin(root: Path, dir_name: str, manifest: dict, *, main: bool = True):
    plugin_dir = root / "src" / "plugins" / dir_name
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    if main:
        (plugin_dir / "main.py").write_text("print('hi')\n", encoding="utf-8")
    return plugin_dir


def _plugin_manifest(root: Path, name: str, **overrides) -> dict:
    manifest = {
        "name": name,
        "entry_point": f"src/plugins/{name}/main.py",
        "display_name": name.title(),
    }
    manifest.update(overrides)
    return manifest


def _patch_dirs(monkeypatch, root: Path, hooks: list[Path] | None = None):
    from core import manifest_validator

    monkeypatch.setattr(manifest_validator, "get_root_dir", lambda: root)
    monkeypatch.setattr(
        manifest_validator, "get_plugins_dir", lambda: root / "src" / "plugins"
    )
    monkeypatch.setattr(manifest_validator, "discover_hooks_dirs", lambda: hooks or [])


def _write_hook(root: Path, dir_name: str, manifest: dict, source: str) -> Path:
    hook_dir = root / "src" / "hooks" / dir_name
    hook_dir.mkdir(parents=True)
    (hook_dir / "hook.json").write_text(json.dumps(manifest), encoding="utf-8")
    (hook_dir / "main.py").write_text(source, encoding="utf-8")
    return hook_dir


class TestPluginValidation:
    def test_valid_plugin_has_no_errors(self, tmp_path, monkeypatch):
        from core.manifest_validator import validate_manifests

        _write_plugin(tmp_path, "my-plugin", _plugin_manifest(tmp_path, "my-plugin"))
        (tmp_path / "src" / "hooks").mkdir(parents=True)
        _patch_dirs(monkeypatch, tmp_path)

        report = validate_manifests()

        assert report["ok"] is True
        assert report["plugin_count"] == 1
        assert report["plugins"][0]["name"] == "my-plugin"
        assert report["plugins"][0]["valid"] is True
        errors = [i for i in report["issues"] if i["severity"] == "error"]
        assert errors == []

    def test_missing_manifest_is_an_error(self, tmp_path, monkeypatch):
        from core.manifest_validator import validate_manifests

        plugin_dir = tmp_path / "src" / "plugins" / "broken"
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "main.py").write_text("print('hi')\n", encoding="utf-8")
        _patch_dirs(monkeypatch, tmp_path)

        report = validate_manifests()

        assert report["ok"] is False
        assert any("plugin.json is missing" in i["message"] for i in report["issues"])

    def test_invalid_json_is_an_error(self, tmp_path, monkeypatch):
        from core.manifest_validator import validate_manifests

        plugin_dir = tmp_path / "src" / "plugins" / "broken"
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "plugin.json").write_text("{not json", encoding="utf-8")
        _patch_dirs(monkeypatch, tmp_path)

        report = validate_manifests()

        assert report["ok"] is False
        assert any("invalid JSON" in i["message"] for i in report["issues"])

    def test_entry_point_outside_project_is_an_error(self, tmp_path, monkeypatch):
        from core.manifest_validator import validate_manifests

        _write_plugin(
            tmp_path,
            "my-plugin",
            _plugin_manifest(tmp_path, "my-plugin", entry_point="../outside.py"),
        )
        _patch_dirs(monkeypatch, tmp_path)

        report = validate_manifests()

        assert report["ok"] is False
        assert any("entry_point" in i["message"] for i in report["issues"])

    def test_duplicate_plugin_names_are_reported(self, tmp_path, monkeypatch):
        from core.manifest_validator import validate_manifests

        _write_plugin(tmp_path, "one", _plugin_manifest(tmp_path, "same"))
        _write_plugin(tmp_path, "two", _plugin_manifest(tmp_path, "same"))
        _patch_dirs(monkeypatch, tmp_path)

        report = validate_manifests()

        assert report["ok"] is False
        assert any("duplicate plugin name" in i["message"] for i in report["issues"])

    def test_unknown_dependency_is_a_warning(self, tmp_path, monkeypatch):
        from core.manifest_validator import validate_manifests

        _write_plugin(
            tmp_path,
            "my-plugin",
            _plugin_manifest(tmp_path, "my-plugin", depends_on=["missing-plugin"]),
        )
        _patch_dirs(monkeypatch, tmp_path)

        report = validate_manifests()

        assert report["ok"] is True
        warnings = [i for i in report["issues"] if i["severity"] == "warning"]
        assert any("missing-plugin" in i["message"] for i in warnings)


class TestHookValidation:
    def test_valid_hook(self, tmp_path, monkeypatch):
        from core.manifest_validator import validate_manifests

        hooks_root = tmp_path / "src" / "hooks"
        hook = _write_hook(
            tmp_path,
            "my-hook",
            {"name": "my-hook"},
            "def register(api):\n    pass\n",
        )
        _patch_dirs(monkeypatch, tmp_path, hooks=[hooks_root])

        report = validate_manifests()

        assert report["ok"] is True
        assert report["hook_count"] == 1
        assert report["hooks"][0]["path"] == str(hook)
        assert report["hooks"][0]["valid"] is True

    def test_hook_without_register_is_an_error(self, tmp_path, monkeypatch):
        from core.manifest_validator import validate_manifests

        hooks_root = tmp_path / "src" / "hooks"
        _write_hook(tmp_path, "my-hook", {"name": "my-hook"}, "VALUE = 1\n")
        _patch_dirs(monkeypatch, tmp_path, hooks=[hooks_root])

        report = validate_manifests()

        assert report["ok"] is False
        assert any("register" in i["message"] for i in report["issues"])

    def test_hook_without_name_is_an_error(self, tmp_path, monkeypatch):
        from core.manifest_validator import validate_manifests

        hooks_root = tmp_path / "src" / "hooks"
        _write_hook(
            tmp_path,
            "my-hook",
            {"version": "1.0.0"},
            "def register(api):\n    pass\n",
        )
        _patch_dirs(monkeypatch, tmp_path, hooks=[hooks_root])

        report = validate_manifests()

        assert report["ok"] is False
        assert any("no name" in i["message"] for i in report["issues"])


class TestManifestRoute:
    def test_validate_endpoint_returns_report(self, client):
        resp = client.get("/api/v1/plugins/validate")

        assert resp.status_code == 200
        body = resp.json()
        assert isinstance(body["ok"], bool)
        assert "plugins" in body
        assert "hooks" in body
        assert "issues" in body
