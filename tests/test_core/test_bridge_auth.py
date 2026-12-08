"""Tests for the per-install bridge authentication token."""

from core.bridge_auth import (
    BRIDGE_SECRET_FILE,
    ensure_bridge_secret,
    read_bridge_secret,
)


class TestBridgeSecret:
    def test_creates_and_reads_persisted_token(self, project_dir):
        token = ensure_bridge_secret()
        assert len(token) >= 32
        assert read_bridge_secret() == token
        secret_file = project_dir / "core" / "runtime" / BRIDGE_SECRET_FILE
        assert secret_file.read_text(encoding="utf-8") == token

    def test_reuses_existing_token(self):
        first = ensure_bridge_secret()
        second = ensure_bridge_secret()
        assert first == second

    def test_regenerates_short_token(self, project_dir):
        secret_file = project_dir / "core" / "runtime" / BRIDGE_SECRET_FILE
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        secret_file.write_text("too-short", encoding="utf-8")

        token = ensure_bridge_secret()

        assert token != "too-short"
        assert len(token) >= 32
        assert read_bridge_secret() == token
