"""Tests for in-memory unified log history used by the SSE log stream."""

from __future__ import annotations

import logging

from core.logger import (
    _LOG_HISTORY,
    _LOG_HISTORY_LOCK,
    _EventBusHandler,
    get_recent_unified_logs,
)


def _clear_history() -> list[dict]:
    """Clear and return the previous history snapshot for restoration."""
    with _LOG_HISTORY_LOCK:
        old = list(_LOG_HISTORY)
        _LOG_HISTORY.clear()
    return old


def _restore_history(old: list[dict]) -> None:
    """Restore a previous history snapshot."""
    with _LOG_HISTORY_LOCK:
        _LOG_HISTORY.clear()
        _LOG_HISTORY.extend(old)


def test_get_recent_unified_logs_returns_oldest_first_and_limits() -> None:
    old = _clear_history()
    try:
        with _LOG_HISTORY_LOCK:
            _LOG_HISTORY.append({"seq": 1, "message": "a"})
            _LOG_HISTORY.append({"seq": 2, "message": "b"})
            _LOG_HISTORY.append({"seq": 3, "message": "c"})

        assert get_recent_unified_logs() == [
            {"seq": 1, "message": "a"},
            {"seq": 2, "message": "b"},
            {"seq": 3, "message": "c"},
        ]
        assert get_recent_unified_logs(2) == [
            {"seq": 2, "message": "b"},
            {"seq": 3, "message": "c"},
        ]
        assert get_recent_unified_logs(0) == []
    finally:
        _restore_history(old)


def test_event_bus_handler_buffers_payload_with_seq() -> None:
    old = _clear_history()
    try:
        handler = _EventBusHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        record = logging.LogRecord(
            name="test.logger",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello remote",
            args=(),
            exc_info=None,
        )

        handler.emit(record)

        history = get_recent_unified_logs()
        assert len(history) == 1
        entry = history[0]
        assert entry["message"] == "hello remote"
        assert entry["raw"] == "hello remote"
        assert entry["level"] == "info"
        assert entry["name"] == "test.logger"
        assert isinstance(entry["seq"], int)
        assert entry["seq"] > 0
    finally:
        _restore_history(old)


def test_event_bus_handler_skips_debug_in_history() -> None:
    old = _clear_history()
    try:
        handler = _EventBusHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        debug_record = logging.LogRecord(
            name="urllib3.connectionpool",
            level=logging.DEBUG,
            pathname=__file__,
            lineno=1,
            msg="debug noise",
            args=(),
            exc_info=None,
        )
        info_record = logging.LogRecord(
            name="core.start",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="startup ok",
            args=(),
            exc_info=None,
        )

        handler.emit(debug_record)
        handler.emit(info_record)

        history = get_recent_unified_logs()
        assert [entry["raw"] for entry in history] == ["startup ok"]
    finally:
        _restore_history(old)
