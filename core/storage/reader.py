"""Storage reader — read queries via read replica.

All dashboard queries and correlation job reads go to the read replica,
never the write primary.
"""

from __future__ import annotations

import uuid


async def query_crawler_summary(client_id: uuid.UUID) -> list[dict]:
    """Get AI crawler activity summary for a client."""
    raise NotImplementedError


async def query_crawler_detail(client_id: uuid.UUID, bot_id: str) -> dict:
    """Get per-bot detail view."""
    raise NotImplementedError


async def query_url_crawl_frequency(client_id: uuid.UUID) -> list[dict]:
    """Get per-URL crawl frequency."""
    raise NotImplementedError


async def query_crawl_data(
    urls: list[str],
    lookback_days: int = 7,
    client_id: uuid.UUID | None = None,
) -> list[dict]:
    """Fetch crawl records for URLs within a time window (correlation job)."""
    raise NotImplementedError


async def query_error_urls(client_id: uuid.UUID) -> list[dict]:
    """Get URLs returning errors to AI crawlers."""
    raise NotImplementedError
