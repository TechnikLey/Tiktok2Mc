"""Tests for the supervised background gift image loader."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import patch

import pytest

import core.api.gift_image_loader as loader_module
from core.api.gift_image_loader import GiftImageLoader, get_gift_image_loader


@pytest.fixture(autouse=True)
def _reset_loader():
    """Ensure each test starts with a fresh loader singleton."""
    loader_module._loader = None
    yield
    loader_module._loader = None


def test_singleton():
    """get_gift_image_loader returns one shared instance."""
    assert get_gift_image_loader() is get_gift_image_loader()


@pytest.mark.asyncio
async def test_start_runs_sync_in_background_and_publishes_progress():
    """The loader publishes initial and final progress without blocking start()."""
    loader = GiftImageLoader()
    published = []

    async def _publish(event_type, data):
        published.append((event_type, data))

    def _fake_sync(*_args, **kwargs):
        on_progress = kwargs["image_progress"]
        on_progress(0, 0, 2)
        on_progress(1, 0, 2)
        on_progress(2, 0, 2)
        return {"ok": True, "total": 2}

    with (
        patch.object(loader_module.event_bus, "publish", side_effect=_publish),
        patch.object(loader_module, "sync_gifts", side_effect=_fake_sync),
        patch.object(loader_module, "get_crash_manager"),
    ):
        assert loader.start(source="official") is True
        assert loader.start() is False
        # Allow the worker thread + run_coroutine_threadsafe callbacks to settle.
        for _ in range(50):
            await asyncio.sleep(0.02)
            if not loader.snapshot()["active"]:
                break
        await asyncio.sleep(0.05)

    state = loader.snapshot()
    assert state["active"] is False
    assert state["downloaded"] == 2
    assert state["total"] == 2
    assert state["error"] == ""
    assert any(t == loader_module.EVENT_TYPE for t, _ in published)
    assert published[-1][1]["active"] is False


@pytest.mark.asyncio
async def test_start_reports_failure_as_degraded():
    """A failed sync marks the loader inactive and reports degraded state."""
    loader = GiftImageLoader()

    async def _publish(_event_type, _data):
        return None

    with (
        patch.object(loader_module.event_bus, "publish", side_effect=_publish),
        patch.object(loader_module, "sync_gifts", side_effect=RuntimeError("boom")),
        patch.object(loader_module, "get_crash_manager"),
        patch.object(loader_module, "report_degraded") as degraded,
    ):
        assert loader.start() is True
        for _ in range(50):
            await asyncio.sleep(0.02)
            if not loader.snapshot()["active"]:
                break

    assert loader.snapshot()["active"] is False
    assert "boom" in loader.snapshot()["error"]
    degraded.assert_called_once()


def test_gifts_sync_route_starts_loader_from_worker_thread(client):
    """POST /gifts/sync marshals loader startup onto the API event loop."""
    with (
        patch("core.gift_sync.sync_gifts", return_value={"ok": True, "total": 1}),
        patch.object(
            loader_module, "sync_gifts", return_value={"ok": True, "total": 1}
        ),
        patch.object(loader_module, "get_crash_manager"),
    ):
        resp = client.post("/api/v1/gifts/sync", json={"source": "official"})
        assert resp.status_code == 200
        assert resp.json()["total"] == 1
        deadline = time.monotonic() + 3
        while (
            get_gift_image_loader().snapshot()["active"] and time.monotonic() < deadline
        ):
            time.sleep(0.02)
    assert get_gift_image_loader().snapshot()["active"] is False
