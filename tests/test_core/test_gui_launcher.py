"""Tests for GUI offline-first startup and on-demand API control.

These tests verify that:
1. gui.py can start without an API server running
2. The LauncherAPI correctly starts/stops the API server
3. Action blocking works when API is offline
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_src = Path(__file__).resolve().parent.parent.parent / "src"
if str(_src) not in sys.path:
    sys.path.insert(0, str(_src))

# Mock webview and logging before importing gui.py to prevent file I/O.
# Restore core.logger immediately after import so this module-level mock does
# not leak into other tests (important under pytest-xdist worker collection).
sys.modules.setdefault("webview", MagicMock())
_core_logger_original = sys.modules.get("core.logger")
_core_logger_mock = MagicMock()
_core_logger_mock.initialize_logging = MagicMock(return_value=MagicMock())
_core_logger_mock.install_global_exception_hook = MagicMock()
_core_logger_mock.start_heartbeat = MagicMock(return_value=MagicMock())
_core_logger_mock.handle_unhandled_exception = MagicMock()
sys.modules["core.logger"] = _core_logger_mock
try:
    from python import gui as gui_module
    from python.gui import (
        LauncherAPI,
        _api_ready,
        _clear_shutdown_marker,
        _shutdown_in_progress,
        _shutdown_pending,
        _write_shutdown_marker,
    )
finally:
    if _core_logger_original is not None:
        sys.modules["core.logger"] = _core_logger_original
    else:
        sys.modules.pop("core.logger", None)


class TestApiReady:
    """Tests for the _api_ready health check."""

    def test_api_ready_when_health_endpoint_responds(self, monkeypatch):
        mock_resp = MagicMock()
        mock_resp.status = 200
        # urlopen is used as a context manager
        mock_cm = MagicMock(
            __enter__=MagicMock(return_value=mock_resp),
            __exit__=MagicMock(return_value=False),
        )
        monkeypatch.setattr("urllib.request.urlopen", MagicMock(return_value=mock_cm))
        assert _api_ready(timeout=1.0) is True

    def test_api_ready_false_when_connection_fails(self, monkeypatch):
        import urllib.request

        monkeypatch.setattr(
            urllib.request,
            "urlopen",
            MagicMock(side_effect=urllib.error.URLError("Connection refused")),
        )
        assert _api_ready(timeout=0.1) is False

    def test_api_ready_false_on_timeout(self, monkeypatch):
        import urllib.request

        monkeypatch.setattr(
            urllib.request, "urlopen", MagicMock(side_effect=TimeoutError())
        )
        assert _api_ready(timeout=0.1) is False


class TestLauncherAPIStatus:
    """Tests for LauncherAPI.get_api_status."""

    def test_status_offline_when_nothing_running(self, monkeypatch):
        monkeypatch.setattr("python.gui._api_ready", lambda **kw: False)
        api = LauncherAPI()
        assert api.get_api_status() == "offline"

    def test_status_running_when_api_responds(self, monkeypatch):
        monkeypatch.setattr("python.gui._api_ready", lambda **kw: True)
        api = LauncherAPI()
        assert api.get_api_status() == "running"

    def test_status_starting_when_system_process_alive(self, monkeypatch):
        monkeypatch.setattr("python.gui._api_ready", lambda **kw: False)
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        monkeypatch.setattr("python.gui._full_system_proc", mock_proc)
        api = LauncherAPI()
        assert api.get_api_status() == "starting"


class TestStartExecutableResolution:
    """Tests for supervisor path resolution in flat and versioned layouts."""

    def test_prefers_install_root_binary_in_versioned_layout(
        self, monkeypatch, tmp_path
    ):
        root = tmp_path / "release"
        active_core = root / "app-v2.0.0" / "core"
        root_exe = root / f"start{gui_module.SUFFIX}"
        stale_exe = active_core.parent / f"start{gui_module.SUFFIX}"
        root.mkdir()
        active_core.mkdir(parents=True)
        root_exe.write_text("")
        stale_exe.write_text("")

        monkeypatch.setattr(gui_module, "ROOT_DIR", root)
        monkeypatch.setattr(gui_module, "BASE_DIR", active_core)

        assert gui_module._find_start_executable() == root_exe.resolve()

    def test_falls_back_to_app_dir_when_root_binary_missing(
        self, monkeypatch, tmp_path
    ):
        root = tmp_path / "release"
        active_app = root / "app-v2.0.0"
        active_core = active_app / "core"
        active_exe = active_app / f"start{gui_module.SUFFIX}"
        active_core.mkdir(parents=True)
        active_exe.write_text("")

        monkeypatch.setattr(gui_module, "ROOT_DIR", root)
        monkeypatch.setattr(gui_module, "BASE_DIR", active_core)

        assert gui_module._find_start_executable() == active_exe.resolve()

    def test_returns_expected_root_path_when_missing(self, monkeypatch, tmp_path):
        root = tmp_path / "release"
        monkeypatch.setattr(gui_module, "ROOT_DIR", root)
        monkeypatch.setattr(gui_module, "BASE_DIR", root / "app-v2.0.0" / "core")

        assert (
            gui_module._find_start_executable()
            == (root / f"start{gui_module.SUFFIX}").resolve()
        )


class TestLauncherAPIStartSystem:
    """Tests for LauncherAPI.start_system."""

    def test_returns_already_running_when_system_running(self, monkeypatch):
        monkeypatch.setattr("python.gui._full_system_proc", MagicMock())
        api = LauncherAPI()
        assert api.start_system() == "already_running"

    def test_returns_missing_when_start_exe_not_found(self, monkeypatch, tmp_path):
        fake_exe = tmp_path / "nonexistent.bin"
        monkeypatch.setattr("python.gui.START_EXE", fake_exe)
        monkeypatch.setattr("python.gui._full_system_proc", None)
        api = LauncherAPI()
        result = api.start_system()
        assert result.startswith("missing:")

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows-only CREATE_NO_WINDOW")
    def test_starts_system_process(self, monkeypatch, tmp_path):
        fake_exe = tmp_path / "start.exe"
        fake_exe.write_text("")
        monkeypatch.setattr("python.gui.START_EXE", fake_exe)
        monkeypatch.setattr("python.gui._full_system_proc", None)
        monkeypatch.setattr("python.gui.IS_WINDOWS", True)

        mock_popen = MagicMock()
        mock_popen.return_value.pid = 67890
        monkeypatch.setattr("subprocess.Popen", mock_popen)

        api = LauncherAPI()
        result = api.start_system()
        assert result == "started"
        mock_popen.assert_called_once()

    @pytest.mark.skipif(sys.platform != "win32", reason="needs_password guard on Linux")
    def test_returns_error_on_process_failure(self, monkeypatch, tmp_path):
        fake_exe = tmp_path / "start.exe"
        fake_exe.write_text("")
        monkeypatch.setattr("python.gui.START_EXE", fake_exe)
        monkeypatch.setattr("python.gui._full_system_proc", None)
        monkeypatch.setattr("python.gui.IS_WINDOWS", True)

        monkeypatch.setattr(
            "subprocess.Popen", MagicMock(side_effect=OSError("Permission denied"))
        )

        api = LauncherAPI()
        result = api.start_system()
        assert result.startswith("error:")

    def test_returns_needs_password_on_linux_nonroot(self, monkeypatch, tmp_path):
        fake_exe = tmp_path / "start.exe"
        fake_exe.write_text("")
        monkeypatch.setattr("python.gui.START_EXE", fake_exe)
        monkeypatch.setattr("python.gui._full_system_proc", None)
        monkeypatch.setattr("python.gui.IS_WINDOWS", False)

        api = LauncherAPI()
        result = api.start_system()
        assert result == "needs_password"

    def test_repairs_runtime_link_before_elevated_start(
        self, monkeypatch, tmp_path, symlink_or_skip
    ):
        """Broken root _internal symlink is repaired before sudo start.bin."""
        root = tmp_path / "release"
        app_core = root / "app-v2.0.0" / "core"
        runtime = app_core / "runtime" / "_internal"
        runtime.mkdir(parents=True)
        (runtime / "libpython3.12.so.1.0").write_bytes(b"lib")
        symlink_or_skip(app_core / "_internal", "runtime/_internal")
        symlink_or_skip(root / "_internal", "core/runtime/_internal")
        (root / "start.bin").write_bytes(b"start")

        monkeypatch.setattr(gui_module, "ROOT_DIR", root)
        monkeypatch.setattr(gui_module, "BASE_DIR", app_core)
        monkeypatch.setattr(gui_module, "IS_WINDOWS", False)
        monkeypatch.setattr(gui_module, "START_EXE", root / "start.bin")
        monkeypatch.setattr(gui_module, "_full_system_proc", None)
        monkeypatch.setattr(
            "shutil.which",
            lambda name: "/usr/bin/sudo" if name == "sudo" else f"/bin/{name}",
        )

        popen_calls = []

        def fake_popen(cmd, **kwargs):
            popen_calls.append(cmd)
            proc = MagicMock()
            proc.stdin = None
            proc.poll.return_value = None
            proc.pid = 4242
            return proc

        monkeypatch.setattr("subprocess.Popen", fake_popen)
        monkeypatch.setattr(gui_module.time, "sleep", lambda _s: None)

        result = LauncherAPI().start_system_with_password("secret")

        assert result == "started"
        assert (root / "_internal" / "libpython3.12.so.1.0").is_file()
        assert popen_calls
        cmd = popen_calls[0]
        assert cmd[:4] == ["/usr/bin/sudo", "-S", "-p", ""]
        # Password must never be passed as an argument.
        assert "secret" not in cmd
        # The started program gets /dev/null on stdin so an unused sudo
        # password cannot leak into the app console/logs.
        assert 'exec </dev/null; exec "$1"' in cmd
        assert cmd[-1] == str(root / "start.bin")

    def test_wrong_password_returns_error(self, monkeypatch, tmp_path):
        """Wrong sudo password is reported instead of getting stuck in Starting."""
        from python import gui as gui_module

        root = tmp_path / "install"
        root.mkdir()
        app_core = root / "app-v2.0.0" / "core"
        app_core.mkdir(parents=True)
        (root / "start.bin").write_bytes(b"start")

        monkeypatch.setattr(gui_module, "ROOT_DIR", root)
        monkeypatch.setattr(gui_module, "BASE_DIR", app_core)
        monkeypatch.setattr(gui_module, "IS_WINDOWS", False)
        monkeypatch.setattr(gui_module, "START_EXE", root / "start.bin")
        monkeypatch.setattr(gui_module, "_full_system_proc", None)
        monkeypatch.setattr(gui_module, "_start_error", None)
        monkeypatch.setattr(gui_module, "_start_log_file", None)
        monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/sudo")

        def fake_popen(cmd, **kwargs):
            proc = MagicMock()
            proc.stdin = MagicMock()
            proc.poll.return_value = 1
            proc.returncode = 1
            proc.pid = 4242
            return proc

        monkeypatch.setattr("subprocess.Popen", fake_popen)
        monkeypatch.setattr(gui_module.time, "sleep", lambda _s: None)

        result = LauncherAPI().start_system_with_password("wrong")

        assert result == "wrong_password"
        assert gui_module._full_system_proc is None

    def test_wrong_password_detected_after_pam_delay(self, monkeypatch, tmp_path):
        """Delayed PAM auth failure is still reported as wrong password."""
        from python import gui as gui_module

        root = tmp_path / "install"
        root.mkdir()
        app_core = root / "app-v2.0.0" / "core"
        app_core.mkdir(parents=True)
        (root / "start.bin").write_bytes(b"start")

        monkeypatch.setattr(gui_module, "ROOT_DIR", root)
        monkeypatch.setattr(gui_module, "BASE_DIR", app_core)
        monkeypatch.setattr(gui_module, "IS_WINDOWS", False)
        monkeypatch.setattr(gui_module, "START_EXE", root / "start.bin")
        monkeypatch.setattr(gui_module, "_full_system_proc", None)
        monkeypatch.setattr(gui_module, "_start_error", None)
        monkeypatch.setattr(gui_module, "_start_log_file", None)
        monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/sudo")

        polls = {"count": 0}

        def fake_popen(cmd, **kwargs):
            proc = MagicMock()
            proc.stdin = MagicMock()
            proc.pid = 4242

            def poll():
                polls["count"] += 1
                # Simulate PAM delay: sudo stays alive briefly, then rejects.
                if polls["count"] < 5:
                    return None
                # Real sudo writes to stderr (redirected to the log file).
                (app_core / "logs" / "full_system.log").write_text(
                    "sudo: 1 incorrect password attempt\n", encoding="utf-8"
                )
                proc.returncode = 1
                return 1

            proc.poll.side_effect = poll
            proc.returncode = None
            return proc

        monkeypatch.setattr("subprocess.Popen", fake_popen)
        monkeypatch.setattr(gui_module.time, "sleep", lambda _s: None)

        result = LauncherAPI().start_system_with_password("wrong")

        assert result == "wrong_password"
        assert gui_module._full_system_proc is None


class TestLauncherAPIStop:
    """Tests for LauncherAPI.stop_system."""

    def test_returns_not_running_when_no_process(self):
        api = LauncherAPI()
        assert api.stop_system() == "not_running"

    def test_stops_system_process(self, monkeypatch):
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        monkeypatch.setattr("python.gui._full_system_proc", mock_proc)
        monkeypatch.setattr("python.gui.IS_WINDOWS", True)
        monkeypatch.setattr("python.gui._write_shutdown_marker", lambda: None)

        mock_run = MagicMock()
        monkeypatch.setattr("subprocess.run", mock_run)

        api = LauncherAPI()
        assert api.stop_system() == "stopped"
        mock_run.assert_called_once()

    def test_stops_system_process_on_linux(self, monkeypatch):
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        monkeypatch.setattr("python.gui._full_system_proc", mock_proc)
        monkeypatch.setattr("python.gui.IS_WINDOWS", False)
        monkeypatch.setattr("python.gui._write_shutdown_marker", lambda: None)

        api = LauncherAPI()
        result = api.stop_system()
        assert result == "stopped"
        mock_proc.terminate.assert_called_once()

    def test_stop_system_writes_marker(self, monkeypatch):
        marker_written = []
        monkeypatch.setattr(
            "python.gui._write_shutdown_marker", lambda: marker_written.append(True)
        )
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        monkeypatch.setattr("python.gui._full_system_proc", mock_proc)
        monkeypatch.setattr("python.gui.IS_WINDOWS", True)
        monkeypatch.setattr("subprocess.run", MagicMock())

        api = LauncherAPI()
        api.stop_system()
        assert len(marker_written) == 1


class TestLauncherAPICloseFlow:
    """Tests for the unsaved-changes close flow (backward compatibility)."""

    def test_approve_close_sets_flag(self):
        api = LauncherAPI()
        api.approve_close()
        assert api._approved is True

    def test_close_requested_initially_false(self):
        api = LauncherAPI()
        assert api.close_requested() is False

    def test_reset_close_request_clears_flag(self):
        api = LauncherAPI()
        api._close_requested = True
        api.reset_close_request()
        assert api.close_requested() is False

    def test_close_for_update_destroys_window(self, monkeypatch):
        mock_window = MagicMock()
        monkeypatch.setattr("python.gui._window", mock_window)

        api = LauncherAPI()
        assert api.close_for_update() == "closing"
        mock_window.destroy.assert_called_once()

    def test_close_for_update_without_window(self, monkeypatch):
        monkeypatch.setattr("python.gui._window", None)

        api = LauncherAPI()
        assert api.close_for_update() == "closing"


class TestGuiAlreadyRunning:
    """Tests for the single-instance guard."""

    def test_no_lockfile_means_not_running(self, monkeypatch, tmp_path):
        from python.gui import _gui_already_running

        monkeypatch.setattr("python.gui.GUI_LOCKFILE", tmp_path / "nonexistent.lock")
        assert _gui_already_running() is False

    def test_lockfile_with_own_pid_is_not_running(self, monkeypatch, tmp_path):
        from python.gui import _gui_already_running

        lockfile = tmp_path / "gui.lock"
        import os

        lockfile.write_text(str(os.getpid()))
        monkeypatch.setattr("python.gui.GUI_LOCKFILE", lockfile)
        assert _gui_already_running() is False

    def test_main_exits_when_another_instance_running(self, monkeypatch):
        """main() should exit immediately if another GUI is already running."""
        opened_urls = []

        def mock_open(url, **kwargs):
            opened_urls.append(url)

        monkeypatch.setattr("python.gui._open_window", mock_open)
        monkeypatch.setattr("python.gui._gui_already_running", lambda: True)
        monkeypatch.setattr("sys.argv", ["gui.py"])

        from python.gui import main

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 0
        assert len(opened_urls) == 0


class TestGuiStartup:
    """Tests verifying GUI can start without API dependency."""

    def test_gui_py_imports_without_api_dependency(self):
        """Verify gui.py does not crash on import even if API is offline."""
        # The import at module level already happened in test setup
        # If we got here, the module imported successfully without API
        assert "python.gui" in sys.modules

    def test_launcher_html_exists(self):
        from python.gui import LAUNCHER_HTML

        assert LAUNCHER_HTML.exists(), f"Launcher HTML not found at {LAUNCHER_HTML}"

    def test_main_opens_launcher_when_api_offline(self, monkeypatch):
        """When API is offline, main() should call _open_window with launcher.html."""
        opened_urls = []

        def mock_open(url, **kwargs):
            opened_urls.append(url)

        monkeypatch.setattr("python.gui._open_window", mock_open)
        monkeypatch.setattr("python.gui._api_ready", lambda **kw: False)
        monkeypatch.setattr("python.gui._gui_already_running", lambda: False)
        monkeypatch.setattr("python.gui._check_xcb_cursor", lambda: True)
        monkeypatch.setattr("sys.argv", ["gui.py"])

        from python.gui import main

        main()

        assert len(opened_urls) == 1
        assert "launcher.html" in opened_urls[0]

    def test_main_opens_dashboard_when_api_online(self, monkeypatch):
        """When API is already running, main() should open the dashboard directly."""
        opened_urls = []

        def mock_open(url, **kwargs):
            opened_urls.append(url)

        monkeypatch.setattr("python.gui._open_window", mock_open)
        monkeypatch.setattr("python.gui._api_ready", lambda **kw: True)
        monkeypatch.setattr("python.gui._gui_already_running", lambda: False)
        monkeypatch.setattr("python.gui._check_xcb_cursor", lambda: True)
        monkeypatch.setattr("sys.argv", ["gui.py"])

        from python.gui import main

        main()

        assert len(opened_urls) == 1
        assert "/gui/index.html" in opened_urls[0]


class TestShutdownMarker:
    """Tests for the shutdown-pending marker file mechanism."""

    def test_write_creates_marker(self, monkeypatch, tmp_path):
        marker = tmp_path / "shutdown_pending"
        monkeypatch.setattr("python.gui.SHUTDOWN_PENDING", marker)
        _write_shutdown_marker()
        assert marker.exists()
        marker.unlink()

    def test_write_contains_pid(self, monkeypatch, tmp_path):
        import os

        marker = tmp_path / "shutdown_pending"
        monkeypatch.setattr("python.gui.SHUTDOWN_PENDING", marker)
        _write_shutdown_marker()
        assert marker.read_text() == str(os.getpid())
        marker.unlink()

    def test_clear_removes_marker(self, monkeypatch, tmp_path):
        marker = tmp_path / "shutdown_pending"
        marker.write_text("12345")
        monkeypatch.setattr("python.gui.SHUTDOWN_PENDING", marker)
        _clear_shutdown_marker()
        assert not marker.exists()

    def test_clear_noop_when_no_marker(self, monkeypatch, tmp_path):
        marker = tmp_path / "nonexistent"
        monkeypatch.setattr("python.gui.SHUTDOWN_PENDING", marker)
        _clear_shutdown_marker()

    def test_pending_returns_false_when_no_marker(self, monkeypatch, tmp_path):
        marker = tmp_path / "nonexistent"
        monkeypatch.setattr("python.gui.SHUTDOWN_PENDING", marker)
        assert _shutdown_pending() is False

    def test_pending_returns_true_when_pid_alive(self, monkeypatch, tmp_path):
        import os

        marker = tmp_path / "shutdown_pending"
        marker.write_text(str(os.getpid()))
        monkeypatch.setattr("python.gui.SHUTDOWN_PENDING", marker)
        assert _shutdown_pending() is True
        marker.unlink()

    def test_pending_returns_false_when_pid_dead(self, monkeypatch, tmp_path):
        marker = tmp_path / "shutdown_pending"
        marker.write_text("9999999")
        monkeypatch.setattr("python.gui.SHUTDOWN_PENDING", marker)
        assert _shutdown_pending() is False

    def test_shutdown_in_progress_false_without_state_file(self, monkeypatch, tmp_path):
        monkeypatch.setattr("python.gui.SHUTDOWN_STATE_FILE", tmp_path / "missing.json")
        assert _shutdown_in_progress() is False

    def test_shutdown_in_progress_true_for_recent_shutdown(self, monkeypatch, tmp_path):
        import json
        import time

        state = tmp_path / "shutdown_state.json"
        state.write_text(
            json.dumps({"phase": "CLEANUP", "timestamp": time.time()}),
            encoding="utf-8",
        )
        monkeypatch.setattr("python.gui.SHUTDOWN_STATE_FILE", state)
        assert _shutdown_in_progress() is True

    def test_shutdown_in_progress_false_for_stale_state(self, monkeypatch, tmp_path):
        import json
        import time

        state = tmp_path / "shutdown_state.json"
        state.write_text(
            json.dumps({"phase": "EXITED", "timestamp": time.time() - 9999}),
            encoding="utf-8",
        )
        monkeypatch.setattr("python.gui.SHUTDOWN_STATE_FILE", state)
        assert _shutdown_in_progress() is False

    def test_shutdown_in_progress_false_for_running_state(self, monkeypatch, tmp_path):
        import json
        import time

        state = tmp_path / "shutdown_state.json"
        state.write_text(
            json.dumps({"phase": "RUNNING", "timestamp": time.time()}),
            encoding="utf-8",
        )
        monkeypatch.setattr("python.gui.SHUTDOWN_STATE_FILE", state)
        assert _shutdown_in_progress() is False

    def test_main_opens_launcher_when_marker_exists(self, monkeypatch, tmp_path):
        opened_urls = []

        def mock_open(url, **kwargs):
            opened_urls.append(url)

        marker = tmp_path / "shutdown_pending"
        import os

        marker.write_text(str(os.getpid()))
        monkeypatch.setattr("python.gui.SHUTDOWN_PENDING", marker)
        monkeypatch.setattr("python.gui._open_window", mock_open)
        monkeypatch.setattr("python.gui._api_ready", lambda **kw: True)
        monkeypatch.setattr("python.gui._gui_already_running", lambda: False)
        monkeypatch.setattr("python.gui._check_xcb_cursor", lambda: True)
        monkeypatch.setattr("sys.argv", ["gui.py"])

        from python.gui import main

        main()

        assert len(opened_urls) == 1
        assert "launcher.html" in opened_urls[0]


class TestConnectRemote:
    """Tests for remote target validation and LauncherAPI.connect_remote."""

    def test_parse_remote_target_valid_inputs(self):
        from python.gui import _parse_remote_target

        assert _parse_remote_target("192.168.1.100", "29185") == (
            "http://192.168.1.100:29185",
            "",
        )
        assert _parse_remote_target("server.local", "8080") == (
            "http://server.local:8080",
            "",
        )
        assert _parse_remote_target("https://server.local", "443") == (
            "https://server.local:443",
            "",
        )
        assert _parse_remote_target("::1", "29185") == ("http://[::1]:29185", "")
        assert _parse_remote_target("[2001:db8::1]", "29185") == (
            "http://[2001:db8::1]:29185",
            "",
        )

    @pytest.mark.parametrize(
        ("host", "port"),
        [
            ("127.0.0.1@evil.example", "29185"),
            ("evil.example/foo", "29185"),
            ("evil.example?key=x", "29185"),
            ("http://user@evil.example", "29185"),
            ("bad host", "29185"),
            ("[::1", "29185"),
            ("ftp://evil.example", "29185"),
            ("", "29185"),
            ("127.0.0.1", "29185/foo"),
            ("127.0.0.1", "0"),
            ("127.0.0.1", "65536"),
            ("127.0.0.1", "abc"),
        ],
    )
    def test_parse_remote_target_rejects_injection(self, host, port):
        from python.gui import _parse_remote_target

        base, err = _parse_remote_target(host, port)
        assert base == ""
        assert err in ("invalid host", "invalid port")

    def test_no_redirect_handler_denies_redirects(self):
        from python.gui import _NoRedirectHandler

        assert (
            _NoRedirectHandler().redirect_request(
                None, None, 302, "", {}, "http://evil"
            )
            is None
        )

    def _mock_opener(self, monkeypatch, status=200):
        """Return a list that records every Request passed to the mocked opener."""
        import urllib.error

        requests: list = []

        def fake_open(req, timeout=5.0):
            requests.append(req)
            if status == 200:
                resp = MagicMock()
                resp.status = 200
                return MagicMock(
                    __enter__=MagicMock(return_value=resp),
                    __exit__=MagicMock(return_value=False),
                )
            raise urllib.error.HTTPError(req.full_url, status, "err", {}, None)

        monkeypatch.setattr(
            "urllib.request.build_opener",
            lambda *_handlers: MagicMock(open=MagicMock(side_effect=fake_open)),
        )
        return requests

    def test_connect_remote_success_sets_flag_and_navigates(self, monkeypatch):
        import threading

        monkeypatch.setattr("python.gui._remote_connected", threading.Event())
        monkeypatch.setattr("python.gui._window", MagicMock())
        requests = self._mock_opener(monkeypatch, status=200)

        assert LauncherAPI().connect_remote("192.168.1.50", "29185", "s3cret") == "ok"
        assert requests[0].full_url == "http://192.168.1.50:29185/api/v1/health"
        assert dict(requests[0].header_items())["X-api-key"] == "s3cret"
        gui_module._window.load_url.assert_called_once_with(
            "http://192.168.1.50:29185/gui/index.html?key=s3cret"
        )
        assert gui_module._remote_connected.is_set()

    def test_connect_remote_401_is_rejected(self, monkeypatch):
        import threading

        monkeypatch.setattr("python.gui._remote_connected", threading.Event())
        monkeypatch.setattr("python.gui._window", MagicMock())
        self._mock_opener(monkeypatch, status=401)

        assert (
            LauncherAPI().connect_remote("192.168.1.50", "29185", "wrong")
            == "error:invalid API key"
        )
        gui_module._window.load_url.assert_not_called()
        assert not gui_module._remote_connected.is_set()

    def test_connect_remote_rejects_invalid_host_before_network(self, monkeypatch):
        import threading

        monkeypatch.setattr("python.gui._remote_connected", threading.Event())
        monkeypatch.setattr("python.gui._window", MagicMock())
        requests = self._mock_opener(monkeypatch, status=200)

        assert (
            LauncherAPI().connect_remote("127.0.0.1@evil.example", "29185", "secret")
            == "error:invalid host"
        )
        assert requests == []
        gui_module._window.load_url.assert_not_called()

    def test_connect_remote_handles_value_error(self, monkeypatch):
        monkeypatch.setattr(
            "urllib.request.build_opener",
            MagicMock(
                return_value=MagicMock(
                    open=MagicMock(side_effect=ValueError("Invalid IPv6 URL"))
                )
            ),
        )
        assert LauncherAPI().connect_remote("[::1", "29185").startswith("error:")

    def test_connect_remote_navigation_failure_clears_flag(self, monkeypatch):
        import threading

        monkeypatch.setattr("python.gui._remote_connected", threading.Event())
        window = MagicMock()
        window.load_url.side_effect = RuntimeError("nav failed")
        monkeypatch.setattr("python.gui._window", window)
        self._mock_opener(monkeypatch, status=200)

        assert (
            LauncherAPI().connect_remote("192.168.1.50", "29185") == "error:nav failed"
        )
        assert not gui_module._remote_connected.is_set()

    def test_get_local_api_urls_uses_resolved_port(self, monkeypatch):
        monkeypatch.setattr(gui_module, "API_URL", "http://127.0.0.1:29199")
        monkeypatch.setattr(
            gui_module, "GUI_URL", "http://127.0.0.1:29199/gui/index.html"
        )
        assert LauncherAPI().get_local_api_urls() == {
            "api_url": "http://127.0.0.1:29199/api/v1/health",
            "gui_url": "http://127.0.0.1:29199/gui/index.html",
        }
