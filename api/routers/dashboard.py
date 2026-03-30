"""Dashboard query endpoints for the AI Crawler Activity Dashboard.

All endpoints are stubs — real implementations are built in Phase 1B
when the storage reader module is complete.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/v1/dashboard", tags=["dashboard"])


@router.get("/crawlers")
async def get_crawler_summary() -> dict[str, str]:
    """AI crawler activity summary for the authenticated client."""
    return {"status": "not_implemented"}


@router.get("/crawlers/{bot_id}")
async def get_crawler_detail(bot_id: str) -> dict[str, str]:
    """Per-bot detail view."""
    return {"status": "not_implemented", "bot_id": bot_id}


@router.get("/urls")
async def get_url_crawl_frequency() -> dict[str, str]:
    """Per-URL crawl frequency."""
    return {"status": "not_implemented"}


@router.get("/errors")
async def get_error_urls() -> dict[str, str]:
    """URLs returning errors to AI crawlers."""
    return {"status": "not_implemented"}


@router.get("/comparison")
async def get_bot_comparison() -> dict[str, str]:
    """Cross-bot comparison per URL."""
    return {"status": "not_implemented"}
