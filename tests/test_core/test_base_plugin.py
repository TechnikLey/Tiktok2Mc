"""Tests for BasePlugin.

Memory-efficient: no dynamic module reloading, no full-suite imports.
"""

import json
import sys
from unittest.mock import MagicMock

import pytest


@pytest.fixture(autouse=True)
def _patch_argv(monkeypatch):
    """Prevent parse_args from seeing pytest CLI arguments."""
    monkeypatch.setattr(sys, "argv", [""])


class FakeArgs:
    gui_hidden = False


class TestBasePluginLifecycle:
    """BasePlugin init, config, window state."""

    def test_subclass_must_set_plugin_name(self):
        from core.base_plugin import BasePlugin

        class Broken(BasePlugin):
            pass

        with pytest.raises(RuntimeError, match="PLUGIN_NAME must be set"):
            Broken()

    def test_loads_config(self, tmp_path, monkeypatch):
        from core.base_plugin import BasePlugin

        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr(
            "core.base_plugin.load_plugin_config",
            lambda d: {"port": 12345},
        )
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def get_overlay_html(self):
                return ""

        p = P()
        assert p.config.get("port") == 12345

    def test_window_state_defaults(self, tmp_path, monkeypatch):
        from core.base_plugin import BasePlugin

        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr("core.base_plugin.load_plugin_config", lambda d: {})
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def get_overlay_html(self):
                return ""

        p = P()
        assert p._window_state["width"] == 600
        assert p._window_state["height"] == 300

    def test_window_state_load_existing(self, tmp_path, monkeypatch):
        from core.base_plugin import BasePlugin

        data_dir = tmp_path.parent / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "window_state_fake.json").write_text(
            '{"width": 800, "height": 600}'
        )

        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr("core.base_plugin.load_plugin_config", lambda d: {})
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def get_overlay_html(self):
                return ""

        p = P()
        assert p._window_state["width"] == 800
        assert p._window_state["height"] == 600

    def test_window_state_non_object_falls_back(self, tmp_path, monkeypatch):
        from core.base_plugin import BasePlugin

        data_dir = tmp_path.parent / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "window_state_fake.json").write_text("[]", encoding="utf-8")

        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr("core.base_plugin.load_plugin_config", lambda d: {})
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def get_overlay_html(self):
                return ""

        p = P()
        assert p._window_state == {"width": 600, "height": 300}

    @pytest.mark.parametrize(
        "payload",
        [
            '{"width": "wide", "height": 600}',
            '{"width": true, "height": 600}',
        ],
    )
    def test_window_state_non_integer_values_fall_back(
        self, tmp_path, monkeypatch, payload
    ):
        from core.base_plugin import BasePlugin

        data_dir = tmp_path.parent / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "window_state_fake.json").write_text(payload, encoding="utf-8")

        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr("core.base_plugin.load_plugin_config", lambda d: {})
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def get_overlay_html(self):
                return ""

        p = P()
        assert p._window_state == {"width": 600, "height": 300}


