"""AnalyticsService — read stream analytics from SQLite.

The bridge writes aggregates to ``data/analytics.sqlite3``. This service reads
that database for the sessions view, session detail, Markdown report and
all-time leaderboards.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime
from typing import Any

from core.analytics.store import AnalyticsStore

log = logging.getLogger(__name__)

_LEADERBOARD_KEYS = (
    "top_gifters_value",
    "top_gifters_units",
    "top_likers",
    "top_commenters",
    "top_gifts_units",
    "top_gifts_value",
)


def _format_duration(seconds: float | int | str | None) -> str:
    """Format a session duration in seconds as ``Xh Ym Zs`` / ``Ym Zs`` / ``Zs``.

    Args:
        seconds: Duration in seconds; non-numeric or negative values clamp to 0.

    Returns:
        Human-readable duration string for the Markdown report.
    """
    try:
        total = max(0, int(float(seconds or 0)))
    except (TypeError, ValueError):
        total = 0
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


class AnalyticsService:
    """Read analytics summaries, details and leaderboards from SQLite."""

    def __init__(self, store: AnalyticsStore | None = None) -> None:
        """Create the service with an optional injected store.

        Args:
            store: Analytics database access. A default store is created on
                first use when omitted.
        """
        self._store = store
        self._ready_lock = threading.Lock()
        self._ready = False

    @property
    def store(self) -> AnalyticsStore:
        """Return the analytics store, creating the default on first access."""
        if self._store is None:
            self._store = AnalyticsStore()
        return self._store

    def _ensure_ready(self) -> None:
        """Create the analytics schema exactly once."""
        if self._ready:
            return
        with self._ready_lock:
            if self._ready:
                return
            self.store.ensure_schema()
            self._ready = True

    @staticmethod
    def _entry_from_row(row: dict[str, Any]) -> dict[str, Any]:
        """Map a stored session row to the API-compatible entry shape."""
        data = dict(row)
        data["start"] = data.get("started_at") or data.get("start") or ""
        data["end"] = data.get("ended_at") or data.get("end") or ""
        return data

    def summary_page(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Return paginated session summaries, newest first.

        Args:
            limit: Maximum number of sessions to return.
            offset: Number of sessions to skip.

        Returns:
            Paginated session totals and mapped session entries from SQLite.

        Raises:
            Exception: Propagates analytics database errors to the caller.
        """
        self._ensure_ready()
        data = self.store.summary(limit=limit, offset=offset)
        data["sessions"] = [
            self._entry_from_row(row) for row in data.get("sessions", [])
        ]
        return data

    def get_session(
        self, session_id: str, *, include_viewers: bool = True
    ) -> dict[str, Any] | None:
        """Return one session with viewer, gift and top-list detail.

        Args:
            session_id: Stable identifier of the stored session.
            include_viewers: Load all viewer rows when true; skip them when
                false so callers can fetch viewers page by page instead.

        Returns:
            Mapped session detail, or ``None`` when the id is unknown.

        Raises:
            Exception: Propagates analytics database errors to the caller.
        """
        self._ensure_ready()
        detail = self.store.get_session(session_id, include_viewers=include_viewers)
        if detail is None:
            return None
        # ``store.get_session`` reuses the ``gifts`` key for the gift
        # detail list; the API keeps ``gifts`` as the unit count and
        # exposes the list separately as ``gift_stats``.
        data = self._entry_from_row(
            {key: value for key, value in detail.items() if key != "gifts"}
        )
        data["gifts"] = int(detail.get("gift_units", 0) or 0)
        data["gift_stats"] = detail.get("gifts", [])
        return data

    def get_session_viewers(
        self, session_id: str, limit: int = 50, offset: int = 0
    ) -> dict[str, Any] | None:
        """Return one page of per-viewer stats for a session.

        Args:
            session_id: Stable identifier of the stored session.
            limit: Maximum number of viewers to return.
            offset: Number of viewers to skip.

        Returns:
            Mapping with ``total``, ``limit``, ``offset`` and ``viewers``,
            or ``None`` when the id is unknown.

        Raises:
            Exception: Propagates analytics database errors to the caller.
        """
        self._ensure_ready()
        return self.store.get_session_viewers(session_id, limit=limit, offset=offset)

    def leaderboard(self, limit: int = 10) -> dict[str, list[dict[str, Any]]]:
        """Return all-time leaderboards, or empty lists when unavailable."""
        try:
            self._ensure_ready()
            return self.store.leaderboard(limit=limit)
        except Exception:
            log.exception("Analytics leaderboard failed")
            return {key: [] for key in _LEADERBOARD_KEYS}

    def daily_rollups(self, limit: int = 365) -> list[dict[str, Any]]:
        """Return daily aggregate rows, newest first (empty on failure)."""
        try:
            self._ensure_ready()
            return self.store.daily_rollups(limit=limit)
        except Exception:
            log.exception("Analytics daily rollups failed")
            return []

    def generate_markdown(self) -> str:
        """Render the SQLite session report plus all-time leaderboards.

        Reads every stored session from ``data/analytics.sqlite3`` (newest
        first) and propagates database errors instead of returning an empty
        fallback report.

        Returns:
            Markdown text with aggregate totals, one section per session and
            the all-time leaderboards.

        Raises:
            Exception: Propagates analytics database errors to the route.
        """
        self._ensure_ready()
        data = self.store.summary(limit=100_000, offset=0)
        entries = [self._entry_from_row(row) for row in data.get("sessions", [])]
        lines = [
            "# TikTok2Mc — Stream Session Report",
            "",
            f"- Generated: {datetime.now(UTC).isoformat(timespec='seconds')}",
            f"- Sessions: {data['total']}",
            f"- Gifts: {data['total_gifts']} ({data['total_gift_value_usd']:.2f} $)",
            (f"- Likes: {data['total_likes']} (raw: {data['total_likes_raw']})"),
            f"- Unique viewers: {data['total_unique_viewers']}",
            f"- Follows: {data['total_follows']}",
            f"- Comments: {data['total_comments']}",
            f"- Shares: {data['total_shares']}",
            f"- Joins: {data['total_joins']}",
            "",
        ]
        if not entries:
            lines.append("_No sessions recorded yet._")
            lines.append("")
        for index, entry in enumerate(entries, start=1):
            lines += [
                f"## Session {index}",
                "",
                f"- Start: {entry.get('start') or '?'}",
                f"- End: {entry.get('end') or '?'}",
                f"- Duration: {_format_duration(entry.get('duration_seconds', 0))}",
                (
                    f"- Gifts: {entry.get('gifts', 0)} "
                    f"({float(entry.get('gift_value_usd', 0) or 0):.2f} $)"
                ),
                f"- Unique viewers: {entry.get('unique_viewers', 0)}",
                (
                    f"- Likes: {entry.get('likes', 0)} "
                    f"(raw: {entry.get('likes_raw', 0)})"
                ),
                f"- Follows: {entry.get('follows', 0)}",
                f"- Comments: {entry.get('comments', 0)}",
                f"- Shares: {entry.get('shares', 0)}",
                f"- Joins: {entry.get('joins', 0)}",
                "",
            ]

        board = self.leaderboard()
        if not any(board.get(key) for key in _LEADERBOARD_KEYS):
            return "\n".join(lines).rstrip() + "\n"

        lines += ["## All-time leaderboards", ""]

        def add_viewer_section(title: str, key: str, suffix: str) -> None:
            """Append one viewer leaderboard section."""
            entries = board.get(key) or []
            if not entries:
                return
            lines.append(f"### {title}")
            lines.append("")
            for rank, entry in enumerate(entries, start=1):
                name = entry.get("display_name") or entry.get("username") or "?"
                value = entry.get("value", 0)
                rendered = (
                    f"{value:.2f} $" if suffix == "$" else f"{int(value)} {suffix}"
                )
                lines.append(f"{rank}. {name} — {rendered}")
            lines.append("")

        def add_gift_section(title: str, key: str, suffix: str) -> None:
            """Append one gift leaderboard section."""
            entries = board.get(key) or []
            if not entries:
                return
            lines.append(f"### {title}")
            lines.append("")
            for rank, entry in enumerate(entries, start=1):
                name = entry.get("name") or entry.get("entry_key") or "?"
                value = entry.get("value", 0)
                rendered = (
                    f"{value:.2f} $" if suffix == "$" else f"{int(value)} {suffix}"
                )
                lines.append(f"{rank}. {name} — {rendered}")
            lines.append("")

        add_viewer_section("Top gifters by value", "top_gifters_value", "$")
        add_viewer_section("Top gifters by units", "top_gifters_units", "units")
        add_viewer_section("Top likers", "top_likers", "likes")
        add_viewer_section("Top commenters", "top_commenters", "comments")
        add_gift_section("Top gifts by units", "top_gifts_units", "units")
        add_gift_section("Top gifts by value", "top_gifts_value", "$")
        return "\n".join(lines).rstrip() + "\n"

    @staticmethod
    def generated_at() -> str:
        """Return the current UTC timestamp for API responses."""
        return datetime.now(UTC).isoformat(timespec="seconds")
