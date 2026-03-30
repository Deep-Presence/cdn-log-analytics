"""Internal service-to-service endpoints.

Consumed by the monolith's correlation job and monitoring.
Authenticated via service token (not client API key).
"""

from __future__ import annotations

from fastapi import APIRouter

from core.models.api_contracts import CrawlDataRequest

router = APIRouter(prefix="/internal/v1", tags=["internal"])


@router.post("/crawl-data")
async def get_crawl_data(request: CrawlDataRequest) -> dict[str, str]:
    """Fetch crawl records for URLs (used by the correlation job)."""
    return {"status": "not_implemented"}


@router.get("/client/{client_id}/status")
async def get_client_status(client_id: str) -> dict[str, str]:
    """Ingestion health status for a specific client."""
    return {"status": "not_implemented", "client_id": client_id}
