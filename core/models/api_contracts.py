"""API request and response models.

These define the HTTP contract for all endpoints.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Ingestion endpoints (all 4 CDN endpoints share this response)
# ---------------------------------------------------------------------------

class IngestResponse(BaseModel):
    """Response from POST /v1/logs/{cdn_source}."""

    accepted: int = 0
    rejected: int = 0
    batch_id: uuid.UUID = Field(default_factory=uuid.uuid4)


class ErrorResponse(BaseModel):
    """Standard error response body."""

    error: str = ""
    retry_after: int | None = None


# ---------------------------------------------------------------------------
# Health endpoints
# ---------------------------------------------------------------------------

class HealthResponse(BaseModel):
    """Response from GET /health."""

    status: str = "ok"
    version: str = "0.1.0"


class ReadinessResponse(BaseModel):
    """Response from GET /readiness."""

    status: str = "ok"
    database: bool = False
    redis: bool = False
    geoip_loaded: bool = False
    signatures_loaded: bool = False
    write_batcher: bool = False


# ---------------------------------------------------------------------------
# Dashboard endpoints
# ---------------------------------------------------------------------------

class CrawlerSummary(BaseModel):
    """Summary of AI crawler activity for a client."""

    ai_platform: str = ""
    bot_identifier: str = ""
    visitor_type: str = ""
    total_requests: int = 0
    unique_urls: int = 0
    last_seen: datetime | None = None


# ---------------------------------------------------------------------------
# Internal endpoints (correlation job)
# ---------------------------------------------------------------------------

class CrawlDataRequest(BaseModel):
    """Request body for POST /internal/v1/crawl-data."""

    urls: list[str] = Field(default_factory=list)
    lookback_days: int = 7


class CrawlDataResponse(BaseModel):
    """Single URL result from the crawl-data correlation query."""

    url: str = ""
    ai_platform: str | None = None
    bot_identifier: str | None = None
    visitor_type: str = ""
    last_crawl_timestamp: datetime | None = None
    crawl_count: int = 0
