"""Tests for the aggregated runtime metrics endpoint."""

from __future__ import annotations

from types import SimpleNamespace


def test_metrics_endpoint_aggregates_sources(client, monkeypatch):
    from core.api.routes import diagnostics

    async def fake_bridge_metrics():
        return {
            "rcon_queue_size": 3,
            "trigger_queue_size": 5,
            "events_per_minute": 42,
            "gift_value_usd_today": 1.5,
        }

    bridge = SimpleNamespace(get_metrics=fake_bridge_metrics)
    tracker = SimpleNamespace(
        snapshot=lambda: {"connected": True, "username": "streamer"}
    )
    monkeypatch.setattr(diagnostics, "get_bridge_metrics_service", lambda: bridge)
    monkeypatch.setattr(diagnostics, "get_tiktok_live_tracker", lambda: tracker)

    resp = client.get("/api/v1/diagnostics/metrics")

    assert resp.status_code == 200
    body = resp.json()
    assert body["bridge"]["events_per_minute"] == 42
    assert body["tiktok"] == {"connected": True, "username": "streamer"}
    assert "dropped" in body["event_bus"]
    assert "subscriber_queues" in body["event_bus"]
    assert "active" in body["plugins"]
    assert "total" in body["plugins"]
    assert "uptime_seconds" in body["health"]


def test_metrics_endpoint_survives_bridge_failure(client, monkeypatch):
    from core.api.routes import diagnostics

    class BrokenBridge:
        async def get_metrics(self):
            raise RuntimeError("bridge offline")

    monkeypatch.setattr(
        diagnostics, "get_bridge_metrics_service", lambda: BrokenBridge()
    )
    monkeypatch.setattr(
        diagnostics,
        "get_tiktok_live_tracker",
        lambda: SimpleNamespace(snapshot=lambda: {"connected": False}),
    )

    resp = client.get("/api/v1/diagnostics/metrics")

    assert resp.status_code == 200
    assert resp.json()["bridge"] == {}
