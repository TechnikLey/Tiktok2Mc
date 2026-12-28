"""Session summary, detail and report endpoints (per-stream report viewer)."""

import logging

from fastapi import APIRouter, HTTPException, Query

from core.api.models import (
    SessionDetailResponse,
    SessionsResponse,
    SessionViewersResponse,
)
from core.api.services.analytics import AnalyticsService

log = logging.getLogger(__name__)

router = APIRouter(tags=["Sessions"])
_service: AnalyticsService | None = None


def _get_service() -> AnalyticsService:
    """Return the process-wide SQLite-backed sessions service."""
    global _service
    if _service is None:
        _service = AnalyticsService()
    return _service


@router.get("/sessions", response_model=SessionsResponse)
async def get_sessions(
    limit: int = Query(100, ge=1, le=500, description="Maximum sessions to return"),
    offset: int = Query(0, ge=0, description="Number of sessions to skip"),
):
    """Return paginated stream sessions plus all-time totals, newest first."""
    return _get_service().summary_page(limit=limit, offset=offset)


@router.get("/sessions/report")
async def get_sessions_report():
    """Return a human-readable Markdown report of all stream sessions."""
    from fastapi.responses import PlainTextResponse

    try:
        md = _get_service().generate_markdown()
        return PlainTextResponse(md, media_type="text/markdown")
    except Exception as e:  # any unexpected error becomes an HTTP 500
        log.exception("Failed to generate sessions report")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/sessions/{session_id}", response_model=SessionDetailResponse)
async def get_session_detail(
    session_id: str,
    include_viewers: bool = Query(
        True, description="Include all viewer rows (false for paged viewer requests)"
    ),
):
    """Return one session with per-viewer, per-gift and top-list detail."""
    detail = _get_service().get_session(session_id, include_viewers=include_viewers)
    if detail is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return detail


@router.get("/sessions/{session_id}/viewers", response_model=SessionViewersResponse)
async def get_session_viewers(
    session_id: str,
    limit: int = Query(50, ge=1, le=50, description="Maximum viewers per page"),
    offset: int = Query(0, ge=0, description="Number of viewers to skip"),
):
    """Return one deterministic page of per-viewer stats for a session."""
    data = _get_service().get_session_viewers(session_id, limit=limit, offset=offset)
    if data is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return data