class TestBasePluginAPIHelpers:
    """api_post, api_get, push_state, send_command."""

    def _make_plugin(self, tmp_path, monkeypatch):
        from core.base_plugin import BasePlugin

        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr("core.base_plugin.load_plugin_config", lambda d: {})
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def get_overlay_html(self):
                return ""

        p = P()
        p._permissions = {"network", "store", "plugins"}  # exercise HTTP, not gating
        return p

    def test_api_post_success(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)

        def mock_urlopen(req, timeout=None):
            m = MagicMock()
            m.__enter__ = MagicMock(return_value=m)
            m.__exit__ = MagicMock(return_value=None)
            return m

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
        assert p.api_post("/test", {"key": "val"}) is True

    def test_api_post_failure(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)

        def mock_urlopen(req, timeout=None):
            raise ConnectionError("fail")

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
        assert p.api_post("/test", {}) is False

    def test_api_get_success(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)

        def mock_urlopen(req, timeout=None):
            m = MagicMock()
            m.read.return_value = json.dumps({"ok": True}).encode()
            m.__enter__ = MagicMock(return_value=m)
            m.__exit__ = MagicMock(return_value=None)
            return m

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
        result = p.api_get("/test")
        assert result == {"ok": True}

    # -- api_request (HookAPI.request parity) --------------------------------

    def test_api_request_get_returns_parsed_body(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        seen = {}

        def mock_urlopen(req, timeout=None):
            seen["method"] = req.method
            seen["url"] = req.full_url
            m = MagicMock()
            m.read.return_value = json.dumps({"sent": ["log"]}).encode()
            m.__enter__ = MagicMock(return_value=m)
            m.__exit__ = MagicMock(return_value=None)
            return m

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
        result = p.api_request("/notifications/channels")
        assert result == {"sent": ["log"]}
        assert seen["method"] == "GET"
        assert "/api/v1/notifications/channels" in seen["url"]

    def test_api_request_post_sends_json_payload(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        seen = {}

        def mock_urlopen(req, timeout=None):
            seen["method"] = req.method
            seen["data"] = req.data
            seen["content_type"] = req.headers.get("Content-type")
            m = MagicMock()
            m.read.return_value = json.dumps(
                {"sent": ["discord"], "failed": [], "skipped": []}
            ).encode()
            m.__enter__ = MagicMock(return_value=m)
            m.__exit__ = MagicMock(return_value=None)
            return m

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
        payload = {
            "title": "Clip archived",
            "channels": {"discord": {"webhook_url": "https://x/y"}},
        }
        result = p.api_request("notifications", payload=payload)
        assert result == {"sent": ["discord"], "failed": [], "skipped": []}
        assert seen["method"] == "POST"
        assert json.loads(seen["data"]) == payload
        assert seen["content_type"] == "application/json"

    def test_api_request_method_override(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)

        def mock_urlopen(req, timeout=None):
            m = MagicMock()
            m.read.return_value = b'{"ok": true}'
            m.__enter__ = MagicMock(return_value=m)
            m.__exit__ = MagicMock(return_value=None)
            return m

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
        assert p.api_request(
            "plugins/fake/data/counter",
            payload={"value": 42},
            method="PUT",
        ) == {"ok": True}

    def test_api_request_empty_body_returns_none(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)

        def mock_urlopen(req, timeout=None):
            m = MagicMock()
            m.read.return_value = b""
            m.__enter__ = MagicMock(return_value=m)
            m.__exit__ = MagicMock(return_value=None)
            return m

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
        assert p.api_request("/no-content") is None

    def test_api_request_failure_returns_none(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)

        def mock_urlopen(req, timeout=None):
            raise ConnectionError("fail")

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
        assert p.api_request("/test") is None

    def test_api_request_http_error_returns_none(self, tmp_path, monkeypatch):
        import email.message
        import io
        import urllib.error

        p = self._make_plugin(tmp_path, monkeypatch)

        def mock_urlopen(req, timeout=None):
            raise urllib.error.HTTPError(
                req.full_url,
                404,
                "Not Found",
                email.message.Message(),
                io.BytesIO(b""),
            )

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
        assert p.api_request("/missing") is None

    def test_api_request_unserializable_payload_returns_none(
        self, tmp_path, monkeypatch
    ):
        p = self._make_plugin(tmp_path, monkeypatch)

        def fail_urlopen(req, timeout=None):
            raise AssertionError("must not be called")

        monkeypatch.setattr("urllib.request.urlopen", fail_urlopen)
        assert p.api_request("/test", payload={"bad": object()}) is None

    def test_push_state(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        p.state = {"x": 1}

        posted = {}

        def capture(method, path, data):
            posted["path"] = path
            posted["data"] = data
            return True

        # push_state uses the ungated raw helper internally
        monkeypatch.setattr(p, "_api_request", capture)
        p.push_state()
        assert posted["data"]["state"]["x"] == 1

    def test_push_state_uses_get_state_override(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        p.state = {"stored": 1}
        monkeypatch.setattr(p, "get_state", lambda: {"derived": 2})

        posted = {}
        monkeypatch.setattr(
            p,
            "_api_request",
            lambda method, path, data: posted.update(path=path, data=data) or True,
        )
        p.push_state()
        assert posted["data"]["state"] == {"derived": 2}

    def test_push_state_falls_back_when_get_state_invalid(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        p.state = {"stored": 1}
        monkeypatch.setattr(p, "get_state", lambda: None)

        posted = {}
        monkeypatch.setattr(
            p,
            "_api_request",
            lambda method, path, data: posted.update(path=path, data=data) or True,
        )
        p.push_state()
        assert posted["data"]["state"] == {"stored": 1}


class TestBasePluginCommandPolling:
    """Command dispatch without actual HTTP calls."""

    def _make_plugin(self, tmp_path, monkeypatch):
        from core.base_plugin import BasePlugin

        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr("core.base_plugin.load_plugin_config", lambda d: {})
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def get_overlay_html(self):
                return ""

        return P()

    def test_handler_dispatch(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        calls = []
        p.register_handler("test_cmd", lambda args: calls.append(args))

        call_count = [0]

        def mock_get(path, timeout=None):
            call_count[0] += 1
            if call_count[0] == 1:
                return {"commands": [{"command": "test_cmd", "args": {"n": 1}}]}
            p._running = False
            return {"commands": []}

        monkeypatch.setattr(p, "_http_get", mock_get)
        p._running = True
        p._command_polling_loop()
        assert len(calls) == 1
        assert calls[0]["n"] == 1

    def test_failed_polls_back_off_exponentially(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        sleeps = []
        polls = [0]

        def mock_get(path, timeout=None):
            polls[0] += 1
            if polls[0] <= 3:
                return None
            p._running = False
            return {"commands": []}

        monkeypatch.setattr(p, "_http_get", mock_get)
        monkeypatch.setattr("core.base_plugin.time.sleep", sleeps.append)
        monkeypatch.setattr("core.base_plugin.random.uniform", lambda _a, _b: 1.0)
        p._running = True
        p._command_polling_loop()

        assert sleeps == [0.1, 0.2, 0.4]

    def test_unhandled_calls_on_command(self, tmp_path, monkeypatch):
        from core.base_plugin import BasePlugin

        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr("core.base_plugin.load_plugin_config", lambda d: {})
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def __init__(self):
                super().__init__()
                self.seen = []

            def get_overlay_html(self):
                return ""

            def on_command(self, command, args):
                self.seen.append((command, args))

        p = P()
        call_count = [0]

        def mock_get(path, timeout=None):
            call_count[0] += 1
            if call_count[0] == 1:
                return {"commands": [{"command": "unknown", "args": {}}]}
            p._running = False
            return {"commands": []}

        monkeypatch.setattr(p, "_http_get", mock_get)
        p._running = True
        p._command_polling_loop()
        assert ("unknown", {}) in p.seen

    def test_on_command_exception_does_not_kill_polling(self, tmp_path, monkeypatch):
        from core.base_plugin import BasePlugin

        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr("core.base_plugin.load_plugin_config", lambda d: {})
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def __init__(self):
                super().__init__()
                self.seen = []

            def get_overlay_html(self):
                return ""

            def on_command(self, command, args):
                if command == "boom":
                    raise RuntimeError("handler failed")
                self.seen.append((command, args))

        p = P()
        call_count = [0]

        def mock_get(path, timeout=None):
            call_count[0] += 1
            if call_count[0] == 1:
                return {
                    "commands": [
                        {"command": "boom", "args": {}},
                        {"command": "after", "args": {"ok": True}},
                    ]
                }
            p._running = False
            return {"commands": []}

        monkeypatch.setattr(p, "_http_get", mock_get)
        p._running = True
        p._command_polling_loop()

        assert p.seen == [("after", {"ok": True})]

    def test_handler_registration_replaces_existing(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        calls = []
        p.register_handler("cmd", lambda args: calls.append(1))
        p.register_handler("cmd", lambda args: calls.append(2))
        dispatch = {"commands": [{"command": "cmd", "args": {}}]}
        call_count = [0]

        def mock_get(path, timeout=None):
            call_count[0] += 1
            if call_count[0] == 1:
                return dispatch
            p._running = False
            return {"commands": []}

        monkeypatch.setattr(p, "_http_get", mock_get)
        p._running = True
        p._command_polling_loop()
        assert calls == [2]

    def test_save_window_state(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        p._state_file.parent.mkdir(parents=True, exist_ok=True)
        p.save_window_state(1024, 768)
        assert p._state_file.exists()
        import json

        data = json.loads(p._state_file.read_text(encoding="utf-8"))
        assert data["width"] == 1024
        assert data["height"] == 768

    def test_polling_stops_when_not_running(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        p._running = False
        p._command_polling_loop()
        # Should return immediately without calling api_get


class TestBasePluginPermissions:
    """Mandatory permission model (default deny): the manifest's
    'permissions' whitelist gates the public
    api_*/store_*/send_command/query_plugin/publish_event helpers while
    BasePlugin's own machinery (polling, heartbeat, overlay registration)
    stays ungated."""

    def _plugin_class(self):
        from core.base_plugin import BasePlugin

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def get_overlay_html(self):
                return ""

        return P

    def _make_plugin(self, tmp_path, monkeypatch):
        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr("core.base_plugin.load_plugin_config", lambda d: {})
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)
        return self._plugin_class()()

    @staticmethod
    def _mock_urlopen(monkeypatch, calls=None, response=None):
        def mock_urlopen(req, timeout=None):
            if calls is not None:
                calls.append(req)
            m = MagicMock()
            m.__enter__ = MagicMock(return_value=m)
            m.__exit__ = MagicMock(return_value=None)
            if response is not None:
                m.read.return_value = json.dumps(response).encode()
            return m

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

    def test_default_deny_without_declaration(self, tmp_path, monkeypatch):
        """Breaking change (v1.0.0): no 'permissions' key denies every
        gated helper — same semantics as hooks."""
        p = self._make_plugin(tmp_path, monkeypatch)
        assert p._permissions == set()
        calls = []
        self._mock_urlopen(monkeypatch, calls)
        assert p.api_post("/anything", {}) is False
        assert p.store_set("k", 1) is False
        assert p.publish_event("fake.thing", {}) is False
        assert calls == []  # no HTTP traffic at all

    def test_network_gate_blocks_generic_helpers(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        p._permissions = {"store"}
        calls = []
        self._mock_urlopen(monkeypatch, calls)
        assert p.api_post("/anything", {}) is False
        assert p.api_put("/anything", {}) is False
        assert p.api_delete("/anything") is False
        assert p.api_get("/anything") is None
        assert p.api_request("/anything", payload={}) is None
        assert calls == []  # no HTTP traffic at all

    def test_store_gate(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        p._permissions = {"network"}
        self._mock_urlopen(monkeypatch)
        assert (
            p.store_get("k") == "default_x"
            or p.store_get("k", "default_x") == "default_x"
        )
        assert p.store_set("k", 1) is False
        assert p.store_delete("k") is False
        assert p.store_all() == {}
        # network still works
        assert p.api_post("/anything", {}) is True

    def test_plugins_gate_blocks_cross_plugin_calls(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        p._permissions = {"store"}
        calls = []
        self._mock_urlopen(monkeypatch, calls)
        assert p.send_command("other", "cmd") is False
        assert p.query_plugin("other", "q") is None
        assert calls == []

    def test_send_command_allowed_with_permission(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        p._permissions = {"plugins"}
        calls = []
        self._mock_urlopen(monkeypatch, calls)
        assert p.send_command("other", "cmd", {"n": 1}) is True
        assert len(calls) == 1
        assert "/plugins/other/command" in calls[0].full_url

    def test_events_publish_event_namespaced(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        p._permissions = {"events"}
        calls = []
        self._mock_urlopen(monkeypatch, calls)
        assert p.publish_event("fake.thing", {"n": 1}) is True
        body = json.loads(calls[0].data.decode())
        assert body == {"type": "fake.thing", "data": {"n": 1}}

    def test_events_publish_warns_on_foreign_namespace_but_sends(
        self, tmp_path, monkeypatch, caplog
    ):
        import logging as _logging

        p = self._make_plugin(tmp_path, monkeypatch)
        p._permissions = {"events"}
        calls = []
        self._mock_urlopen(monkeypatch, calls)
        with caplog.at_level(_logging.WARNING):
            assert p.publish_event("tiktok.gift", {}) is True
        assert any("namespace" in r.message for r in caplog.records)

    def test_publish_event_invalid_type(self, tmp_path, monkeypatch):
        from typing import Any as _Any

        p = self._make_plugin(tmp_path, monkeypatch)
        p._permissions = {"events"}
        calls = []
        self._mock_urlopen(monkeypatch, calls)
        assert p.publish_event("", {}) is False
        bad: _Any = None  # deliberately invalid input
        assert p.publish_event(bad, {}) is False
        assert calls == []

    def test_load_permissions_missing_manifest(self, tmp_path, monkeypatch):
        p = self._make_plugin(tmp_path, monkeypatch)
        p._plugin_dir = tmp_path / "nope"
        assert p._load_permissions() == set()

    def test_load_permissions_reads_manifest(self, tmp_path, monkeypatch):
        plugin_dir = tmp_path / "plug"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(
            json.dumps({"name": "plug", "permissions": ["store", "bogus"]}),
            encoding="utf-8",
        )
        p = self._make_plugin(tmp_path, monkeypatch)
        p._plugin_dir = plugin_dir
        perms = p._load_permissions()
        assert perms == {"store"}  # unknown names are ignored (with warning)

    def test_load_permissions_empty_list_is_default_deny(self, tmp_path, monkeypatch):
        plugin_dir = tmp_path / "plug"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(
            json.dumps({"name": "plug", "permissions": []}), encoding="utf-8"
        )
        p = self._make_plugin(tmp_path, monkeypatch)
        p._plugin_dir = plugin_dir
        assert p._load_permissions() == set()

    def test_load_permissions_missing_key_warns(self, tmp_path, monkeypatch):
        plugin_dir = tmp_path / "plug"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(
            json.dumps({"name": "plug"}), encoding="utf-8"
        )
        p = self._make_plugin(tmp_path, monkeypatch)
        p._plugin_dir = plugin_dir
        assert p._load_permissions() == set()

    def test_load_permissions_non_object_manifest_is_default_deny(
        self, tmp_path, monkeypatch
    ):
        plugin_dir = tmp_path / "plug"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text("[]", encoding="utf-8")
        p = self._make_plugin(tmp_path, monkeypatch)
        p._plugin_dir = plugin_dir
        assert p._load_permissions() == set()

    def test_bundled_plugins_declare_needed_permissions(self):
        """Every bundled plugin's declared permissions must cover the gated
        helpers its code actually calls (smoke check via source scan)."""
        import re
        from pathlib import Path

        plugins_root = Path(__file__).resolve().parents[2] / "src" / "plugins"
        gated = {
            "api_": "network",
            "store_get": "store",
            "store_set": "store",
            "store_delete": "store",
            "store_all": "store",
            "send_command": "plugins",
            "query_plugin": "plugins",
            "publish_event": "events",
        }
        for plugin_dir in sorted(plugins_root.iterdir()):
            manifest_file = plugin_dir / "plugin.json"
            main_file = plugin_dir / "main.py"
            if not manifest_file.is_file() or not main_file.is_file():
                continue
            import json as _json

            manifest = _json.loads(manifest_file.read_text(encoding="utf-8"))
            declared = set(manifest.get("permissions", []))
            source = main_file.read_text(encoding="utf-8")
            for pattern, needed in gated.items():
                if needed in declared:
                    continue
                # publish_event/api_* called on self with the exact name
                if re.search(rf"self\.{pattern}", source):
                    pytest.fail(
                        f"{manifest.get('name')}: uses '{pattern}' helpers but "
                        f"does not declare permission '{needed}'"
                    )


class TestBasePluginRpc:
    """Generic custom endpoint: reserved __rpc__ command -> on_rpc()."""

    def _make(self, tmp_path, monkeypatch):
        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr("core.base_plugin.load_plugin_config", lambda d: {})
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)
        from core.base_plugin import BasePlugin

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def get_overlay_html(self):
                return ""

        return P()

    def _posted(self, p, monkeypatch):
        posted = []

        def capture(method, path, data):
            posted.append((path, data))
            return True

        monkeypatch.setattr(p, "_api_request", capture)
        return posted

    def test_on_rpc_success_posts_result(self, tmp_path, monkeypatch):
        from typing import Any as _Any

        p = self._make(tmp_path, monkeypatch)
        seen: list[tuple] = []

        def handler(method: str, path: str, body: _Any):
            seen.append((method, path, body))
            return {"echo": path}

        p.on_rpc = handler  # type: ignore[method-assign]
        posted = self._posted(p, monkeypatch)
        p._handle_rpc(
            {
                "_rpc_id": "id-1",
                "_rpc_method": "POST",
                "_rpc_path": "/things/42",
                "name": "x",
            }
        )
        assert seen == [("POST", "/things/42", {"name": "x"})]
        path, data = posted[0]
        assert path == "/plugins/fake/query-response"
        assert data == {"id": "id-1", "ok": True, "result": {"echo": "/things/42"}}

    def test_on_rpc_error_posts_failure(self, tmp_path, monkeypatch):
        p = self._make(tmp_path, monkeypatch)

        def broken(method, path, body):
            raise RuntimeError("boom")

        p.on_rpc = broken  # type: ignore[method-assign]
        posted = self._posted(p, monkeypatch)
        p._handle_rpc({"_rpc_id": "id-2", "_rpc_method": "GET", "_rpc_path": "/x"})
        _, data = posted[0]
        assert data["ok"] is False
        assert "boom" in data["error"]

    def test_polling_loop_intercepts_rpc(self, tmp_path, monkeypatch):
        p = self._make(tmp_path, monkeypatch)
        commands_seen = []
        monkeypatch.setattr(
            p,
            "on_command",
            lambda cmd, args: commands_seen.append(cmd),
        )
        calls = []

        def mock_get(path, timeout=None):
            if not calls:
                calls.append(1)
                return {
                    "commands": [
                        {
                            "command": "__rpc__",
                            "args": {
                                "_rpc_id": "id-3",
                                "_rpc_method": "GET",
                                "_rpc_path": "/y",
                            },
                        }
                    ]
                }
            p._running = False
            return {"commands": []}

        monkeypatch.setattr(p, "_http_get", mock_get)
        monkeypatch.setattr(p, "_handle_rpc", lambda args: None)  # skip HTTP
        p._running = True
        p._command_polling_loop()
        assert commands_seen == []  # reserved command never reaches handlers


class TestBasePluginGracefulShutdown:
    """on_stop() contract: reserved __shutdown__ command and atexit fallback."""

    class _ProcessExited(Exception):
        pass

    def _plugin_class(self):
        from core.base_plugin import BasePlugin

        class P(BasePlugin):
            PLUGIN_NAME = "fake"

            def get_overlay_html(self):
                return ""

        return P

    def _make_plugin(self, tmp_path, monkeypatch, plugin_cls=None):
        monkeypatch.setattr("core.base_plugin.parse_args", lambda: FakeArgs())
        monkeypatch.setattr("core.base_plugin.load_plugin_config", lambda d: {})
        monkeypatch.setattr("core.base_plugin.get_base_dir", lambda: tmp_path)
        if plugin_cls is None:
            plugin_cls = self._plugin_class()
        return plugin_cls()

    def test_shutdown_command_calls_on_stop_and_exits(self, tmp_path, monkeypatch):
        from core.base_plugin import SHUTDOWN_COMMAND

        calls = []

        class P(self._plugin_class()):
            def on_stop(self):
                calls.append("stopped")

        p = self._make_plugin(tmp_path, monkeypatch, plugin_cls=P)
        monkeypatch.setattr(
            "core.base_plugin.os._exit",
            lambda code: (_ for _ in ()).throw(self._ProcessExited(code)),
        )
        with pytest.raises(self._ProcessExited):
            p._handle_shutdown_command()
        assert calls == ["stopped"]
        assert p._shutdown_started is True
        assert p._running is False
        assert SHUTDOWN_COMMAND == "__shutdown__"

    def test_shutdown_runs_exactly_once(self, tmp_path, monkeypatch):
        calls = []

        class P(self._plugin_class()):
            def on_stop(self):
                calls.append(1)

        p = self._make_plugin(tmp_path, monkeypatch, plugin_cls=P)
        monkeypatch.setattr(
            "core.base_plugin.os._exit",
            lambda code: None,
        )
        p._handle_shutdown_command()
        p._handle_shutdown_command()  # second call is a no-op
        assert len(calls) == 1

    def test_broken_on_stop_does_not_prevent_exit(self, tmp_path, monkeypatch):
        class P(self._plugin_class()):
            def on_stop(self):
                raise RuntimeError("boom")

        p = self._make_plugin(tmp_path, monkeypatch, plugin_cls=P)
        exited = []
        monkeypatch.setattr(
            "core.base_plugin.os._exit", lambda code: exited.append(code)
        )
        p._handle_shutdown_command()
        assert exited == [0]

    def test_polling_loop_intercepts_shutdown_command(self, tmp_path, monkeypatch):
        calls = []

        class P(self._plugin_class()):
            def on_stop(self):
                calls.append("stop")

        p = self._make_plugin(tmp_path, monkeypatch, plugin_cls=P)
        monkeypatch.setattr(
            "core.base_plugin.os._exit",
            lambda code: (_ for _ in ()).throw(self._ProcessExited(code)),
        )

        def mock_get(path, timeout=None):
            return {"commands": [{"command": "__shutdown__", "args": {}}]}

        monkeypatch.setattr(p, "_http_get", mock_get)
        p._running = True
        with pytest.raises(self._ProcessExited):
            p._command_polling_loop()
        assert calls == ["stop"]

    def test_atexit_fallback_calls_on_stop_once(self, tmp_path, monkeypatch):
        calls = []

        class P(self._plugin_class()):
            def on_stop(self):
                calls.append(1)

        p = self._make_plugin(tmp_path, monkeypatch, plugin_cls=P)
        p._atexit_stop()
        p._atexit_stop()
        assert len(calls) == 1
