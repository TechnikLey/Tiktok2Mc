"""Asynchronous in-memory event bus for real-time GUI and component updates."""

import asyncio
import logging
import threading
import time
from collections import defaultdict
from typing import Any

from core.error_codes import CORE_0006
from core.health_monitor import get_health_monitor

log = logging.getLogger(__name__)

ALL_EVENTS = "*"


class EventBus:
    """In-memory publish/subscribe event bus.

    Components publish events by type.  Consumers subscribe to one or
    more types and receive events asynchronously via ``asyncio.Queue``.

    This is the foundation for real-time GUI updates (dashboard, log
    viewer, status changes) and replaces the current per-plugin SSE
    approach over time.
    """

    def __init__(self) -> None:
        """Create an empty bus with one queue list per event type."""
        self._subscribers: dict[str, list[asyncio.Queue]] = defaultdict(list)
        self._lock = threading.Lock()
        # Drop accounting: a full subscriber queue must never fail the
        # publisher, but silently losing events makes UI freezes impossible
        # to diagnose.  Counters are exposed through ``stats()``.
        self._dropped_events = 0
        self._dropped_by_type: dict[str, int] = defaultdict(int)

    # ------------------------------------------------------------------
    # Subscribe / unsubscribe
    # ------------------------------------------------------------------

    def subscribe(self, *event_types: str) -> asyncio.Queue:
        """Return an ``asyncio.Queue`` that receives all matching events.

        When called with no arguments the queue receives **all** events.
        When given one or more type strings it only receives those types.
        """
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        with self._lock:
            if not event_types:
                self._subscribers[ALL_EVENTS].append(q)
            else:
                for t in event_types:
                    self._subscribers[t].append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        """Remove a queue from all subscriber lists."""
        with self._lock:
            for queues in self._subscribers.values():
                try:
                    queues.remove(q)
                except ValueError:
                    pass

    def release_subscription(self, q: asyncio.Queue | None) -> None:
        """Unsubscribe *q* if it is still registered.

        Idempotent: ``None`` and already-removed queues are ignored.  Called
        as the abandoned-task callback when a consumer's own ``finally`` block
        cannot be awaited (foreign/closed event loop).
        """
        if q is not None:
            self.unsubscribe(q)

    def stats(self) -> dict[str, Any]:
        """Return subscriber and drop counters for diagnostics.

        ``dropped`` counts events that were discarded because a subscriber
        queue was full (slow consumer).  The per-type breakdown makes it
        possible to identify which event family is overwhelming a client.
        """
        with self._lock:
            subscriber_count = sum(len(q) for q in self._subscribers.values())
            return {
                "subscriber_queues": subscriber_count,
                "event_types": len(self._subscribers),
                "dropped": self._dropped_events,
                "dropped_by_type": dict(self._dropped_by_type),
            }

    # ------------------------------------------------------------------
    # Publish
    # ------------------------------------------------------------------

    async def publish(self, event_type: str, data: dict[str, Any]) -> None:
        """Deliver an event to all matching subscribers asynchronously."""
        with self._lock:
            targets = list(self._subscribers.get(event_type, []))
            targets.extend(self._subscribers.get(ALL_EVENTS, []))

        msg: dict[str, Any] = {
            "type": event_type,
            "data": data,
            "timestamp": time.time(),
        }

        for q in targets:
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                with self._lock:
                    self._dropped_events += 1
                    self._dropped_by_type[event_type] += 1
                    total_dropped = self._dropped_events
                log.warning(
                    "Event queue full, dropping %s event (total dropped: %d)",
                    event_type,
                    total_dropped,
                )
                try:
                    get_health_monitor().record_error(
                        "eventbus",
                        f"{CORE_0006.code}: Queue full, dropping {event_type}",
                    )
                except Exception as e:  # best-effort health reporting
                    log.debug("Health reporting for dropped event failed: %s", e)


# Module-level singleton — import and use directly.
event_bus = EventBus()
