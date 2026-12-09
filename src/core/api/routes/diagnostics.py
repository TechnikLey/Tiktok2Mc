"""Diagnostics API endpoints — expose runtime health and diagnostics."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from core.api.eventbus import event_bus
from core.api.registry import get_registry
from core.api.services.bridge_metrics import get_bridge_metrics_service
from core.api.tiktok_live import get_tiktok_live_tracker
from core.diagnostics import generate_diagnostics_markdown, generate_diagnostics_report
from core.error_codes import list_all_codes
from core.health_monitor import get_health_monitor

log = logging.getLogger(__name__)

router = APIRouter(tags=["Diagnostics"])

_crash_manager = None


def set_crash_manager(cm: Any) -> None:
    """Register the crash manager used by the diagnostics report and crash-history endpoint.

    Args:
        cm: Crash manager instance, or ``None`` to clear the current one."""

    global _crash_manager
    _crash_manager = cm


@router.get("/diagnostics")
async def get_diagnostics():
    """Return a full JSON diagnostics report of the application health."""
    try:
        report = generate_diagnostics_report(_crash_manager)
        return report
    except Exception as e:  # any unexpected error becomes an HTTP 500
        log.exception("Failed to generate diagnostics report")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/diagnostics/markdown")
async def get_diagnostics_markdown():
    """Return a human-readable Markdown diagnostics report."""
    try:
        md = generate_diagnostics_markdown(_crash_manager)
        from fastapi.responses import PlainTextResponse

        return PlainTextResponse(md, media_type="text/markdown")
    except Exception as e:  # any unexpected error becomes an HTTP 500
        log.exception("Failed to generate diagnostics markdown")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/diagnostics/health")
async def get_health_summary():
    """Return a concise health summary."""
    try:
        health = get_health_monitor()
        return health.summary()
    except Exception as e:  # any unexpected error becomes an HTTP 500
        log.exception("Failed to get health summary")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/diagnostics/metrics")
async def get_runtime_metrics():
    """Return live runtime counters for the diagnostics dashboard.

    Combines the bridge's own ``/metrics`` counters (best effort), event-bus
    queue/drop statistics, plugin counts, the TikTok tracker snapshot and the
    health summary. A missing bridge or tracker leaves the related fields
    empty instead of failing the whole response.
    """
    bridge_metrics: dict[str, Any] = {}
    try:
        bridge_metrics = await get_bridge_metrics_service().get_metrics()
    except Exception as exc:  # bridge may be down while the API is up
        log.debug("Failed to fetch bridge metrics: %s", exc)

    tracker: dict[str, Any] = {}
    try:
        tracker = get_tiktok_live_tracker().snapshot()
    except Exception as exc:  # tracker is optional in tests/headless setups
        log.debug("Failed to read TikTok tracker: %s", exc)

    try:
        plugins = get_registry().list()
        health = get_health_monitor().summary()
    except Exception as exc:  # any unexpected error becomes an HTTP 500
        log.exception("Failed to collect runtime metrics")
        raise HTTPException(status_code=500, detail=str(exc))

    return {
        "bridge": bridge_metrics,
        "event_bus": event_bus.stats(),
        "plugins": {
            "active": sum(1 for p in plugins if p.enabled),
            "total": len(plugins),
        },
        "tiktok": tracker,
        "health": health,
    }


@router.get("/diagnostics/error-codes")
async def get_error_codes(
    subsystem: str | None = Query(None, description="Filter by subsystem prefix"),
):
    """Return all registered error codes, optionally filtered by subsystem."""
    codes = list_all_codes()
    if subsystem:
        codes = [c for c in codes if c.subsystem.value == subsystem.upper()]
    return {
        "total": len(codes),
        "codes": [c.to_dict() for c in codes],
    }


@router.get("/diagnostics/crash-history")
async def get_crash_history():
    """Return the crash history from the crash manager."""
    if _crash_manager is not None:
        return {
            "crash_count": _crash_manager.get_crash_count(),
            "history": _crash_manager.get_crash_history(),
        }
    return {"crash_count": 0, "history": []}
