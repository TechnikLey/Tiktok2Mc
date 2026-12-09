"""Tests for the event trace and its diagnostics endpoints."""

from __future__ import annotations

import pytest


@pytest.fixture()
def trace_service():
    """Return a fresh trace service, independent of the process singleton."""
    from core.api.services.event_trace import EventTraceService

    return EventTraceService(max_entries=5)


def _parse_with(monkeypatch, triggers):
    from core.api.services.actions import ActionsService

    monkeypatch.setattr(ActionsService, "parse", lambda self, **kwargs: triggers)


class TestEventTraceService:
    def test_records_and_explains_enabled_trigger(self, trace_service, monkeypatch):
        _parse_with(
            monkeypatch,
            [
                {
                    "name": "follow",
                    "enabled": True,
                    "commands": ["say hi"],
                }
            ],
        )
        trace_service.record("tiktok.follow", {"user": "alice"})

        snapshot = trace_service.snapshot()

        assert snapshot["total"] == 1
        entry = snapshot["entries"][0]
        assert entry["user"] == "alice"
        assert entry["explanation"]["status"] == "matched"
        assert entry["explanation"]["candidates"] == ["follow"]
        assert entry["explanation"]["triggers"][0]["command_count"] == 1

    def test_disabled_trigger_is_explained(self, trace_service, monkeypatch):
        _parse_with(
            monkeypatch,
            [{"name": "follow", "enabled": False, "commands": ["say hi"]}],
        )
        trace_service.record("tiktok.follow", {})

        explanation = trace_service.snapshot()["entries"][0]["explanation"]

        assert explanation["status"] == "disabled"

    def test_enabled_trigger_without_commands(self, trace_service, monkeypatch):
        _parse_with(
            monkeypatch,
            [{"name": "follow", "enabled": True, "commands": []}],
        )
        trace_service.record("tiktok.follow", {})

        assert (
            trace_service.snapshot()["entries"][0]["explanation"]["status"]
            == "no_commands"
        )

    def test_unknown_event_has_no_trigger(self, trace_service, monkeypatch):
        _parse_with(
            monkeypatch, [{"name": "follow", "enabled": True, "commands": ["x"]}]
        )
        trace_service.record("tiktok.like", {})

        explanation = trace_service.snapshot()["entries"][0]["explanation"]

        assert explanation["status"] == "no_trigger"
        assert explanation["candidates"] == ["like"]

    def test_gift_tries_name_then_id(self, trace_service, monkeypatch):
        _parse_with(
            monkeypatch,
            [{"name": "Rose", "enabled": True, "commands": ["say rose"]}],
        )
        trace_service.record(
            "tiktok.gift",
            {"gift_name": " Rose ", "gift_id": "5655"},
        )

        explanation = trace_service.snapshot()["entries"][0]["explanation"]

        assert explanation["candidates"] == ["rose", "5655"]
        assert explanation["status"] == "matched"

    def test_non_tiktok_event_is_not_dispatched(self, trace_service, monkeypatch):
        _parse_with(monkeypatch, [])
        trace_service.record("mygame.player_death", {})

        assert (
            trace_service.snapshot()["entries"][0]["explanation"]["status"]
            == "not_tiktok"
        )

    def test_ring_buffer_is_bounded(self, trace_service, monkeypatch):
        _parse_with(monkeypatch, [])
        for index in range(8):
            trace_service.record("custom.event", {"user": str(index)})

        snapshot = trace_service.snapshot(limit=200)

        assert snapshot["total"] == 5
        assert snapshot["entries"][0]["user"] == "7"
        assert snapshot["entries"][-1]["user"] == "3"

    def test_actions_error_is_reported_without_failing(
        self, trace_service, monkeypatch
    ):
        from core.api.services.actions import ActionsService

        def explode(self, **kwargs):
            raise RuntimeError("actions unreadable")

        monkeypatch.setattr(ActionsService, "parse", explode)
        trace_service.record("tiktok.follow", {})

        snapshot = trace_service.snapshot()

        assert snapshot["actions_error"] == "actions unreadable"
        assert snapshot["entries"][0]["explanation"]["status"] == "actions_error"

    def test_clear_returns_removed_count(self, trace_service):
        trace_service.record("custom.one", {})
        trace_service.record("custom.two", {})

        assert trace_service.clear() == 2
        assert trace_service.snapshot()["total"] == 0


class TestEventTraceEndpoints:
    @pytest.fixture(autouse=True)
    def _clear_trace(self):
        from core.api.services.event_trace import get_event_trace_service

        get_event_trace_service().clear()
        yield
        get_event_trace_service().clear()

    def test_injected_event_appears_in_trace(self, client):
        resp = client.post(
            "/api/v1/events",
            json={"type": "custom.ping", "data": {"user": "bob"}},
        )
        assert resp.status_code == 200

        trace = client.get("/api/v1/events/trace").json()

        assert trace["total"] == 1
        entry = trace["entries"][0]
        assert entry["type"] == "custom.ping"
        assert entry["source"] == "external"
        assert entry["explanation"]["status"] == "not_tiktok"

    def test_ingest_records_requested_trigger(self, client):
        resp = client.post(
            "/api/v1/events/ingest",
            json={"type": "mygame.death", "data": {"player": "Notch"}},
        )
        assert resp.status_code == 200

        trace = client.get("/api/v1/events/trace?limit=1").json()

        assert trace["entries"][0]["type"] == "mygame.death"

    def test_delete_clears_trace(self, client):
        client.post("/api/v1/events", json={"type": "custom.ping", "data": {}})

        cleared = client.delete("/api/v1/events/trace")
        assert cleared.status_code == 200
        assert cleared.json()["removed"] == 1

        assert client.get("/api/v1/events/trace").json()["total"] == 0
