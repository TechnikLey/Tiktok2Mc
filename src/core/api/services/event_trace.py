"""In-memory event trace explaining why a TikTok event did or did not fire.

The bridge already has the authoritative trigger tables, but they live in a
separate process. This service records the events the API actually received
and evaluates them against the current ``actions.mca`` in read-only mode, so
the diagnostics view can answer "why did my trigger not fire?" without adding
instrumentation to the live event path.

Only a bounded ring buffer is kept (default 200 events); nothing is persisted.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from typing import Any

_MAX_MESSAGE_CHARS = 500


def _normalize(name: Any) -> str:
    """Normalize a trigger/event name the same way the bridge does."""
    text = str(name).strip().lower().replace(" ", "_")
    return re.sub(r"[^a-z0-9_-]", "", text)


def _candidates(event_type: str, data: dict[str, Any]) -> list[str]:
    """Return the trigger names the bridge would try for *event_type*.

    ``tiktok.gift`` first tries the sanitized gift name and then the numeric
    gift id; every other TikTok event maps to its suffix (``tiktok.follow`` →
    ``follow``). Non-TikTok events never dispatch actions.mca triggers.
    """
    if not event_type.startswith("tiktok."):
        return []
    suffix = event_type[len("tiktok.") :]
    if suffix != "gift":
        return [_normalize(suffix)] if suffix else []

    candidates: list[str] = []
    for value in (data.get("gift_name"), data.get("gift_id")):
        if value is None:
            continue
        normalized = _normalize(value)
        if normalized and normalized not in candidates:
            candidates.append(normalized)
    return candidates


class EventTraceService:
    """Bounded, thread-safe trace of recent API events and trigger matching."""

    def __init__(self, max_entries: int = 200) -> None:
        """Create a trace buffer holding at most *max_entries* events."""
        self._entries: deque[dict[str, Any]] = deque(maxlen=max_entries)
        self._lock = threading.Lock()
        self._next_id = 1

    def record(
        self,
        event_type: str,
        data: dict[str, Any],
        *,
        source: str = "external",
        requested_trigger: str | None = None,
    ) -> int:
        """Store one received event and return its trace id.

        ``data`` is reduced to the fields needed for matching plus a truncated
        JSON preview, so a burst of large payloads cannot grow the buffer
        beyond the ring size.
        """
        entry = {
            "id": self._next_id,
            "timestamp": time.time(),
            "type": event_type,
            "source": source,
            "user": _short(data.get("user")),
            "gift_name": _short(data.get("gift_name")),
            "gift_id": _short(data.get("gift_id")),
            "requested_trigger": requested_trigger,
            "dispatch": None,
            "preview": _preview(data),
        }
        with self._lock:
            self._next_id += 1
            self._entries.append(entry)
        return int(entry["id"])

    def attach_dispatch(self, trace_id: int, result: Any) -> None:
        """Attach the trigger dispatch result to an existing trace entry."""
        with self._lock:
            for entry in reversed(self._entries):
                if entry["id"] == trace_id:
                    entry["dispatch"] = _preview(result)
                    return

    def snapshot(self, limit: int = 50) -> dict[str, Any]:
        """Return the newest *limit* entries with lazy trigger explanations.

        Actions are parsed once per call. If ``actions.mca`` cannot be read the
        events are still returned with an explicit ``actions_error`` instead
        of failing the diagnostics request.
        """
        limit = max(1, min(int(limit), 200))
        with self._lock:
            entries = list(self._entries)[-limit:][::-1]

        triggers: list[dict[str, Any]] = []
        actions_error: str | None = None
        try:
            from core.api.services.actions import ActionsService

            triggers = list(ActionsService().parse())
        except Exception as exc:  # noqa: BLE001 - trace must stay available when actions fail
            actions_error = str(exc)

        explained = []
        for entry in entries:
            item = dict(entry)
            item["explanation"] = (
                {"status": "actions_error", "message": actions_error}
                if actions_error is not None
                else _explain(entry, triggers)
            )
            explained.append(item)

        return {
            "total": len(self._entries),
            "entries": explained,
            "actions_error": actions_error,
        }

    def clear(self) -> int:
        """Drop all buffered entries and return the number removed."""
        with self._lock:
            count = len(self._entries)
            self._entries.clear()
        return count


def _explain(entry: dict[str, Any], triggers: list[dict[str, Any]]) -> dict[str, Any]:
    """Explain trigger matching for one recorded event."""
    candidates = _candidates(entry["type"], entry)
    if not candidates:
        return {
            "status": "not_tiktok",
            "candidates": [],
            "triggers": [],
            "message": "Only tiktok.* events dispatch actions.mca triggers.",
        }

    matched: list[dict[str, Any]] = []
    for trigger in triggers:
        if _normalize(trigger.get("name")) in candidates:
            matched.append(trigger)

    if not matched:
        return {
            "status": "no_trigger",
            "candidates": candidates,
            "triggers": [],
            "message": (
                "No actions.mca trigger matches "
                + " or ".join(f"'{c}'" for c in candidates)
                + "."
            ),
        }

    enabled = [t for t in matched if t.get("enabled")]
    with_commands = [t for t in enabled if t.get("commands")]
    summary = [
        {
            "name": t.get("name"),
            "enabled": bool(t.get("enabled")),
            "command_count": len(t.get("commands") or []),
        }
        for t in matched
    ]

    if with_commands:
        status = "matched"
        message = (
            f"Trigger '{with_commands[0].get('name')}' matches and is enabled "
            f"({len(with_commands[0].get('commands') or [])} command(s))."
        )
    elif enabled:
        status = "no_commands"
        message = "The matching trigger is enabled but has no commands."
    else:
        status = "disabled"
        message = "The matching trigger is disabled (##)."

    return {
        "status": status,
        "candidates": candidates,
        "triggers": summary,
        "message": message,
    }


def _short(value: Any) -> str | None:
    """Return a short string form of *value* for display, or ``None``."""
    if value is None:
        return None
    return str(value)[:_MAX_MESSAGE_CHARS]


def _preview(value: Any) -> str:
    """Return a truncated JSON preview safe for the API response."""
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = repr(value)
    return text[:_MAX_MESSAGE_CHARS]


_service: EventTraceService | None = None


def get_event_trace_service() -> EventTraceService:
    """Return the process-wide event trace singleton."""
    global _service
    if _service is None:
        _service = EventTraceService()
    return _service
