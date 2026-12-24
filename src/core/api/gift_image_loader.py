"""Non-blocking background loader for the gift catalog and its images.

Release builds deliberately omit ``assets/gifts_picture``; gift icons are
fetched on first start instead. Because a fresh install can need ~1000 icon
downloads (tens of seconds), the catalog sync and icon download run in a
supervised background task so API startup, the GUI and live-stream handling
are never blocked.

Progress is published on the in-process event bus as ``gift_images.progress``
events (throttled to avoid flooding the SSE stream) and mirrored in
:meth:`GiftImageLoader.snapshot` so ``GET /status`` can restore the indicator
when a dashboard connects mid-download.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from core.api.eventbus import event_bus
from core.crash_manager import get_crash_manager
from core.degraded import report_degraded
from core.error_codes import CONFIG_0009
from core.gift_sync import sync_gifts

log = logging.getLogger(__name__)

EVENT_TYPE = "gift_images.progress"
_PROGRESS_INTERVAL = 0.75


class GiftImageLoader:
    """Supervise a single background gift catalog + icon download run."""

    def __init__(self) -> None:
        """Create an idle loader with no running task."""
        self._task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._last_publish = 0.0
        self._state: dict[str, Any] = {
            "active": False,
            "total": 0,
            "downloaded": 0,
            "failed": 0,
            "error": "",
        }

    def snapshot(self) -> dict[str, Any]:
        """Return a copy of the current download progress state."""
        return dict(self._state)

    def bind_loop(self) -> None:
        """Remember the running API event loop for cross-thread ``start()`` calls."""
        self._loop = asyncio.get_running_loop()

    def start(self, source: str = "auto") -> bool:
        """Start the background sync unless one is already running.

        Safe to call from an async context (API lifespan) or from a sync
        FastAPI worker thread (``POST /gifts/sync``): in the latter case the
        call is marshalled onto the API event loop remembered from startup.

        Args:
            source: Gift catalog source chain (``auto``, ``official`` or
                ``fallback``).

        Returns:
            ``True`` when a new task was started, ``False`` when a run is
            already in progress.

        Raises:
            RuntimeError: If called from a worker thread before the API
                lifespan has recorded an event loop.
        """
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            loop = self._loop
            if loop is None or loop.is_closed():
                raise
            return asyncio.run_coroutine_threadsafe(
                self._start_async(source), loop
            ).result(timeout=5)
        return self._start_on_loop(source)

    async def _start_async(self, source: str) -> bool:
        """Schedule :meth:`_start_on_loop` on the API event loop."""
        return self._start_on_loop(source)

    def _start_on_loop(self, source: str) -> bool:
        """Create the supervised background task on the running event loop."""
        if self._task is not None and not self._task.done():
            return False
        self._loop = asyncio.get_running_loop()
        self._last_publish = 0.0
        self._state = {
            "active": True,
            "total": 0,
            "downloaded": 0,
            "failed": 0,
            "error": "",
        }
        self._schedule_publish()
        self._task = asyncio.create_task(self._run(source), name="gift-image-loader")
        get_crash_manager().observe_task(self._task, component="gift_images")
        return True

    async def stop(self) -> None:
        """Cancel the background task if it is still running (loop-safe)."""
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._state["active"] = False

    def _schedule_publish(self) -> None:
        """Publish the current snapshot to the event bus from any thread."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(
                event_bus.publish(EVENT_TYPE, self.snapshot()), loop
            )
        except RuntimeError as exc:
            log.debug("Gift image progress publish skipped: %s", exc)

    def _on_progress(self, downloaded: int, failed: int, total: int) -> None:
        """Update progress state from a worker thread with time-based throttling."""
        self._state["downloaded"] = downloaded
        self._state["failed"] = failed
        self._state["total"] = total
        now = time.monotonic()
        if (
            now - self._last_publish < _PROGRESS_INTERVAL
            and downloaded + failed < total
        ):
            return
        self._last_publish = now
        self._schedule_publish()

    async def _run(self, source: str) -> None:
        """Run the blocking sync in a worker thread and publish the final state."""
        try:
            summary = await asyncio.to_thread(
                sync_gifts, source=source, image_progress=self._on_progress
            )
            if not summary.get("ok"):
                detail = str(summary.get("error", "unknown error"))
                self._state["error"] = detail
                report_degraded(
                    CONFIG_0009,
                    "gift_catalog",
                    f"Gift catalog sync at boot failed: {detail}",
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - background task must never crash
            self._state["error"] = str(exc)
            log.warning("Gift image background sync failed: %s", exc)
            report_degraded(
                CONFIG_0009,
                "gift_catalog",
                f"Gift catalog sync at boot failed: {exc}",
            )
        finally:
            self._state["active"] = False
            self._schedule_publish()


_loader: GiftImageLoader | None = None


def get_gift_image_loader() -> GiftImageLoader:
    """Return the process-wide gift image loader singleton."""
    global _loader
    if _loader is None:
        _loader = GiftImageLoader()
    return _loader
