"""Tests for shared central API port / base URL resolution."""

from __future__ import annotations

import json
import urllib.request

import pytest

from core import api_base


@pytest.fixture(autouse=True)
def _clean_api_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ambient API environment variables out of resolution tests."""
    monkeypatch.delenv(api_base.API_BASE_ENV, raising=False)
    monkeypatch.delenv(api_base.RESOLVED_API_PORT_ENV, raising=False)


class TestGetApiPort:
    def test_default_when_unset(self) -> None:
        assert api_base.get_api_port() == api_base.DEFAULT_API_PORT

    def test_uses_resolved_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(api_base.RESOLVED_API_PORT_ENV, "29200")
        assert api_base.get_api_port() == 29200

    def test_accepts_upper_bound(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(api_base.RESOLVED_API_PORT_ENV, "65535")
        assert api_base.get_api_port() == 65535

    @pytest.mark.parametrize("raw", ["", "abc", "0", "-1", "65536"])
    def test_invalid_or_out_of_range_falls_back(
        self, monkeypatch: pytest.MonkeyPatch, raw: str
    ) -> None:
        monkeypatch.setenv(api_base.RESOLVED_API_PORT_ENV, raw)
        assert api_base.get_api_port() == api_base.DEFAULT_API_PORT


class TestGetApiBaseUrl:
    def test_default_base(self) -> None:
        assert (
            api_base.get_api_base_url()
            == f"http://127.0.0.1:{api_base.DEFAULT_API_PORT}/api/v1"
        )

    def test_follows_resolved_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(api_base.RESOLVED_API_PORT_ENV, "29201")
        assert api_base.get_api_base_url() == "http://127.0.0.1:29201/api/v1"

    def test_explicit_override_wins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(api_base.RESOLVED_API_PORT_ENV, "29201")
        monkeypatch.setenv(api_base.API_BASE_ENV, "http://10.0.0.2:9999/api/v1/")
        assert api_base.get_api_base_url() == "http://10.0.0.2:9999/api/v1"

    def test_late_env_change_is_honoured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from core.api.client import PluginAPIClient
        from core.api.launcher import _get_api_base

        monkeypatch.setenv(api_base.RESOLVED_API_PORT_ENV, "29202")
        assert PluginAPIClient().base_url == "http://127.0.0.1:29202/api/v1"
        assert _get_api_base() == "http://127.0.0.1:29202/api/v1"


class TestOverlayDispatchUsesResolvedPort:
    def test_posts_to_resolved_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from core.overlay_utils import OverlayManager

        monkeypatch.setenv(api_base.RESOLVED_API_PORT_ENV, "29203")
        calls: list[str] = []

        def _mock_urlopen(req: urllib.request.Request, *_a: object, **_kw: object):
            calls.append(req.full_url)
            return _make_response({"ok": True})

        monkeypatch.setattr(urllib.request, "urlopen", _mock_urlopen)
        mgr = OverlayManager()
        assert mgr.dispatch("Title", "Sub", 5, "default") is True
        assert calls == ["http://127.0.0.1:29203/api/v1/overlay/display"]


class TestSpotifyRedirectResolution:
    def test_template_uses_resolved_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from plugins.spotify.main import _resolve_redirect_uri

        monkeypatch.setenv(api_base.RESOLVED_API_PORT_ENV, "29204")
        assert (
            _resolve_redirect_uri(
                "http://127.0.0.1:{api_port}/api/v1/plugins/oauth/callback?name=spotify-control"
            )
            == "http://127.0.0.1:29204/api/v1/plugins/oauth/callback?name=spotify-control"
        )

    def test_legacy_default_uses_resolved_port(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from plugins.spotify.main import _resolve_redirect_uri

        monkeypatch.setenv(api_base.RESOLVED_API_PORT_ENV, "29205")
        assert (
            _resolve_redirect_uri(
                f"http://127.0.0.1:{api_base.DEFAULT_API_PORT}/api/v1/plugins/oauth/callback?name=spotify-control"
            )
            == "http://127.0.0.1:29205/api/v1/plugins/oauth/callback?name=spotify-control"
        )

    def test_custom_uri_is_untouched(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from plugins.spotify.main import _resolve_redirect_uri

        monkeypatch.setenv(api_base.RESOLVED_API_PORT_ENV, "29206")
        custom = "http://localhost:8888/callback"
        assert _resolve_redirect_uri(custom) == custom


def _make_response(payload: dict[str, object]):
    """Build a minimal ``urlopen`` response object for JSON payloads."""

    class _Response:
        status = 200

        def read(self) -> bytes:
            return json.dumps(payload).encode()

        def __enter__(self):
            return self

        def __exit__(self, *_a: object) -> None:
            return None

    return _Response()
