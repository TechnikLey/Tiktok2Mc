"""Trigger execution service for the Event Tester GUI.

This is a thin wrapper around the shared ``TriggerEngine``.
It adds session history and debounce — concerns that are specific
to the API layer, not the trigger logic itself.

Every trigger operation ultimately flows through
``core.trigger_engine.engine.TriggerEngine``, which is the single
source of truth for trigger execution, validation, and dispatch.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from core.api.services.bridge_port import resolve_bridge_port
from core.trigger_engine import EngineConfig, TriggerEngine
from core.trigger_engine.models import TriggerResult

log = logging.getLogger(__name__)

_resolve_bridge_port = resolve_bridge_port  # backwards-compatible alias


class TriggerService:
    """API-layer service wrapping the shared TriggerEngine.

    Responsibilities:
    - Session history management
    - Debounce / cooldown
    - Delegating all trigger logic to ``TriggerEngine``
    - Converting ``TriggerResult`` to API-friendly dicts
    """

    DEBOUNCE_SECONDS = 1.5
    MAX_HISTORY: int = 500

    def __init__(self, engine: TriggerEngine | None = None) -> None:
        """Create the service around a trigger engine.

        Args:
            engine: Engine to delegate execution to. When omitted, a new engine is
                built with the bridge port resolved from the current configuration."""

        if engine is None:
            bridge_port = _resolve_bridge_port()
            config = EngineConfig(bridge_port=bridge_port)
            engine = TriggerEngine(config=config)
        self._engine = engine
        self._history: list[tuple[float, TriggerResult]] = []
        self._last_execution: float = 0.0

    # ------------------------------------------------------------------
    # Public API — delegates to TriggerEngine
    # ------------------------------------------------------------------

    def get_event_types(self) -> list[str]:
        """Return the trigger type names supported by the engine."""
        return self._engine.get_event_types()

    def get_trigger_definitions(self) -> list[dict[str, Any]]:
        """Return API-friendly trigger definitions.

        Each mapping exposes the display name, description, and whether the
        corresponding trigger needs a gift selection or comment input."""

        return [
            {
                "name": d.name,
                "display_name": d.display_name,
                "description": d.description,
                "requires_gift_selection": d.requires_gift_selection,
                "supports_comment_text": d.supports_comment_text,
                "supports_comment_flags": d.supports_moderator_flag,
            }
            for d in self._engine.get_trigger_definitions()
        ]

    def get_history(self) -> list[dict[str, Any]]:
        """Return recorded executions, newest first.

        Each entry contains the completion timestamp, duration, trigger name,
        payload, status, error message, and success flag."""

        return [
            {
                "timestamp": completed_at,
                "duration_ms": r.execution_time_ms,
                "kind": r.trigger_name,
                "payload": r.payload,
                "status": r.status.value,
                "message": r.error_message,
                "success": r.success,
            }
            for completed_at, r in reversed(self._history)
        ]

    def can_execute(self) -> tuple[bool, str]:
        """Check whether the shared event-tester cooldown has elapsed.

        Returns:
            ``(True, "")`` when execution is allowed, otherwise ``(False, reason)``
            with a message containing the remaining wait time."""

        now = time.time()
        elapsed = now - self._last_execution
        if elapsed < self.DEBOUNCE_SECONDS:
            remaining = round(self.DEBOUNCE_SECONDS - elapsed, 1)
            return False, f"Please wait {remaining}s before triggering again."
        return True, ""

    def execute_trigger(
        self, trigger: str, user: str = "System", gift_id: str | None = None
    ) -> dict[str, Any]:
        """Execute a trigger through the event-tester path.

        The call is rejected while the 1.5-second cooldown is active. Accepted
        calls update the cooldown, delegate to the engine, record the result in
        history, and return the API representation."""

        ok, msg = self.can_execute()
        if not ok:
            return {"status": "error", "message": msg}

        self._last_execution = time.time()
        result = self._engine.execute_trigger(
            trigger_name=trigger,
            user=user,
            gift_id=gift_id,
        )
        self._record(result)
        return self._result_to_api_dict(result, trigger, user)

    def dispatch(
        self,
        trigger: str,
        user: str = "System",
        gift_id: str | None = None,
        gift_name: str | None = None,
    ) -> dict[str, Any]:
        """Execute a trigger WITHOUT debounce.

        This is the programmatic entry point for extensions (plugins, hooks,
        schedulers).  Unlike ``execute_trigger`` (GUI Event Tester), calls are
        never rate-limited by the shared GUI cooldown; every call is recorded
        in history for observability.
        """
        result = self._engine.execute_trigger(
            trigger_name=trigger,
            user=user,
            gift_id=gift_id,
            gift_name=gift_name,
        )
        self._record(result)
        return self._result_to_api_dict(result, trigger, user)

    def toggle_tiktok_connection(self) -> dict[str, Any]:
        """Toggle the TikTok connection using the ``tiktok`` trigger.

        The call uses the same cooldown and history as other event-tester actions.
        The returned ``connected`` flag prefers the bridge's structured response;
        for older bridges it is inferred from the message text."""

        ok, msg = self.can_execute()
        if not ok:
            return {"status": "error", "message": msg}

        self._last_execution = time.time()
        result = self._engine.execute_trigger(
            trigger_name="tiktok",
            user="System",
        )
        self._record(result)

        # Prefer the structured flag from the bridge response; fall back to
        # parsing the human-readable message for older bridge versions.
        bridge_data = result.bridge_response or {}
        connected = bridge_data.get("connected")
        if not isinstance(connected, bool):
            connected = True
            message = result.error_message
            if (
                "DISABLE_TIKTOK_CONNECT=True" in message
                or (message and "disabled" in message.lower())
                or (message and "now true" in message.lower())
            ):
                connected = False

        return {
            "status": result.status.value if result.success else "error",
            "message": result.error_message,
            "connected": connected,
        }

    def send_comment(
        self,
        user: str,
        text: str,
        moderator: bool = False,
        superfan: bool = False,
        fanclub: bool = False,
    ) -> dict[str, Any]:
        """Simulate a comment through the trigger engine.

        The call uses the shared cooldown, passes the moderation flags through, and
        records the result in history."""

        ok, msg = self.can_execute()
        if not ok:
            return {"status": "error", "message": msg}

        self._last_execution = time.time()
        result = self._engine.execute_comment(
            user=user,
            text=text,
            moderator=moderator,
            superfan=superfan,
            fanclub=fanclub,
        )
        self._record(result)
        return self._result_to_api_dict(result, "comment", user)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _record(self, result: TriggerResult) -> None:
        """Append to history with the wall-clock completion time, trimming to
        ``MAX_HISTORY`` entries."""
        self._history.append((time.time(), result))
        if len(self._history) > self.MAX_HISTORY:
            del self._history[: len(self._history) - self.MAX_HISTORY]

    @staticmethod
    def _result_to_api_dict(
        result: TriggerResult, trigger: str, user: str
    ) -> dict[str, Any]:
        """Convert an engine result into the event-tester response shape.

        A successful result reports the engine status value; a failed result is
        normalized to ``"error"``. The message is always a string."""

        return {
            "status": result.status.value if result.success else "error",
            "message": result.error_message or "",
            "trigger": trigger,
            "user": user,
        }


# Singleton
_trigger_service: TriggerService | None = None


def get_trigger_service() -> TriggerService:
    """Return the global :class:`TriggerService` singleton."""
    global _trigger_service
    if _trigger_service is None:
        _trigger_service = TriggerService()
    return _trigger_service
