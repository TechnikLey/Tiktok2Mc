"""Tests for the bundled sandbox test plugin."""

import sys

import pytest


@pytest.fixture(autouse=True)
def _patch_argv(monkeypatch):
    monkeypatch.setattr(sys, "argv", [""])


class FakeArgs:
    gui_hidden = True


class TestTestPlugin:
    """Sandbox plugin initialisation (dev-only, excluded from releases)."""

    def _make_plugin(self, tmp_path, monkeypatch, **cfg_override):
        from plugins.test.main import TestPlugin

        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr(
            "core.base_plugin.load_plugin_config",
            lambda d: {"milestone": 10, **cfg_override},
        )
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)
        monkeypatch.setattr(
            "core.base_plugin.BasePlugin.store_get", lambda self, key: None
        )
        monkeypatch.setattr("core.base_plugin.BasePlugin.push_state", lambda self: None)
        return TestPlugin()

    def test_init_seeds_next_milestone(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch, milestone=25)
        assert p._next_milestone == 25

    def test_init_default_milestone(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        assert p._next_milestone == 10
